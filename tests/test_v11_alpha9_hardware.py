"""Nothing the NAS has goes missing: volumes, temperatures and fans without SNMP, cards nobody knows."""
from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.collectors.manager import CollectorManager
from app.metrics import MetricSample, parse_prometheus_text
from app.services import pci_names
from app.services.nas_sysinfo import NasSysinfo, capacity, number

ROOT = Path(__file__).resolve().parents[1]
PCIE = ROOT / "exporters/qnap-pcie-exporter/qnap-pcie-collect.sh"
HOST = ROOT / "exporters/qnap-host-exporter"
GB = 1024 ** 3


class Nas673:
    """A TS-673A with SNMP switched off, as its getsysinfo command answers."""
    answers = {("hdnum",): "6", ("sysfannum",): "2", ("cputmp",): "52 C/125 F", ("systmp",): "38 C/100 F", ("sysfan", "1"): "893 RPM", ("sysfan", "2"): "910 RPM",
               ("hdstatus", "1"): "0", ("hdstatus", "2"): "0", ("hdstatus", "3"): "-5", ("hdstatus", "4"): "-5", ("hdstatus", "5"): "-5", ("hdstatus", "6"): "-5",
               ("hdmodel", "1"): "ST8000VN004-2M2101", ("hdmodel", "2"): "WDC  WD80EFZX", ("hdcapacity", "1"): "7.28 TB", ("hdcapacity", "2"): "7.28 TB",
               ("hdsmart", "1"): "GOOD", ("hdsmart", "2"): "GOOD", ("hdtmp", "1"): "36 C/97 F", ("hdtmp", "2"): "--"}

    def __init__(self):
        self.calls = []

    def __call__(self, *arguments):
        self.calls.append(arguments)
        return self.answers.get(arguments, "")


class SysinfoTests(unittest.TestCase):
    def test_everything_snmp_would_have_given(self):
        rows = NasSysinfo(Nas673()).read(True, True, True, True)
        got = {(row.name, row.labels.get("fan_name") or row.labels.get("disk_id", "")): row.value for row in rows}
        self.assertEqual(got[("qnap_system_cpu_temperature_celsius", "")], 52)
        self.assertEqual(got[("qnap_system_system_temperature_celsius", "")], 38)
        self.assertEqual((got[("qnap_fan_speed_rpm", "系统风扇 1")], got[("qnap_fan_speed_rpm", "系统风扇 2")]), (893, 910))
        self.assertEqual(got[("qnap_disk_temperature_celsius", "1")], 36)
        self.assertNotIn(("qnap_disk_temperature_celsius", "2"), got)
        self.assertEqual({key[1] for key in got if key[0] == "qnap_disk_inventory_capacity_bytes"}, {"1", "2"})
        self.assertEqual(next(row for row in rows if row.labels.get("disk_id") == "2").labels["disk_model"], "WDC WD80EFZX")

    def test_asks_only_for_what_is_missing_and_not_twice_for_models(self):
        nas = Nas673()
        reader = NasSysinfo(nas)
        self.assertEqual(reader.read(False, False, False, False), [])
        self.assertEqual(nas.calls, [])
        self.assertEqual({row.name for row in reader.read(False, True, False, False)}, {"qnap_fan_speed_rpm"})
        reader.read(False, False, True, False)
        reader.read(False, False, True, False)
        self.assertEqual(nas.calls.count(("hdmodel", "1")), 1)
        self.assertEqual(nas.calls.count(("hdtmp", "1")), 2)

    def test_elsewhere_it_gives_up_for_a_while(self):
        calls = []
        reader = NasSysinfo(lambda *a: calls.append(a) or "")
        self.assertEqual((reader.read(True, True, True, True), reader.read(True, True, True, True)), ([], []))
        self.assertLessEqual(len(calls), 3)

    def test_values(self):
        self.assertEqual((number("45 C/113 F"), number("--"), number("-1"), number("")), (45, None, None, None))
        self.assertEqual((capacity("931.51 GB"), capacity("--")), (931.51 * GB, None))

    def test_snmp_has_the_first_word(self):
        async def run():
            manager = CollectorManager(None, lambda: False)
            manager.sysinfo = NasSysinfo(Nas673())
            await manager._merge_samples(parse_prometheus_text(
                'qnap_system_cpu_temperature_celsius{source="nas"} 50\nqnap_disk_temperature_celsius{disk_id="1"} 35\n'), "qnap")
            naps = iter([None, None])

            async def nap(_):
                if next(naps, "stop") == "stop":
                    raise asyncio.CancelledError
            with mock.patch("app.collectors.manager.asyncio.sleep", nap):
                try:
                    await manager._sysinfo_loop()
                except asyncio.CancelledError:
                    pass
            return await manager.summary()
        data = asyncio.run(run())
        self.assertEqual((data["cpu_temperature"], [row["temperature"] for row in data["disks"]], len(data["fans"]), len(data["disk_inventory"])), (50, [35], 2, 2))


