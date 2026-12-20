"""alpha.6: the image carries only the system tools something calls (EVALUATION.md S2).

The packages removed in alpha.6 (bash, curl, pciutils, procps, util-linux) and
pip were not used by any script or by the panel. This keeps it that way: a
script or a subprocess call that starts using one of their commands fails
here, before an image without the tool is built.
"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

KEPT_PACKAGES = {"coreutils", "findutils", "gawk", "grep", "net-snmp-tools", "sed", "tzdata"}
# Commands that only the removed packages (or pip) provided, or whose busybox
# fallback behaves differently enough that a script must not rely on it.
REMOVED_COMMANDS = {
    "bash", "curl", "pip", "pip3",
    "lspci", "setpci", "update-pciids",
    "ps", "top", "free", "pgrep", "pkill", "pmap", "pwdx", "slabtop", "sysctl", "tload", "uptime", "vmstat", "w", "watch",
    "lsblk", "findmnt", "blkid", "mountpoint", "losetup", "fdisk", "sfdisk", "cfdisk", "wipefs", "nsenter", "lscpu",
    "column", "hexdump", "uuidgen", "script", "flock", "setsid", "taskset", "ionice", "chrt", "logger", "lsns", "unshare",
}
# Everything copied into the image that runs commands.
SHELL_SCRIPTS = sorted([*ROOT.glob("exporters/qnap-host-exporter/*.sh"), ROOT / "exporters/qnap-pcie-exporter/qnap-pcie-collect.sh",
                        ROOT / "scripts/container-entrypoint.sh"])
PYTHON_SOURCES = sorted([*ROOT.glob("app/**/*.py"), *ROOT.glob("exporters/*/*.py"), ROOT / "exporters/qnap-python-exporters.py"])
COMMAND_POSITION = r"(?:^|[;&|`(!]|\$\(|\b(?:if|while|until|then|do|else|exec|nohup)\b|\btimeout\s+\d+)\s*({})\b(?![.=/-])"


def apk_packages() -> set[str]:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    block = re.search(r"RUN apk add --no-cache \\\n((?:\s+[\w.-]+(?: \\)?\n)+)", dockerfile)
    assert block, "apk add block not found"
    return set(re.findall(r"[\w.-]+", block.group(1)))


def strip_shell_comments(text: str) -> str:
    # Comments go, and so do single-quoted strings: awk and sed programs live there.
    text = "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in text.splitlines())
    return re.sub(r"'[^']*'", "''", text)


class ImageToolTests(unittest.TestCase):
    def test_only_the_needed_packages_are_installed(self):
        self.assertEqual(apk_packages(), KEPT_PACKAGES)
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("pip uninstall -y pip", dockerfile)
        # alpha.7 (EVALUATION.md R4): unused parts of Python go too, and nothing imports them.
        self.assertIn("/usr/local/lib/python3.*/ensurepip /usr/local/lib/python3.*/pydoc_data", dockerfile)
        for path in PYTHON_SOURCES:
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\b(import|from) (ensurepip|pydoc_data|pydoc)\b", str(path))
        self.assertNotIn("curl", re.search(r"HEALTHCHECK[^\n]*\n[^\n]*", dockerfile).group(0))

    def test_scripts_do_not_call_removed_commands(self):
        pattern = re.compile(COMMAND_POSITION.format("|".join(sorted(map(re.escape, REMOVED_COMMANDS), key=len, reverse=True))), re.M)
        found = []
        for path in SHELL_SCRIPTS:
            text = strip_shell_comments(path.read_text(encoding="utf-8"))
            first = text.splitlines()[0] if text else ""
            if "bash" in first:
                found.append(f"{path.name}: bash shebang")
            for match in pattern.finditer(text):
                found.append(f"{path.name}: {match.group(1)}")
        self.assertEqual(found, [])

    def test_python_does_not_run_removed_commands(self):
        literal = re.compile(r"""["'](?:/usr/bin/|/bin/|/usr/sbin/|/sbin/)?({})["']""".format("|".join(map(re.escape, REMOVED_COMMANDS))))
        found = []
        for path in PYTHON_SOURCES:
            text = path.read_text(encoding="utf-8")
            for line in text.splitlines():
                if re.search(r"subprocess|Popen|create_subprocess|\bargv\b|command\s*=|commands\s*=", line):
                    for match in literal.finditer(line):
                        found.append(f"{path.relative_to(ROOT)}: {match.group(1)}")
        # "ps" is a docker / docker compose sub-command, run by those tools, not a host binary.
        found = [item for item in found if not item.endswith(": ps")]
        self.assertEqual(found, [])

    def test_local_subprocess_calls_use_available_commands(self):
        calls = {"run", "Popen", "check_output", "check_call", "call", "create_subprocess_exec"}
        used = {}
        for path in PYTHON_SOURCES:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and node.args):
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if name not in calls:
                    continue
                first = node.args[0]
                if isinstance(first, (ast.List, ast.Tuple)) and first.elts and isinstance(first.elts[0], ast.Constant) \
                        and isinstance(first.elts[0].value, str):
                    used.setdefault(first.elts[0].value.rsplit("/", 1)[-1], set()).add(path.name)
        self.assertTrue(used, "the scan found no subprocess calls at all")
        self.assertEqual({command: files for command, files in used.items() if command in REMOVED_COMMANDS}, {})
        self.assertLessEqual(set(used), {"sh", "docker-compose", "snmpget", "snmpwalk", "chroot", "python3", "docker"} | {""}, used)

    def test_the_scan_would_notice_a_new_use(self):
        pattern = re.compile(COMMAND_POSITION.format("lsblk|curl|ps"), re.M)
        self.assertTrue(pattern.search('SIZE="$(lsblk -b /dev/sda)"'))
        self.assertTrue(pattern.search("if curl -fsS http://x; then"))
        self.assertTrue(pattern.search("  ps -o pid"))
        self.assertFalse(pattern.search('printf "ps=%s" "$x"'))
        self.assertFalse(pattern.search("cat /proc/x | awk '{ free=$2 }'".replace("free", "ps_free")))


if __name__ == "__main__":
    unittest.main()


class StaticCheckTests(unittest.TestCase):
    """EVALUATION.md B6: the code that ships stays free of unused imports and variables."""

    def test_pyflakes_is_clean_for_shipped_code(self):
        try:
            from pyflakes import api, reporter
        except ImportError:
            self.skipTest("pyflakes is not installed")
        import io
        out, err = io.StringIO(), io.StringIO()
        paths = [str(ROOT / name) for name in ("app", "exporters", "remote-agent", "scripts/package")]
        count = api.checkRecursive(paths, reporter.Reporter(out, err))
        self.assertEqual(count, 0, out.getvalue() + err.getvalue())
