"""alpha.6: the Telegraf configurations run without Telegraf (EVALUATION.md S1).

The panel must see exactly what Telegraf's prometheus_client output served:
same metric names, labels and values, from the same configuration files.
"""
from __future__ import annotations

import importlib.util
import io
import os
import socket
import stat
import tempfile
import textwrap
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.fake_snmp_agent import FakeAgent

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("qnap_metrics_exporter", ROOT / "exporters/qnap-metrics-exporter/qnap-metrics-exporter.py")
mx = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mx)

ENV = {"NAS_IP": "127.0.0.1", "SNMP_COMMUNITY": "public", "QNAP_HOSTNAME": "QNAP-NAS"}

# Real output of the scripts (run against a Linux host while writing this test).
MEMORY = """qnap_host_memory,platform=qts,mode=qts total=8413253632,available=8139370496,used=273883136,used_percent=3.255377,free=7939850240,cached=197722112,buffered=1798144,kernel_available=7912062976,arc_size=0,arc_evictable=0,arc_display=0
qnap_host_platform,platform=qts,filesystem=ext2/ext3 info=1
qnap_host_memory_collector,mode=qts info=1
"""
PCIE = """qnap_pcie_nvidia_telemetry,method=none,status=package_missing available=0i,gpu_rows=0i
qnap_pcie_summary devices=0i,gpu_devices=0i,accelerator_devices=0i,nic_devices=0i,storage_devices=0i,collector_up=1i
"""


def metrics_of(text: str) -> dict[str, float]:
    """name{labels} -> value, as the panel's parser sees the page."""
    from app.metrics import parse_prometheus_text
    return {f"{s.name}{dict(sorted(s.labels.items()))}": s.value for s in parse_prometheus_text(text)}


class SnmpCodecTests(unittest.TestCase):
    def test_get_request_matches_the_rfc_encoding(self):
        client = mx.SnmpClient("127.0.0.1", community="public")
        packet = client._message(0xA0, 1, 0, 0, ["1.3.6.1.2.1.1.1.0"])
        self.assertEqual(packet.hex(), "302602010104067075626c6963a019020101020100020100300e300c06082b060102010101000500")

    def test_large_arcs_lengths_and_integers_round_trip(self):
        oid = "1.3.6.1.4.1.24681.1.3.11.1.6.4294967295"
        tag, body, _ = mx._read_tlv(mx._ber_oid(oid), 0)
        self.assertEqual(mx._decode_oid(body), oid)
        for value in (0, 1, 127, 128, 255, 256, -1, -129, 2**31 - 1, -(2**31)):
            tag, body, _ = mx._read_tlv(mx._ber_int(value), 0)
            self.assertEqual(mx._decode_value(tag, body), value)
        long = mx._tlv(0x04, b"x" * 300)
        self.assertEqual(long[:4], b"\x04\x82\x01\x2c")
        self.assertEqual(mx._read_tlv(long, 0)[1], b"x" * 300)
        self.assertEqual(mx._decode_value(0x46, b"\x00\xff\xff\xff\xff\xff"), 2**40 - 1)
        self.assertIsInstance(mx._decode_value(0x41, b"\x05"), mx.UInt)
        self.assertEqual(mx._decode_value(0x40, bytes([192, 168, 1, 100])), "192.168.1.100")

    def test_go_float_formatting(self):
        cases = {1.0: "1", 0.0: "0", -1.0: "-1", 45.0: "45", 0.5: "0.5", 123456.0: "123456", 1234567.0: "1.234567e+06",
                 1e6: "1e+06", 4000787030016.0: "4.000787030016e+12", 0.0001: "0.0001", 1e-05: "1e-05", -3.25: "-3.25"}
        for value, text in cases.items():
            self.assertEqual(mx.go_float(value), text, value)


