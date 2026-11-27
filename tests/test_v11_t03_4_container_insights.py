from __future__ import annotations

import unittest
import json
import socketserver
import tempfile
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from app.services.docker_container_insights import decode_docker_log_stream, parse_container_stats
from app.services.docker_engine import DockerEngineClient, DockerEngineError

CONTAINER_ID = "a" * 64


def frame(stream: int, payload: bytes) -> bytes:
    return bytes([stream, 0, 0, 0]) + len(payload).to_bytes(4, "big") + payload


class _UnixServer(socketserver.UnixStreamServer):
    allow_reuse_address = True


class _InsightsHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        return

    def _send(self, body: bytes, content_type: str = "application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/_ping":
            self._send(b"OK", "text/plain")
        elif self.path == "/version":
            self._send(json.dumps({"Version": "27.5.1", "ApiVersion": "1.44", "Os": "linux", "Arch": "amd64"}).encode())
        elif self.path.startswith(f"/v1.44/containers/{CONTAINER_ID}/stats"):
            payload = {
                "cpu_stats": {"cpu_usage": {"total_usage": 300}, "system_cpu_usage": 1000, "online_cpus": 2},
                "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 500},
                "memory_stats": {"usage": 300, "limit": 1000, "stats": {"inactive_file": 100}},
                "networks": {"eth0": {"rx_bytes": 100, "tx_bytes": 200}},
                "blkio_stats": {"io_service_bytes_recursive": [{"op": "Read", "value": 4096}]},
                "pids_stats": {"current": 4},
            }
            self._send(json.dumps(payload).encode())
        elif self.path.startswith(f"/v1.44/containers/{CONTAINER_ID}/logs?"):
            self._send(frame(1, b"real socket log\n") + frame(2, b"stderr\n"), "application/vnd.docker.raw-stream")
        else:
            self.send_error(404)


class DockerStatsParserTests(unittest.TestCase):
    def test_parses_cpu_memory_network_block_io_and_pids(self):
        payload = {
            "cpu_stats": {"cpu_usage": {"total_usage": 300}, "system_cpu_usage": 1000, "online_cpus": 2},
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 500},
            "memory_stats": {"usage": 300, "limit": 1000, "stats": {"inactive_file": 100}},
            "networks": {"eth0": {"rx_bytes": 100, "tx_bytes": 200}, "eth1": {"rx_bytes": 50, "tx_bytes": 75}},
            "blkio_stats": {"io_service_bytes_recursive": [{"op": "Read", "value": 4096}, {"op": "Write", "value": 8192}]},
            "pids_stats": {"current": 7},
        }
        result = parse_container_stats(payload)
        self.assertEqual(result["cpu"]["percent"], 80.0)
        self.assertEqual(result["memory"]["working_set_bytes"], 200)
        self.assertEqual(result["memory"]["percent"], 20.0)
        self.assertEqual(result["network"]["rx_bytes"], 150)
        self.assertEqual(result["network"]["tx_bytes"], 275)
        self.assertEqual(result["block_io"]["read_bytes"], 4096)
        self.assertEqual(result["block_io"]["write_bytes"], 8192)
        self.assertEqual(result["pids"]["current"], 7)

    def test_missing_metrics_remain_none_not_fabricated(self):
        result = parse_container_stats({})
        self.assertIsNone(result["cpu"]["percent"])
        self.assertIsNone(result["memory"]["usage_bytes"])
        self.assertIsNone(result["network"]["rx_bytes"])
        self.assertIsNone(result["block_io"]["read_bytes"])
        self.assertIsNone(result["pids"]["current"])

    def test_cpu_zero_system_delta_is_unavailable(self):
        payload = {
            "cpu_stats": {"cpu_usage": {"total_usage": 300}, "system_cpu_usage": 1000, "online_cpus": 2},
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
        }
        self.assertIsNone(parse_container_stats(payload)["cpu"]["percent"])

    def test_memory_inactive_file_does_not_underflow(self):
        payload = {"memory_stats": {"usage": 50, "limit": 100, "stats": {"inactive_file": 100}}}
        result = parse_container_stats(payload)
        self.assertEqual(result["memory"]["working_set_bytes"], 0)
        self.assertEqual(result["memory"]["percent"], 0.0)


class DockerLogDecoderTests(unittest.TestCase):
    def test_decodes_stdout_and_stderr_multiplex_frames(self):
        raw = frame(1, b"2026-11-25T10:00:00Z hello\n") + frame(2, b"warning\n")
        result = decode_docker_log_stream(raw)
        self.assertEqual(result["stdout"], ["2026-11-25T10:00:00Z hello"])
        self.assertEqual(result["stderr"], ["warning"])
        self.assertEqual([item["stream"] for item in result["lines"]], ["stdout", "stderr"])

    def test_supports_tty_plain_text(self):
        result = decode_docker_log_stream(b"line one\nline two\n")
        self.assertEqual(result["stdout"], ["line one", "line two"])
        self.assertEqual(result["stderr"], [])

    def test_strips_ansi_and_control_characters(self):
        result = decode_docker_log_stream(b"\x1b[31mred\x1b[0m\x00\x07\n")
        self.assertEqual(result["stdout"], ["red"])

    def test_bounds_line_count_and_line_length(self):
        result = decode_docker_log_stream((b"x" * 5000 + b"\n") * 5, max_lines=3)
        self.assertEqual(len(result["stdout"]), 3)
        self.assertEqual(len(result["stdout"][0]), 4096)
        self.assertTrue(result["truncated"])