class VolumeTests(unittest.TestCase):
    def test_script_reports_every_volume_once_with_its_name(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in ("share/CACHEDEV1_DATA", "share/CACHEDEV2_DATA", "share/CACHEDEV3_DATA", "bin", "proc/1/root/etc", "config"):
                (base / name).mkdir(parents=True)
            (base / "proc/1/root/etc/volume.conf").write_text(
                "[VOL_1]\nvolId = 1\nvolName = DataVol1\nmappingName = /dev/mapper/cachedev1\n[VOL_2]\nvolName = 影视 库\nmappingName = /dev/mapper/cachedev2\n")
            (base / "bin/df").write_text("""#!/bin/sh
echo 'Filesystem 1024-blocks Used Available Capacity Mounted on'
case "$2" in
  *CACHEDEV1*) echo "/dev/mapper/cachedev1 1000 600 390 61% $2" ;;
  *CACHEDEV2*) echo "/dev/mapper/cachedev2 2000 1500 500 75% $2" ;;
  *) echo "/dev/mapper/cachedev2 2000 1500 500 75% $2" ;;
esac
""")
            (base / "bin/df").chmod(0o755)
            script = (HOST / "qnap-host-disk.sh").read_text().replace("/usr/local/bin/qnap-detect-platform.sh", str(HOST / "qnap-detect-platform.sh"))
            (base / "disk.sh").write_text(script)
            env = {**os.environ, "PATH": f"{base / 'bin'}:{os.environ['PATH']}", "QNAP_HOST_SHARE_ROOT": str(base / "share"),
                   "QNAP_HOST_PROC_ROOT": str(base / "proc"), "QNAP_HOST_CONFIG_ROOT": str(base / "config")}
            done = subprocess.run(["sh", str(base / "disk.sh")], capture_output=True, text=True, env=env, timeout=20)
        lines = [line for line in done.stdout.splitlines() if line.startswith("qnap_host_volume,")]
        self.assertEqual(len(lines), 2, done.stdout + done.stderr)
        self.assertIn("volume=CACHEDEV1_DATA,name=DataVol1,pool=-,", lines[0])
        self.assertTrue(lines[0].endswith("total=1024000,used=614400,free=399360,used_percent=60.000"), lines[0])
        self.assertIn("name=影视\\ 库", lines[1])

    def summary(self, text):
        async def run():
            manager = CollectorManager(None, lambda: False)
            await manager._merge_samples(parse_prometheus_text(text), "host")
            return await manager.summary()
        return asyncio.run(run())

    def test_the_figure_is_what_is_used_on_the_volumes_not_the_sum_of_the_folders(self):
        folders = ('qnap_shared_folder_summary_total_bytes{volume="all"} 3000\nqnap_shared_folder_summary_used_bytes{volume="all"} 900\n'
                   'qnap_shared_folder_summary_free_bytes{volume="all"} 2100\nqnap_shared_folder_summary_used_percent{volume="all"} 30\n')
        volume = 'qnap_host_volume_%s{volume="%s",name="%s",pool="%s"} %d\n'
        rows = "".join(volume % (key, name, "-", "-", value) for name, values in (("CACHEDEV10_DATA", (2000, 1500, 500)), ("CACHEDEV2_DATA", (1000, 600, 390)))
                       for key, value in zip(("total", "used", "free"), values))
        data = self.summary(folders + rows)
        self.assertEqual([row["volume"] for row in data["volumes"]], ["CACHEDEV2_DATA", "CACHEDEV10_DATA"])
        self.assertEqual((data["storage"]["used_bytes"], data["storage"]["total_bytes"], data["storage"]["free_bytes"], data["storage"]["shares_bytes"]), (2100, 3000, 890, 900))
        self.assertEqual((data["storage_used_percent"], data["volumes"][0]["name"]), (70, ""))
        # Without the volumes the folders are all there is, as before.
        self.assertEqual(self.summary(folders)["storage"]["used_bytes"], 900)

    def test_folders_of_one_zfs_pool_share_its_free_space(self):
        volume = 'qnap_host_volume_%s{volume="%s",name="-",pool="zpool1"} %d\n'
        rows = "".join(volume % (key, name, value) for name, values in (("ZFS1_DATA", (1200, 200, 1000)), ("ZFS18_DATA", (1500, 500, 1000)))
                       for key, value in zip(("total", "used", "free"), values))
        storage = self.summary(rows)["storage"]
        self.assertEqual((storage["total_bytes"], storage["used_bytes"], storage["free_bytes"]), (1700, 700, 1000))


class CardTests(unittest.TestCase):
    def collect(self, devices, include="", qpkg="", smi=""):
        """devices: address -> (class, vendor, device, driver)."""
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for bdf, (kind, vendor, device, driver) in devices.items():
                path = base / "sys/bus/pci/devices" / bdf
                path.mkdir(parents=True)
                for name, value in (("class", kind), ("vendor", vendor), ("device", device)):
                    (path / name).write_text(value + "\n")
                if driver:
                    target = base / "sys/bus/pci/drivers" / driver
                    target.mkdir(parents=True, exist_ok=True)
                    (path / "driver").symlink_to(target)
            for name in ("proc", "config", "cache"):
                (base / name).mkdir()
            (base / "include.txt").write_text(include)
            if qpkg:
                tool = base / "nv/usr/bin/nvidia-smi"
                tool.parent.mkdir(parents=True)
                tool.write_text(f"#!/bin/sh\necho '{smi}'\n")
                tool.chmod(0o755)
                (base / "config/qpkg.conf").write_text(f"[Other]\nInstall_Path = /x\n[{qpkg}]\nInstall_Path = {base}/nv\n")
            env = {**os.environ, "QNAP_HOST_SYS_ROOT": str(base / "sys"), "QNAP_HOST_PROC_ROOT": str(base / "proc"), "QNAP_HOST_CONFIG_ROOT": str(base / "config"),
                   "QNAP_PCIE_HOST_ROOT": str(base / "none"), "QNAP_PCIE_CACHE_ROOT": str(base / "cache"), "QNAP_PCIE_INCLUDE_FILE": str(base / "include.txt")}
            done = subprocess.run(["sh", str(PCIE)], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        cards, other = {}, {}
        for line in done.stdout.splitlines():
            if line.startswith("qnap_pcie_device_snapshot,"):
                (cards if "is_expansion=1" in line else other)[line.split("bdf=")[1].split(",")[0]] = line
        return cards, other, done.stdout

    def test_graphics_cards_are_found_without_a_driver_or_a_slot_label(self):
        cards, other, _ = self.collect({
            "0000:03:00.0": ("0x030000", "0x10de", "0x1fb1", ""),         # NVIDIA, driver package not installed
            "0000:08:00.0": ("0x030000", "0x8086", "0x56a6", ""),         # Intel Arc
            "0000:00:02.0": ("0x030000", "0x8086", "0x4e61", "i915"),     # the processor's own graphics
            "0000:0a:00.0": ("0x030000", "0x1a03", "0x2000", "ast")})     # the board's console chip
        self.assertEqual(set(cards), {"0000:03:00.0", "0000:08:00.0"})
        self.assertEqual(set(other), {"0000:00:02.0", "0000:0a:00.0"})
        self.assertIn("status=驱动未加载", cards["0000:03:00.0"])

    def test_a_card_nobody_knows_is_listed_and_can_be_marked(self):
        devices = {"0000:05:00.0": ("0x020000", "0x1fc9", "0x4027", "tn40xx"), "0000:06:00.0": ("0x060400", "0x1b21", "0x1806", "pcieport")}
        cards, other, output = self.collect(devices)
        self.assertEqual((set(cards), set(other)), (set(), {"0000:05:00.0"}))
        self.assertIn("other_devices=1i", output)
        cards, other, _ = self.collect(devices, include="0000:05:00.0\n$(touch /tmp/never)\n")
        self.assertEqual((set(cards), set(other)), ({"0000:05:00.0"}, set()))

    def test_nvidia_figures_under_another_package_name(self):
        row = "00000000:03:00.0, NVIDIA T400 4GB, 37, 4096, 1024, 51, 40, 18.52, 12, 30"
        _, _, output = self.collect({"0000:03:00.0": ("0x030000", "0x10de", "0x1ff2", "nvidia")}, qpkg="NVIDIA_GPU_DRV_V5", smi=row)
        self.assertIn("status=ok available=1i,gpu_rows=1i", output)
        self.assertIn("utilization_percent=37,memory_total_bytes=4294967296,memory_used_bytes=1073741824,memory_usage_percent=25.000,temperature_celsius=51,fan_percent=40,"
                      "power_watts=18.52,encoder_percent=12,decoder_percent=30", output)

    def test_names(self):
        self.assertEqual(pci_names.card_name("8086", "56a6"), "Intel Arc A310")
        self.assertEqual(pci_names.card_name("ffff", "0001"), "")
        labels = {"bdf": "0000:03:00.0", "model": "NVIDIA 0x1ff2", "vendor_id": "10de", "device_id": "1ff2"}
        got = pci_names.with_names([MetricSample("qnap_pcie_device_snapshot_present", labels, 1), MetricSample("qnap_pcie_gpu_temperature_celsius", {"bdf": "0000:03:00.0", "model": "NVIDIA 0x1ff2"}, 50),
                                    MetricSample("qnap_pcie_gpu_temperature_celsius", {"bdf": "0000:09:00.0", "model": "NVIDIA 0x1ff2"}, 50)])
        self.assertEqual([item.labels["model"] for item in got], ["NVIDIA T400 4GB / T400E"] * 2 + ["NVIDIA 0x1ff2"])


if __name__ == "__main__":
    unittest.main()