class SnmpClientTests(unittest.TestCase):
    def test_get_walk_and_missing_values_over_udp(self):
        with FakeAgent() as agent:
            client = mx.SnmpClient("127.0.0.1", agent.port, "public", timeout=1, retries=0)
            values = client.get(["1.3.6.1.4.1.24681.1.3.5.0", "1.3.6.1.4.1.24681.1.3.6.0", "1.3.6.1.4.1.24681.1.3.99.0"])
            self.assertEqual(values, {"1.3.6.1.4.1.24681.1.3.5.0": 47, "1.3.6.1.4.1.24681.1.3.6.0": 39})
            rows = client.walk("1.3.6.1.4.1.24681.1.3.11.1.5")
            self.assertEqual(rows, [("1.3.6.1.4.1.24681.1.3.11.1.5.1", "WDC WD40EFRX-68N32N0"),
                                    ("1.3.6.1.4.1.24681.1.3.11.1.5.2", 'ST4000VN008, "NAS"=x')])
            self.assertTrue(all(kind == 0xA5 for kind, _ in agent.requests[1:]))
            # The last column of the MIB view ends the walk cleanly.
            self.assertEqual(client.walk("1.3.6.1.4.1.24681.1.3.16"), [("1.3.6.1.4.1.24681.1.3.16.0", 12345)])

    def test_lost_packet_is_retried_and_silence_times_out(self):
        with FakeAgent() as agent:
            agent.drop_next = 1
            client = mx.SnmpClient("127.0.0.1", agent.port, "public", timeout=0.3, retries=1)
            self.assertEqual(client.get(["1.3.6.1.4.1.24681.1.3.5.0"]), {"1.3.6.1.4.1.24681.1.3.5.0": 47})
            wrong = mx.SnmpClient("127.0.0.1", agent.port, "private", timeout=0.2, retries=1)
            started = time.monotonic()
            with self.assertRaises(mx.SnmpError):
                wrong.get(["1.3.6.1.4.1.24681.1.3.5.0"])
            self.assertLess(time.monotonic() - started, 2)

    def test_agent_address_forms(self):
        self.assertEqual(mx.parse_agent("udp://192.168.1.100:161"), ("192.168.1.100", 161))
        self.assertEqual(mx.parse_agent("udp://nas.local"), ("nas.local", 161))
        self.assertEqual(mx.parse_agent("10.0.0.2:1161"), ("10.0.0.2", 1161))
        self.assertEqual(mx.parse_agent("udp://[fd00::2]:161"), ("fd00::2", 161))


class LineProtocolTests(unittest.TestCase):
    def test_real_script_output_parses(self):
        metrics, errors = mx.parse_lines(MEMORY + PCIE)
        self.assertEqual(errors, [])
        self.assertEqual([m.name for m in metrics][:3], ["qnap_host_memory", "qnap_host_platform", "qnap_host_memory_collector"])
        self.assertEqual(metrics[1].tags, {"platform": "qts", "filesystem": "ext2/ext3"})
        self.assertEqual(metrics[0].fields["used_percent"], 3.255377)
        self.assertEqual(metrics[3].fields, {"available": 0, "gpu_rows": 0})
        self.assertIsInstance(metrics[3].fields["available"], int)

    def test_escapes_types_and_bad_lines(self):
        line = r'qnap\ pcie\,x,name=WDC\ WD40\,EFRX,eq=a\=b text="say \"hi\", ok",u=5u,b=t,f=-1.5e3,i=-7i 1700000000000000000'
        metric = mx.parse_line(line)
        self.assertEqual(metric.name, "qnap pcie,x")
        self.assertEqual(metric.tags, {"name": "WDC WD40,EFRX", "eq": "a=b"})
        self.assertEqual(metric.fields, {"text": 'say "hi", ok', "u": 5, "b": True, "f": -1500.0, "i": -7})
        self.assertIsInstance(metric.fields["u"], mx.UInt)
        self.assertEqual(metric.time, 1700000000000000000)
        metrics, errors = mx.parse_lines("ok v=1\nbroken\n# comment\n\nalso bad=\nfine,a=b v=2i\n")
        self.assertEqual([m.name for m in metrics], ["ok", "fine"])
        self.assertEqual(len(errors), 2)

    def test_written_lines_read_back_the_same(self):
        metric = mx.Metric("qnap_disk_inventory", {"disk_model": 'ST4000VN008, "NAS"=x', "index": "2", "host": "QNAP-NAS"},
                           {"capacity_bytes": mx.UInt(4000787030016), "note": 'a "b"\\c', "ok": True, "t": 1.5}, 123)
        line = mx.format_line(metric)
        self.assertEqual(line.split(" ")[0][:20], "qnap_disk_inventory,")
        self.assertTrue(line.endswith(" 123"))
        back = mx.parse_line(line)
        self.assertEqual(back.tags, metric.tags)
        self.assertEqual(back.fields, {"capacity_bytes": 4000787030016, "note": 'a "b"\\c', "ok": True, "t": 1.5})