class DockerEngineInsightsTests(unittest.TestCase):
    def setUp(self):
        self.client = DockerEngineClient("/tmp/docker.sock", enabled=True)

    def test_stats_uses_non_streaming_endpoint(self):
        payload = {"cpu_stats": {}, "precpu_stats": {}, "memory_stats": {}}
        with patch.object(self.client, "_request", return_value=payload) as request:
            result = self.client.container_stats(CONTAINER_ID)
        self.assertEqual(result["container_id"], CONTAINER_ID)
        self.assertIn("stats", result)
        self.assertEqual(request.call_args.args[0], f"/containers/{CONTAINER_ID}/stats?stream=false")

    def test_logs_uses_bounded_tail_and_raw_bytes(self):
        raw = frame(1, b"hello\n")
        with patch.object(self.client, "_request", return_value=raw) as request:
            result = self.client.container_logs(CONTAINER_ID, tail=9999)
        self.assertEqual(result["tail"], 500)
        self.assertEqual(result["stdout"], ["hello"])
        self.assertTrue(request.call_args.kwargs["raw_bytes"])
        self.assertEqual(request.call_args.kwargs["max_bytes"], 1024 * 1024)

    def test_invalid_container_id_rejected_before_request(self):
        with patch.object(self.client, "_request") as request:
            with self.assertRaises(Exception):
                self.client.container_stats("../../etc/passwd")
            with self.assertRaises(Exception):
                self.client.container_logs("bad-id")
        request.assert_not_called()

    def test_logs_rejects_non_bytes_response(self):
        with patch.object(self.client, "_request", return_value="not bytes"):
            with self.assertRaises(Exception):
                self.client.container_logs(CONTAINER_ID)

    def test_inspect_exposes_health_status_without_health_log_output(self):
        payload = {
            "Id": CONTAINER_ID,
            "Name": "/demo",
            "Config": {"Image": "nginx", "Labels": {}, "Env": []},
            "State": {"Status": "running", "Running": True, "ExitCode": 0,
                      "Health": {"Status": "unhealthy", "FailingStreak": 2,
                                 "Log": [{"Output": "sensitive health output"}]}},
            "HostConfig": {}, "Mounts": [], "NetworkSettings": {"Networks": {}},
        }
        with patch.object(self.client, "_request", return_value=payload):
            result = self.client.inspect_container(CONTAINER_ID)
        self.assertEqual(result["health"]["status"], "unhealthy")
        self.assertEqual(result["health"]["failing_streak"], 2)
        self.assertNotIn("sensitive health output", str(result))

    def test_real_unix_socket_stats_and_logs_transport(self):
        with tempfile.TemporaryDirectory() as temp:
            socket_path = str(Path(temp) / "docker.sock")
            server = _UnixServer(socket_path, _InsightsHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                client = DockerEngineClient(socket_path, timeout=1.0, enabled=True)
                stats = client.container_stats(CONTAINER_ID)["stats"]
                logs = client.container_logs(CONTAINER_ID)
                self.assertEqual(stats["cpu"]["percent"], 80.0)
                self.assertEqual(stats["memory"]["working_set_bytes"], 200)
                self.assertEqual(logs["stdout"], ["real socket log"])
                self.assertEqual(logs["stderr"], ["stderr"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_real_transport_enforces_log_response_limit(self):
        with patch.object(self.client, "_request", side_effect=DockerEngineError("response_too_large", "Docker Engine response exceeded the safety limit")):
            with self.assertRaises(DockerEngineError) as caught:
                self.client.container_logs(CONTAINER_ID)
        self.assertEqual(caught.exception.code, "response_too_large")


class DockerInsightsApiContractTests(unittest.TestCase):
    def test_stats_is_authenticated_and_logs_are_operator_only(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / "app/api/docker.py").read_text(encoding="utf-8")
        self.assertIn('"/containers/{container_id}/stats"', source)
        self.assertIn('"/containers/{container_id}/logs"', source)
        stats_block = source.split('def get_engine_container_stats', 1)[1].split('@router.get', 1)[0]
        logs_block = source.split('def get_engine_container_logs', 1)[1].split('@router.', 1)[0]
        self.assertIn("Depends(current_user)", stats_block)
        self.assertIn('Depends(require_role("operator"))', logs_block)


if __name__ == "__main__":
    unittest.main()
