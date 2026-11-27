"""Offline maintenance entry point; passwords are never CLI arguments."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
from pathlib import Path

from .backup import (
    ASSET_ROOTS,
    BackupError,
    backup_native,
    inspect_native,
    inventory_native,
    recover_local,
    recover_native,
    restore_native,
    restore_prechange,
)


def _password(args: argparse.Namespace, *, repeat: bool = False) -> str:
    if args.password_env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", args.password_env):
            raise BackupError("password_env_invalid", "The password environment variable name is invalid.")
        value = os.environ.get(args.password_env)
        if value is None:
            raise BackupError("password_env_missing", "The selected password environment variable is not set.")
        return value
    if not sys.stdin.isatty():
        raise BackupError("password_input_required", "Use an interactive terminal or explicitly select a preconfigured password environment variable.")
    value = getpass.getpass("Archive password: ")
    if repeat and value != getpass.getpass("Repeat archive password: "):
        raise BackupError("password_mismatch", "The archive passwords do not match.")
    return value


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="QNAP Monitoring encrypted native backup and offline restore"
    )
    result.add_argument("--data-dir", type=Path, default=Path(os.environ.get("QNAP_DATA_DIR", "/data")))
    commands = result.add_subparsers(dest="command", required=True)
    commands.add_parser("inventory", help="List supported file metadata and pending restore state")

    create = commands.add_parser("create", help="Create a password-encrypted offline native archive")
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("--include-metrics", action="store_true")
    create.add_argument("--asset-root", action="append", default=[], choices=ASSET_ROOTS)
    create.add_argument("--compose-file", action="append", default=[], type=Path)
    create.add_argument("--env-file", action="append", default=[], type=Path)
    create.add_argument("--password-env", help="Name of an already configured password environment variable")

    inspect = commands.add_parser("inspect", help="Read archive identity, file scope and the SHA256 confirmation value")
    inspect.add_argument("archive", type=Path)
    inspect.add_argument("--password-env")

    restore = commands.add_parser("restore", help="Restore selected native application files while the application is stopped")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--confirm-sha256", required=True)
    restore.add_argument("--confirm-offline-restore", required=True, action="store_true")
    restore.add_argument("--password-env")

    recover = commands.add_parser("recover", help="Rollback a journaled interrupted restore")
    recover.add_argument("--transaction", required=True)
    recover.add_argument("--password-env")

    prechange = commands.add_parser("restore-prechange", help="Restore a local import snapshot using the existing security center key")
    prechange.add_argument("--backup-id", required=True)
    prechange.add_argument("--confirm-sha256", required=True)
    prechange.add_argument("--confirm-offline", required=True, action="store_true")

    local_recover = commands.add_parser("recover-local", help="Rollback an interrupted local pre-change restore using the existing local key")
    local_recover.add_argument("--transaction", required=True)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "inventory":
            result = inventory_native(args.data_dir)
        elif args.command == "create":
            result = backup_native(args.data_dir, _password(args, repeat=True), args.output,
                include_metrics=args.include_metrics, asset_roots=args.asset_root,
                compose_files=args.compose_file, env_files=args.env_file)
        elif args.command == "inspect":
            result = inspect_native(args.archive, _password(args))
        elif args.command == "restore":
            result = restore_native(args.data_dir, args.archive, _password(args), args.confirm_sha256,
                confirm_restore=args.confirm_offline_restore)
        elif args.command == "restore-prechange":
            result = restore_prechange(args.data_dir, args.backup_id, args.confirm_sha256,
                confirm_offline=args.confirm_offline)
        elif args.command == "recover-local":
            result = recover_local(args.data_dir, args.transaction)
        else:
            result = recover_native(args.data_dir, _password(args), args.transaction)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except BackupError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "message": exc.message}, ensure_ascii=False), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "code": "maintenance_interrupted", "message": "Maintenance was interrupted; inspect the journal before restarting the application."}), file=sys.stderr)
        return 130
    except Exception:
        # No raw path, SQL, archive contents, secret values or traceback reach the terminal.
        print(json.dumps({"ok": False, "code": "maintenance_io_error", "message": "Maintenance could not complete because a local file or runtime dependency was unavailable. Inspect the pending restore state before startup."}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