class PrometheusOutputTests(unittest.TestCase):
    def test_telegraf_naming_and_labels(self):
        out = mx.PrometheusOutput()
        metrics, _ = mx.parse_lines(textwrap.dedent('''\
            gpu,bdf=0000:01:00.0 name="RTX 3060",utilization_percent=12i,on=true,value=3
            plain value=7
            weird.name,bad-tag=x,__reserved=y odd-field=1
            '''))
        for metric in metrics:
            metric.tags.setdefault("host", "QNAP-NAS")
        out.add(metrics)
        page = out.render().decode()
        self.assertIn("# HELP gpu_utilization_percent Telegraf collected metric\n# TYPE gpu_utilization_percent untyped\n", page)
        self.assertIn('gpu_utilization_percent{bdf="0000:01:00.0",host="QNAP-NAS",name="RTX 3060"} 12\n', page)
        self.assertIn('gpu{bdf="0000:01:00.0",host="QNAP-NAS",name="RTX 3060"} 3\n', page)  # field "value"
        self.assertNotIn("gpu_on", page)  # booleans are dropped
        self.assertNotIn("gpu_name", page)  # strings become labels, not metrics
        self.assertIn('plain{host="QNAP-NAS"} 7\n', page)
        self.assertIn('weird_name_odd_field{bad_tag="x",host="QNAP-NAS"} 1\n', page)  # "__" labels are reserved

    def test_samples_are_keyed_by_tags_and_expire(self):
        clock = [100.0]
        out = mx.PrometheusOutput(expiration=120, clock=lambda: clock[0])
        out.add([mx.Metric("m", {"a": "1"}, {"v": 1, "s": "old"})])
        out.add([mx.Metric("m", {"a": "1"}, {"v": 2, "s": "new"})])
        out.add([mx.Metric("m", {"a": "2"}, {"v": 3})])
        page = out.render().decode()
        self.assertIn('m_v{a="1",s="new"} 2\n', page)
        self.assertNotIn('s="old"', page)
        self.assertIn('m_v{a="2"} 3\n', page)
        clock[0] += 60
        out.add([mx.Metric("m", {"a": "2"}, {"v": 4})])
        clock[0] += 61
        page = out.render().decode()
        self.assertNotIn('a="1"', page)
        self.assertIn('m_v{a="2"} 4\n', page)
        clock[0] += 500
        self.assertEqual(out.render(), b"")
        forever = mx.PrometheusOutput(expiration=0, clock=lambda: clock[0])
        forever.add([mx.Metric("m", {}, {"v": 1})])
        clock[0] += 10**6
        self.assertIn(b"m_v 1\n", forever.render())

    def test_label_values_are_escaped(self):
        out = mx.PrometheusOutput()
        out.add([mx.Metric("m", {"t": 'a"b\\c\nd'}, {"v": 1})])
        self.assertIn('m_v{t="a\\"b\\\\c\\nd"} 1\n', out.render().decode())


