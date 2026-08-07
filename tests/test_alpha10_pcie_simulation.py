from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'exporters/qnap-pcie-exporter/qnap-pcie-collect.sh'


def write(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding='utf-8')


def make_device(sys_root: Path, bdf: str, class_code: str, vendor: str, device: str, driver: str, slot: str | None = None) -> Path:
    dev = sys_root / 'bus/pci/devices' / bdf
    dev.mkdir(parents=True, exist_ok=True)
    write(dev / 'class', f'0x{class_code}\n')
    write(dev / 'vendor', f'0x{vendor}\n')
    write(dev / 'device', f'0x{device}\n')
    write(dev / 'current_link_speed', '8.0 GT/s PCIe\n')
    write(dev / 'current_link_width', '4\n')
    if slot is not None:
        write(dev / 'physical_slot', f'{slot}\n')
    driver_dir = sys_root / 'fake-drivers' / driver
    driver_dir.mkdir(parents=True, exist_ok=True)
    (dev / 'driver').symlink_to(driver_dir)
    return dev


def add_nic(sys_root: Path, dev: Path, iface: str, speed: int) -> None:
    ifdir = sys_root / 'class/net' / iface
    (ifdir / 'statistics').mkdir(parents=True, exist_ok=True)
    (ifdir / 'device').symlink_to(dev)
    write(ifdir / 'statistics/rx_bytes', '1000000\n')
    write(ifdir / 'statistics/tx_bytes', '2000000\n')
    write(ifdir / 'statistics/rx_errors', '1\n')
    write(ifdir / 'statistics/tx_errors', '2\n')
    write(ifdir / 'statistics/rx_dropped', '3\n')
    write(ifdir / 'statistics/tx_dropped', '4\n')
    write(ifdir / 'speed', f'{speed}\n')
    write(ifdir / 'operstate', 'up\n')


def add_nvme(sys_root: Path, dev: Path) -> None:
    ctrl = sys_root / 'class/nvme/nvme0'
    ctrl.mkdir(parents=True, exist_ok=True)
    (ctrl / 'device').symlink_to(dev)
    write(ctrl / 'model', 'Simulated NVMe\n')
    block = sys_root / 'class/block/nvme0n1'
    block.mkdir(parents=True, exist_ok=True)
    write(block / 'size', '1953525168\n')
    write(block / 'stat', '10 0 200 0 20 0 400 0 0 0 0\n')


class Alpha10PcieSimulationTests(unittest.TestCase):
    def test_supported_device_matrix_without_fake_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_root = root / 'sys'
            proc_root = root / 'proc'
            config_root = root / 'config'
            host_root = root / 'host-root'
            cache_root = root / 'cache'
            for path in (sys_root / 'bus/pci/devices', sys_root / 'bus/pci/slots', sys_root / 'class/net', sys_root / 'class/nvme', sys_root / 'class/block', proc_root, config_root, host_root, cache_root):
                path.mkdir(parents=True, exist_ok=True)

            nvidia = make_device(sys_root, '0000:01:00.0', '030000', '10de', '1f82', 'nvidia', '1')
            amd = make_device(sys_root, '0000:02:00.0', '030000', '1002', '73bf', 'amdgpu', '2')
            intel_gpu = make_device(sys_root, '0000:03:00.0', '030200', '8086', '56a0', 'i915', '3')
            intel_nic = make_device(sys_root, '0000:04:00.0', '020000', '8086', '10fb', 'ixgbe', '4')
            mellanox = make_device(sys_root, '0000:05:00.0', '020000', '15b3', '1017', 'mlx5_core', '5')
            nvme = make_device(sys_root, '0000:06:00.0', '010802', '144d', 'a808', 'nvme', '6')
            sas = make_device(sys_root, '0000:07:00.0', '010700', '1000', '0097', 'mpt3sas', None)
            sata = make_device(sys_root, '0000:08:00.0', '010601', '1b4b', '9230', 'ahci', '8')
            usb = make_device(sys_root, '0000:09:00.0', '0c0330', '8086', '15ee', 'xhci_hcd', '9')
            fc = make_device(sys_root, '0000:0a:00.0', '0c0400', '1077', '2261', 'qla2xxx', None)
            wifi = make_device(sys_root, '0000:0b:00.0', '0d0000', '8086', '2725', 'iwlwifi', '11')
            ai = make_device(sys_root, '0000:0c:00.0', '120000', '1e60', '2864', 'hailo_pci', None)

            add_nic(sys_root, intel_nic, 'eth10', 10000)
            add_nic(sys_root, mellanox, 'eth25', 25000)
            add_nvme(sys_root, nvme)

            env = os.environ.copy()
            env.update({
                'QNAP_HOST_SYS_ROOT': str(sys_root),
                'QNAP_HOST_PROC_ROOT': str(proc_root),
                'QNAP_HOST_CONFIG_ROOT': str(config_root),
                'QNAP_PCIE_HOST_ROOT': str(host_root),
                'QNAP_PCIE_CACHE_ROOT': str(cache_root),
                'QNAP_PCIE_INCLUDE_BDFS': '',
                'QNAP_PCIE_EXCLUDE_BDFS': '',
            })
            completed = subprocess.run(['/bin/sh', str(SCRIPT)], env=env, text=True, capture_output=True, timeout=15)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            output = completed.stdout

            snapshots = [line for line in output.splitlines() if line.startswith('qnap_pcie_device_snapshot,')]
            self.assertEqual(len(snapshots), 12, output)
            for category in ('GPU', 'Ethernet_NIC', 'NVMe/QM2', 'SAS/HBA', 'SATA/HBA', 'USB/Thunderbolt', 'Fibre_Channel', 'Wi-Fi', 'AI_Accelerator'):
                self.assertIn(f'category={category}', output)

            gpu_lines = [line for line in output.splitlines() if line.startswith('qnap_pcie_gpu,')]
            self.assertEqual(len(gpu_lines), 3, output)
            accelerator_lines = [line for line in output.splitlines() if line.startswith('qnap_pcie_accelerator,')]
            self.assertEqual(len(accelerator_lines), 1, output)
            self.assertIn('bdf=0000:0c:00.0', accelerator_lines[0])
            self.assertEqual(accelerator_lines[0].rsplit(' ', 1)[1], 'present=1i')

            nic_lines = [line for line in output.splitlines() if line.startswith('qnap_pcie_nic,')]
            self.assertEqual(len(nic_lines), 2, output)
            self.assertIn('speed_mbps=10000', output)
            self.assertIn('speed_mbps=25000', output)

            storage_lines = [line for line in output.splitlines() if line.startswith('qnap_pcie_storage,')]
            self.assertEqual(len(storage_lines), 1, output)
            self.assertIn('device=nvme0n1', storage_lines[0])
            self.assertNotIn('bdf=0000:07:00.0', '\n'.join(storage_lines))
            self.assertNotIn('bdf=0000:08:00.0', '\n'.join(storage_lines))

            self.assertIn('qnap_pcie_summary devices=12i,gpu_devices=3i,accelerator_devices=1i,nic_devices=2i,storage_devices=1i,collector_up=1i', output)


if __name__ == '__main__':
    unittest.main()
