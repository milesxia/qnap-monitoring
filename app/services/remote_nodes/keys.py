"""Panel-managed SSH key pairs.

The panel generates Ed25519 key pairs and keeps the private half encrypted
with the node store's SecretBox. Only the public key, its fingerprint and an
install command ever leave the server. A node that uses a managed key gets a
copy of the private key in its own encrypted credentials, so deleting a key
from the vault never breaks a node that already uses it.
"""
from __future__ import annotations

import base64
import hashlib
import re
import time
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .store import RemoteNodeError

# Applied to the authorized_keys entry so a leaked key cannot be used for
# tunnelling. Exec, SFTP and the terminal (PTY) keep working.
AUTHORIZED_KEY_OPTIONS = "no-agent-forwarding,no-port-forwarding,no-X11-forwarding"
MAX_KEYS = 50
_KEY_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS remote_ssh_keys (
    key_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    public_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    private_key_encrypted TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
)
"""


def fingerprint_of(public_line: str) -> str:
    blob = base64.b64decode(public_line.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")


def install_command(public_line: str) -> str:
    entry = f"{AUTHORIZED_KEY_OPTIONS} {public_line}"
    return ("mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
            f"printf '%s\\n' '{entry}' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys")


def _public(row) -> dict:
    return {
        "key_id": row["key_id"],
        "name": row["name"],
        "public_key": row["public_key"],
        "fingerprint": row["fingerprint"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "install_command": install_command(row["public_key"]),
    }


class SSHKeyVault:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute(SCHEMA)

    @staticmethod
    def _check_id(key_id: str) -> str:
        key_id = str(key_id or "").strip().lower()
        if not _KEY_ID.fullmatch(key_id):
            raise RemoteNodeError("ssh_key_not_found", "The SSH key was not found", 404)
        return key_id

    def generate(self, name: str, actor: str) -> dict:
        name = str(name or "").strip()
        if not name or len(name) > 100:
            raise RemoteNodeError("invalid_ssh_key_name", "A key name of 1 to 100 characters is required", 422)
        with self.store.connect() as db:
            if db.execute("SELECT COUNT(*) FROM remote_ssh_keys").fetchone()[0] >= MAX_KEYS:
                raise RemoteNodeError("ssh_key_limit", "Delete an unused key before creating another", 409)
        key_id = str(uuid.uuid4())
        private = Ed25519PrivateKey.generate()
        private_text = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                             serialization.NoEncryption()).decode("ascii")
        public_line = private.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                        serialization.PublicFormat.OpenSSH).decode("ascii")
        public_line += " qnap-monitoring-" + key_id[:8]
        row = {"key_id": key_id, "name": name, "public_key": public_line, "fingerprint": fingerprint_of(public_line),
               "created_by": str(actor or "")[:120], "created_at": int(time.time())}
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO remote_ssh_keys(key_id,name,public_key,fingerprint,private_key_encrypted,created_by,created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (key_id, name, public_line, row["fingerprint"], self.store.secrets.encrypt({"private_key": private_text}),
                 row["created_by"], row["created_at"]))
        return _public(row)

    def list(self) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("SELECT key_id,name,public_key,fingerprint,created_by,created_at FROM remote_ssh_keys"
                              " ORDER BY created_at DESC, name").fetchall()
        return [_public(row) for row in rows]

    def private_key(self, key_id: str) -> str:
        key_id = self._check_id(key_id)
        with self.store.connect() as db:
            row = db.execute("SELECT private_key_encrypted FROM remote_ssh_keys WHERE key_id=?", (key_id,)).fetchone()
        if row is None:
            raise RemoteNodeError("ssh_key_not_found", "The SSH key was not found", 404)
        return str(self.store.secrets.decrypt(row["private_key_encrypted"]).get("private_key") or "")

    def delete(self, key_id: str) -> None:
        key_id = self._check_id(key_id)
        with self.store.connect() as db:
            if db.execute("DELETE FROM remote_ssh_keys WHERE key_id=?", (key_id,)).rowcount == 0:
                raise RemoteNodeError("ssh_key_not_found", "The SSH key was not found", 404)