class ConfigTests(unittest.TestCase):
    def test_every_shipped_config_loads_with_the_supported_plugins(self):
        for rel in ("exporters/qnap-exporter/telegraf.conf", "exporters/qnap-host-exporter/telegraf.conf",
                    "exporters/qnap-pcie-exporter/telegraf.conf", "exporters/qnap-host-exporter/qnap-disk-once.conf"):
            config = mx.load_config(str(ROOT / rel), ENV)
            inputs = mx.build_inputs(config)
            self.assertTrue(inputs, rel)
        snmp = mx.Exporter(str(ROOT / "exporters/qnap-exporter/telegraf.conf"), ENV)
        self.assertEqual((snmp.port, snmp.output.expiration, [i.interval for i in snmp.inputs]), (9273, 0.0, [10.0, 60.0, 10.0]))
        host = mx.Exporter(str(ROOT / "exporters/qnap-host-exporter/telegraf.conf"), ENV)
        self.assertEqual((host.port, host.output.expiration, [i.timeout for i in host.inputs]), (9274, 120.0, [5.0, 10.0, 5.0, 5.0]))
        pcie = mx.Exporter(str(ROOT / "exporters/qnap-pcie-exporter/telegraf.conf"), ENV)
        self.assertEqual((pcie.port, pcie.output.expiration, pcie.inputs[0].timeout), (9275, 90.0, 20.0))
        self.assertEqual(snmp.inputs[0].agents, [("127.0.0.1", 161)])
        self.assertEqual(snmp.inputs[0].config["community"], "public")
        self.assertEqual(snmp.agent["hostname"], "QNAP-NAS")

    def test_environment_and_durations(self):
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as handle:
            handle.write('# ${NOT_EXPANDED}\n[agent]\n  hostname = "${H:-fallback}"\n  interval = "1m30s"\n')
        try:
            config = mx.load_config(handle.name, {})
            self.assertEqual(config["agent"]["hostname"], "fallback")
            self.assertEqual(mx.agent_settings(config)["interval"], 90.0)
        finally:
            os.unlink(handle.name)
        self.assertEqual(mx.parse_duration("0s"), 0.0)
        self.assertEqual(mx.parse_duration("500ms"), 0.5)
        with self.assertRaises(ValueError):
            mx.parse_duration("5 minutes")

    def test_unsupported_plugins_are_refused(self):
        with self.assertRaises(ValueError):
            mx.build_inputs({"inputs": {"cpu": [{}]}})
        with self.assertRaises(ValueError):
            mx.build_inputs({"inputs": {"snmp": [{"version": 3}]}})


class SnmpInputTests(unittest.TestCase):
    def snmp_exporter(self, agent):
        exporter = mx.Exporter(str(ROOT / "exporters/qnap-exporter/telegraf.conf"), ENV)
        for plugin in exporter.inputs:
            plugin.agents = [("127.0.0.1", agent.port)]
        return exporter

    def test_qnap_temperatures_disks_and_fans_come_out_as_with_telegraf(self):
        with FakeAgent() as agent:
            exporter = self.snmp_exporter(agent)
            for index in range(3):
                exporter.collect(index)
        page = exporter.output.render().decode()
        got = metrics_of(page)
        self.assertEqual(got["qnap_system_cpu_temperature_celsius{'host': 'QNAP-NAS', 'source': '127.0.0.1'}"], 47)
        self.assertEqual(got["qnap_system_system_temperature_celsius{'host': 'QNAP-NAS', 'source': '127.0.0.1'}"], 39)
        disk = ("qnap_disk_temperature_celsius{'disk_description': 'HDD2', 'disk_id': '2', 'disk_model': 'ST4000VN008, \"NAS\"=x', "
                "'host': 'QNAP-NAS', 'index': '2', 'source': '127.0.0.1'}")
        self.assertEqual(got[disk], 38)
        fan = "qnap_snmp_fan_speed_rpm{'fan_id': '1', 'fan_name': 'System FAN 1', 'host': 'QNAP-NAS', 'index': '1', 'source': '127.0.0.1'}"
        self.assertEqual(got[fan], 980)
        self.assertEqual(len(got), 2 + 2 + 2)

    def test_unreachable_nas_keeps_the_last_values_like_telegraf(self):
        with FakeAgent() as agent:
            exporter = self.snmp_exporter(agent)
            exporter.collect(0)
        for plugin in exporter.inputs:
            plugin.config = dict(plugin.config, timeout="200ms", retries=0)
        with _quiet():
            exporter.collect(0)
        self.assertIn("timeout", exporter.last_errors[0])
        self.assertIn("qnap_system_cpu_temperature_celsius", exporter.output.render().decode())

    def test_disk_inventory_once_feeds_the_host_exporter(self):
        with FakeAgent() as agent, tempfile.TemporaryDirectory() as tmp:
            conf = (ROOT / "exporters/qnap-host-exporter/qnap-disk-once.conf").read_text(encoding="utf-8")
            path = Path(tmp) / "once.conf"
            path.write_text(conf.replace("${NAS_IP}:161", f"127.0.0.1:{agent.port}"), encoding="utf-8")
            out = io.StringIO()
            self.assertEqual(mx.run_once(str(path), out, ENV), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(line.startswith("qnap_disk_inventory,") for line in lines))
        self.assertIn("capacity_bytes=4000787030016i", lines[0])
        # The cached lines are read back through the host exporter's exec input.
        metrics, errors = mx.parse_lines(out.getvalue())
        self.assertEqual(errors, [])
        output = mx.PrometheusOutput()
        output.add(metrics)
        got = metrics_of(output.render().decode())
        key = ("qnap_disk_inventory_capacity_bytes{'disk_id': '2', 'disk_model': 'ST4000VN008, \"NAS\"=x', 'host': 'QNAP-NAS', "
               "'index': '2', 'source': '127.0.0.1', 'status': 'GOOD'}")
        self.assertEqual(got[key], 4000787030016)

    def test_once_reports_failure_when_the_nas_does_not_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            conf = (ROOT / "exporters/qnap-host-exporter/qnap-disk-once.conf").read_text(encoding="utf-8")
            conf = conf.replace("${NAS_IP}:161", f"127.0.0.1:{port}").replace('timeout = "30s"', 'timeout = "200ms"')
            path = Path(tmp) / "once.conf"
            path.write_text(conf, encoding="utf-8")
            out = io.StringIO()
            with _quiet():
                self.assertEqual(mx.run_once(str(path), out, ENV), 1)
            sock.close()
        self.assertEqual(out.getvalue(), "")


