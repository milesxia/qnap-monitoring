# T07 Repair Installation

## Preconditions

- Branch: `v11-alpha1-integration`.
- T07.1 and T07.2 are already installed.
- Existing working-tree changes are preserved; do not run `git clean`, `git reset --hard`, or delete prior backup folders.

## Install command

```bash
python install_t07_repair.py --repo /workspaces/qnap-monitoring
```

The installer verifies the package SHA256 manifest, T07.1/T07.2 main.py markers, the T07.2 integration snapshot serializer, the exact T07.2 SecurityStore source hash, and the DockerTaskManager source anchor. It then creates a file-level backup under:

```text
.qnap-monitoring-backups/T07-REPAIR/<installation-id>/
```

The installer uses atomic writes and writes an installation journal. On an unexpected failure it restores only files changed by this installation. It never resets the Git worktree.

## Codespaces execution

After installation:

```bash
bash scripts/run_t07_repair.sh
```

The script runs in a child shell, stores logs under `.qnap-monitoring-logs/T07-repair/`, and records each stage independently. It does not invoke `exit` in the interactive shell that launched it.

## Rollback

Use the exact installation ID printed by the installer:

```bash
python install_t07_repair.py --repo /workspaces/qnap-monitoring --rollback <installation-id>
```

Rollback refuses to overwrite a file that has changed since installation. Review and reconcile such files manually rather than forcing rollback.
