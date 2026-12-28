"""CPU and memory agree with the NAS's own system pages: what is averaged, how it is counted, where it is shown."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app.collectors.manager import CollectorManager
from app.metrics import MetricSample, parse_prometheus_text
from app.services import host_figures as hf
from app.services.snmp_probe import get_values, probe
from tests.fake_snmp_agent import OCTETS, QNAP, FakeAgent

ROOT = Path(__file__).resolve().parents[1]
MB = 1024 ** 2


def load_exporter():
    spec = importlib.util.spec_from_file_location("qnap_realtime_alpha9", ROOT / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_proc(folder, meminfo, arc=None, where="lpl"):
    Path(folder, "meminfo").write_text("".join(f"{key}:  {value * 1024} kB\n" for key, value in meminfo.items()))
    if arc:
        path = Path(folder, where, "kstat/zfs")
        path.mkdir(parents=True)
        (path / "arcstats").write_text("13 1 0x01 96 26112\nname type data\n" + "".join(f"{key} 4 {value}\n" for key, value in arc.items()))


# A TS-673A sized machine, in MB: the kernel's own caches make the ways of counting differ clearly.
MEMINFO = {"MemTotal": 32000, "MemFree": 4000, "MemAvailable": 21000, "Buffers": 1000, "Cached": 15000, "SReclaimable": 3000}


class AveragingTests(unittest.TestCase):
    """Bursts between two readings must count, whenever they happen."""

    def run_exporter(self, reading_at):
        module = load_exporter()
        clock, ticks = [100.0], {"busy": 0.0, "idle": 0.0}

        def advance(seconds):
            # Busy during the first second of every five, idle for the rest: 20 % in truth.
            for _ in range(round(seconds * 10)):
                ticks["busy" if (clock[0] + 0.05) % 5 < 1 else "idle"] += 10
                clock[0] += 0.1

        def snapshot():
            return {"monotonic": clock[0], "wall": clock[0], "network": {}, "namespace_source": "test", "primary": "",
                    "cpu": {"cpu": [round(ticks["busy"]), 0, 0, round(ticks["idle"]), 0, 0, 0, 0, 0, 0]}}

        module.snapshot = snapshot
        module.system_lines = list
        shown = []
        with mock.patch.object(module.time, "sleep", advance):
            now = 0.0
            for at in reading_at:
                advance(max(0.0, at - now))
                now = at
                started = clock[0]
                text = module.refresh_for_prometheus()
                now += clock[0] - started
                values = {item.name: item.value for item in parse_prometheus_text(text) if item.labels.get("cpu", "total") == "total"}
                shown.append((values["qnap_host_cpu_usage_percent"], values["qnap_realtime_effective_scrape_interval_seconds"]))
        return shown

    def test_every_reading_is_the_true_average_wherever_it_falls(self):
        for offset in (0.0, 1.5, 3.0, 4.4):
            shown = self.run_exporter([offset + 5 * step for step in range(8)])
            for value, seconds in shown[1:]:
                self.assertAlmostEqual(value, 20.0, delta=1.0)
                self.assertGreaterEqual(seconds, 3.9)

    def test_a_manual_refresh_right_after_a_reading_does_not_shrink_the_window(self):
        shown = self.run_exporter([0, 5, 10, 15, 15.3, 16.1, 20])
        for value, seconds in shown[3:]:
            self.assertGreaterEqual(seconds, 4.4)
            self.assertLess(value, 41)

    def test_a_long_pause_starts_over_instead_of_averaging_over_it(self):
        self.assertLess(self.run_exporter([0, 5, 400])[-1][1], 2)


class MemoryTests(unittest.TestCase):
    def test_quts_hero_figures_match_what_its_resource_monitor_showed(self):
        # Published readings of one QuTS hero h5.2.8 NAS: Resource Monitor said 11.03 GB, 71.5 %.
        with tempfile.TemporaryDirectory() as folder:
            write_proc(folder, {"MemTotal": 15787, "MemFree": 1575, "Buffers": 3, "Cached": 423},
                       {"size": 6492646377, "evictable": 2590921728})
            raw = hf.read_memory(folder)
        used = hf.memory_ways(raw)["cache"]
        self.assertAlmostEqual(used / 1024 ** 3, 11.03, delta=0.03)
        self.assertAlmostEqual(used * 100 / raw["total"], 71.5, delta=0.3)

    def test_the_ways_of_counting(self):
        with tempfile.TemporaryDirectory() as folder:
            write_proc(folder, MEMINFO)
            ways = hf.memory_ways(hf.read_memory(folder))
        self.assertEqual({key: round(value / MB) for key, value in ways.items()},
                         {"cache": 12000, "cache_slab": 9000, "kernel": 11000, "all": 28000})

    def test_openzfs_path_and_missing_proc(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(hf.read_memory(folder))
            write_proc(folder, MEMINFO, {"size": 5, "evictable": 3}, where="spl")
            self.assertEqual(hf.read_memory(folder)["arc_evictable"], 3)


class ReportedTests(unittest.TestCase):
    def test_reads_qts_own_figures_over_snmp(self):
        data = dict(QNAP)
        data.update({hf.OID_CPU: (OCTETS, "15.90 %"), hf.OID_TOTAL: (OCTETS, "32000.0 MB"), hf.OID_FREE: (OCTETS, "23000.0 MB")})
        with FakeAgent(data) as agent:
            got = hf.parse_reported(get_values("127.0.0.1", "public", (hf.OID_CPU, hf.OID_TOTAL, hf.OID_FREE), port=agent.port))
            self.assertTrue(probe("127.0.0.1", "public", port=agent.port)["ok"])
        self.assertEqual(got["cpu"], 15.9)
        self.assertEqual(round(got["memory"]["used"] / MB), 9000)
        self.assertAlmostEqual(got["memory"]["percent"], 28.125)

    def test_units_missing_values_and_silence(self):
        gigabytes = hf.parse_reported({hf.OID_CPU: "3 %", hf.OID_TOTAL: "7.5 GB", hf.OID_FREE: "2.5GB"})
        self.assertAlmostEqual(gigabytes["memory"]["total"] / 1024 ** 3, 7.5)
        self.assertIsNone(hf.parse_reported({hf.OID_CPU: "4.0 %"})["memory"])
        self.assertIsNone(hf.parse_reported({}))
        self.assertIsNone(hf.parse_reported({hf.OID_CPU: "812 %", hf.OID_TOTAL: "0 MB", hf.OID_FREE: "0 MB"}))
        with FakeAgent({}) as agent:
            port = agent.port
        self.assertEqual(get_values("127.0.0.1", "public", (hf.OID_CPU,), port=port, timeout=0.2), {})


class LearningTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        write_proc(folder.name, MEMINFO)
        patcher = mock.patch.dict("os.environ", {"QNAP_HOST_PROC_ROOT": folder.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.saved, self.answer, self.now = [""], {}, [1000.0]
        self.figures = self.build()

    def build(self):
        return hf.HostFigures(lambda: self.saved[0], lambda text: self.saved.__setitem__(0, text), lambda: self.answer, lambda: self.now[0])

    def report(self, used=None, cpu=None, total=32000):
        self.answer = {"cpu": cpu, "memory": {"total": total * MB, "used": used * MB, "percent": used * 100 / total} if used is not None else None}

    def watch(self, times, busy=None, wait=None):
        for _ in range(times):
            self.now[0] += 10
            self.figures.observe(busy, wait)

    def shown(self):
        return round(self.figures.memory()["used"] / MB)

    def test_without_an_answer_the_usual_qnap_way_is_used(self):
        self.answer = None
        self.watch(5)
        self.assertEqual((self.figures.way("memory"), self.figures.way("cpu"), self.shown()), ("cache", "busy", 12000))
        self.assertEqual(self.figures.next_read(), hf.RETRY_EVERY)

    def test_settles_on_the_way_qts_counts_and_remembers_it(self):
        self.report(used=9010)
        self.watch(2)
        self.assertEqual(self.figures.way("memory"), "cache")
        self.watch(1)
        self.assertEqual((self.figures.way("memory"), self.shown()), ("cache_slab", 9000))
        self.assertEqual(self.build().way("memory"), "cache_slab")

    def test_shows_qts_own_figure_when_no_way_fits_and_falls_back_when_it_stops(self):
        self.report(used=20000)
        self.watch(3)
        self.assertEqual((self.figures.way("memory"), self.shown()), ("reported", 20000))
        self.now[0] += 60
        self.assertEqual((self.figures.way("memory"), self.shown()), ("cache", 12000))

    def test_ignores_another_nas(self):
        self.report(used=2000, total=8000)
        self.watch(10)
        self.assertEqual((self.figures.way("memory"), self.figures.reported), ("cache", None))

    def test_one_lost_answer_does_not_pause_the_reading(self):
        self.report(used=12000)
        self.watch(1)
        self.answer = None
        self.watch(2)
        self.assertEqual(self.figures.next_read(), hf.READ_EVERY)

    def test_cpu_is_judged_on_averages_and_only_when_the_disks_make_a_difference(self):
        rng = random.Random(1)
        for wait_share, truth, expected in ((8, "busy_iowait", "busy_iowait"), (8, "busy", "busy"), (0.5, "busy_iowait", "busy")):
            self.saved[0] = ""
            self.figures = self.build()
            for _ in range(120):
                busy = rng.uniform(5, 31)
                wait = busy + rng.uniform(0, 2 * wait_share)
                self.report(used=12000, cpu=max(0, (wait if truth == "busy_iowait" else busy) + rng.uniform(-5, 5)))
                self.watch(1, busy, wait)
            self.assertEqual(self.figures.way("cpu"), expected, (wait_share, truth))

    def test_a_stuck_cpu_figure_teaches_nothing(self):
        self.report(used=12000, cpu=40.0)
        self.watch(100, 10.0, 40.0)
        self.assertEqual(self.figures.way("cpu"), "busy")

    def test_the_users_choice_wins_and_is_kept(self):
        self.report(used=9000)
        self.watch(5)
        self.figures.choose(memory="all", cpu="busy_iowait")
        self.assertEqual((self.shown(), self.build().way("memory"), self.build().way("cpu")), (28000, "all", "busy_iowait"))
        self.figures.choose(memory="auto")
        self.assertEqual(self.figures.way("memory"), "cache_slab")
        for wrong in ({"memory": "guess"}, {"cpu": "reported"}):
            with self.assertRaises(ValueError):
                self.figures.choose(**wrong)
        self.saved[0] = json.dumps({"memory": "nonsense", "learned": ["x"]})
        self.assertEqual(self.build().way("memory"), "cache")

    def test_pages_history_and_alerts_get_the_same_figures(self):
        self.figures.choose(memory="cache_slab", cpu="busy_iowait")
        labels = {"cpu": "total"}
        samples = [MetricSample("qnap_host_cpu_usage_percent", labels, 10.0), MetricSample("qnap_host_cpu_active_percent", labels, 10.0),
                   MetricSample("qnap_host_cpu_usage_including_iowait_percent", labels, 18.0),
                   MetricSample("qnap_host_memory_used_percent", {"mode": "qts"}, 37.5), MetricSample("qnap_host_memory_arc_size", {"mode": "qts"}, 0.0)]
        got = {item.name: item.value for item in self.figures.apply(samples)}
        self.assertEqual((got["qnap_host_cpu_usage_percent"], got["qnap_host_cpu_active_percent"], got["qnap_host_memory_used_percent"]),
                         (18.0, 10.0, 28.125))

    def test_the_comparison_lists_every_way(self):
        self.report(used=9000, cpu=12.0)
        self.watch(6, 10.0, 13.0)
        now = self.now[0]
        page = self.figures.describe([{"ts": now - 70, "cpu_busy": 90, "cpu_wait": 95}, {"ts": now - 5, "cpu_busy": 8.0, "cpu_wait": 10.0},
                                      {"ts": now, "cpu_busy": 12.0, "cpu_wait": 16.0}])
        self.assertEqual([row["key"] for row in page["memory"]["rows"]], ["cache", "cache_slab", "kernel", "all"])
        self.assertEqual(page["memory"]["reported"]["percent"], 28.1)
        self.assertEqual(page["cpu"]["rows"][0], {"key": "busy", "now": 12.0, "average": 10.0})
        self.assertEqual(page["cpu"]["reported"], {"now": 12.0, "average": 12.0})


class CollectorTests(unittest.TestCase):
    def manager(self):
        return CollectorManager(None, lambda: False)

    def test_a_finished_process_leaves_the_list(self):
        async def run():
            manager = self.manager()
            line = 'qnap_process_cpu_percent{pid="%d",process="%s",user="admin"} %d\n'
            await manager._merge_samples(parse_prometheus_text(line % (10, "ffmpeg", 95) + line % (11, "emby", 5)), "process")
            await manager._merge_samples(parse_prometheus_text('qnap_fan_speed_rpm{fan_uid="1"} 900\n'), "fan")
            await manager._merge_samples(parse_prometheus_text(line % (11, "emby", 4)), "process")
            return await manager.summary()
        data = asyncio.run(run())
        self.assertEqual([(row["process"], row["cpu_percent"]) for row in data["processes"]], [("emby", 4)])
        self.assertEqual(len(data["fans"]), 1)

    def test_memory_is_live_before_and_after_the_host_exporter_answers(self):
        async def run(folder):
            manager = self.manager()
            with mock.patch.dict("os.environ", {"QNAP_HOST_PROC_ROOT": folder}):
                await manager._refresh_memory()
                first = (await manager.summary())["memory"]
                host = 'qnap_host_memory_%s{host="NAS",mode="qts",platform="qts"} %d\n'
                await manager._merge_samples(parse_prometheus_text(host % ("used_percent", 99) + host % ("total", 1)), "host")
                write_proc(folder, {**MEMINFO, "MemFree": 7200})
                await manager._refresh_memory()
                return first, (await manager.summary())["memory"], [item for item in await manager.snapshot() if item.name == "qnap_host_memory_used_percent"]
        with tempfile.TemporaryDirectory() as folder:
            write_proc(folder, MEMINFO)
            first, later, series = asyncio.run(run(folder))
        self.assertEqual((first["percent"], later["percent"], later["mode"], len(series)), (37.5, 27.5, "qts", 1))

    def test_one_minute_average(self):
        manager = self.manager()
        now = int(time.time())
        for age, cpu in ((120, 90), (50, 10), (20, None), (5, 20)):
            manager.recent.append({"ts": now - age, "cpu": cpu})
        self.assertEqual(manager.cpu_average(), 15.0)


if __name__ == "__main__":
    unittest.main()