class _quiet:
    def __enter__(self):
        self.saved = mx.sys.stderr
        mx.sys.stderr = io.StringIO()

    def __exit__(self, *exc):
        mx.sys.stderr = self.saved


class ExecInputTests(unittest.TestCase):
    def script(self, tmp, body):
        path = Path(tmp) / "s.sh"
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    def test_success_failure_timeout_and_bad_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = mx.ExecInput({"commands": [["/bin/sh", self.script(tmp, f"cat <<'EOF'\n{MEMORY}EOF\n")]], "timeout": "5s"}, "QNAP-NAS")
            metrics, errors = good.gather()
            self.assertEqual(errors, [])
            self.assertEqual(len(metrics), 3)
            self.assertTrue(all(m.tags["host"] == "QNAP-NAS" for m in metrics))
            failing = mx.ExecInput({"commands": [["/bin/sh", "-c", "echo 'm v=1'; echo boom >&2; exit 3"]]}, "h")
            metrics, errors = failing.gather()
            self.assertEqual(metrics, [])
            self.assertIn("exit status 3 boom", errors[0])
            started = time.monotonic()
            slow = mx.ExecInput({"commands": [["/bin/sh", "-c", "sleep 30 & sleep 30"]], "timeout": "300ms"}, "h")
            metrics, errors = slow.gather()
            self.assertLess(time.monotonic() - started, 5)
            self.assertIn("timed out", errors[0])
            mixed = mx.ExecInput({"commands": [["/bin/sh", "-c", "echo 'a v=1'; echo nonsense; echo 'b,host=x v=2'"]]}, "h")
            metrics, errors = mixed.gather()
            self.assertEqual([(m.name, m.tags["host"]) for m in metrics], [("a", "h"), ("b", "x")])
            self.assertEqual(len(errors), 1)


class ServingTests(unittest.TestCase):
    def test_http_page_on_loopback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.conf"
            path.write_text(textwrap.dedent('''\
                [agent]
                  interval = "60s"
                  hostname = "QNAP-NAS"
                [[outputs.prometheus_client]]
                  listen = ":0"
                  expiration_interval = "2m"
                [[inputs.exec]]
                  commands = [["/bin/sh", "-c", "echo 'qnap_host_disk,volume=CACHEDEV1_DATA total=1000'"]]
                  data_format = "influx"
                '''), encoding="utf-8")
            exporter = mx.Exporter(str(path), ENV)
            server = exporter.start("127.0.0.1")
            try:
                port = server.server_address[1]
                deadline = time.monotonic() + 5
                while True:
                    body = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=2).read().decode()
                    if body or time.monotonic() > deadline:
                        break
                    time.sleep(0.05)
                self.assertIn('qnap_host_disk_total{host="QNAP-NAS",volume="CACHEDEV1_DATA"} 1000', body)
                with self.assertRaises(urllib.error.HTTPError):
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/other", timeout=2)
            finally:
                server.shutdown()
                server.server_close()


class PackagingTests(unittest.TestCase):
    def test_telegraf_is_gone_from_the_image_and_processes(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("FROM telegraf", dockerfile)
        self.assertNotIn("telegraf-build", dockerfile)
        self.assertNotIn("/usr/local/bin/telegraf", dockerfile)
        self.assertIn("COPY exporters/qnap-metrics-exporter/qnap-metrics-exporter.py /usr/local/bin/", dockerfile)
        supervisor = (ROOT / "config/supervisord.conf").read_text(encoding="utf-8")
        self.assertNotIn("command=/usr/local/bin/telegraf", supervisor)
        runner = (ROOT / "exporters/qnap-python-exporters.py").read_text(encoding="utf-8")
        self.assertIn('"qnap-metrics-exporter"', runner)
        entry = (ROOT / "exporters/qnap-host-exporter/qnap-host-entrypoint.sh").read_text(encoding="utf-8")
        self.assertNotIn("exec telegraf", entry)
        self.assertTrue(entry.rstrip().endswith("wait"))
        refresh = (ROOT / "exporters/qnap-host-exporter/qnap-refresh-disks.sh").read_text(encoding="utf-8")
        self.assertIn("qnap-metrics-exporter.py --once /etc/telegraf/qnap-disk-once.conf", refresh)
        self.assertNotIn("telegraf --once", refresh)
        apply_sh = (ROOT / "scripts/package/apply.sh").read_text(encoding="utf-8")
        self.assertNotIn("telegraf --version", apply_sh)


if __name__ == "__main__":
    unittest.main()


class IsolationTests(unittest.TestCase):
    """alpha.7 (EVALUATION.md R1, R2): one exporter's trouble stays with that exporter."""

    def test_quotes_in_environment_values_survive(self):
        config = mx.load_config(str(ROOT / "exporters/qnap-exporter/telegraf.conf"),
                                {"NAS_IP": "10.0.0.2", "SNMP_COMMUNITY": 'pub"l\\ic', "QNAP_HOSTNAME": 'nas "1"'})
        self.assertEqual(config["inputs"]["snmp"][0]["community"], 'pub"l\\ic')
        self.assertEqual(config["agent"]["hostname"], 'nas "1"')

    def test_a_broken_config_is_retried_without_raising(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.conf"
            path.write_text("[agent\n", encoding="utf-8")
            with _quiet():
                thread = threading.Thread(target=mx.run_config, args=(str(path), 0.1), daemon=True)
                thread.start()
                time.sleep(0.3)
                self.assertTrue(thread.is_alive())
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", 0))
                    port = probe.getsockname()[1]
                path.write_text(textwrap.dedent(f'''\
                    [agent]
                      hostname = "h"
                    [[outputs.prometheus_client]]
                      listen = ":{port}"
                    [[inputs.exec]]
                      commands = [["/bin/sh", "-c", "echo 'ok v=1'"]]
                    '''), encoding="utf-8")
                thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            deadline = time.monotonic() + 5
            body = ""
            while time.monotonic() < deadline and "ok_v" not in body:
                try:
                    body = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=1).read().decode()
                except OSError:
                    pass
                time.sleep(0.05)
            self.assertIn('ok_v{host="h"} 1', body)

    def test_python_exporters_wait_for_a_taken_port(self):
        import threading
        spec = importlib.util.spec_from_file_location("realtime_for_test", ROOT / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py")
        realtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(realtime)
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        realtime.PORT = blocker.getsockname()[1]
        realtime.BIND = "127.0.0.1"
        realtime.BIND_RETRY_SECONDS = 0.1
        out = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(out):
            thread = threading.Thread(target=realtime.serve_forever, args=(realtime.Handler,), daemon=True)
            thread.start()
            time.sleep(0.35)
            self.assertTrue(thread.is_alive())
            blocker.close()
            deadline = time.monotonic() + 5
            answered = False
            while time.monotonic() < deadline and not answered:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{realtime.PORT}/metrics", timeout=1).read()
                    answered = True
                except OSError:
                    time.sleep(0.05)
        self.assertTrue(answered)
        self.assertIn("retrying in 0.1 s", out.getvalue())
