# T07 Consolidated Repair Status

| Item | Package status |
|---|---|
| T07.1 integration snapshot safe JSON and size rejection | Already present in installed T07.2 baseline; preflight checks it |
| SSH node configuration and host-key pinning | Added in this repair package |
| Remote Docker over SSH | Added in this repair package |
| Remote Compose over SSH | Added in this repair package |
| SSH terminal and restricted SFTP | Added in this repair package |
| Outbound Remote Agent | Added in this repair package |
| Agent HMAC, replay protection, short-lived jobs | Added in this repair package |
| Agent secret rotation and revocation | Added in this repair package |
| DockerTaskManager handler terminal-state audit | Added in this repair package |
| Audit chain integrity verification and export | Added in this repair package |
| Integration/notification missing-key fail-closed behavior | Added as runtime hooks |
| Codespaces child-process runner with persistent logs | Added in this repair package |
| Docker-Panel v2.3.1/v2.3.0 import and provider | Not included; explicitly next task after T07 repair |
| Master encryption-key rekeying | Not automated in this release; preserve existing key files |
| Agent signed self-upgrade/rollback | Not included; Agent updates are manual |
| Frontend SSH/Remote Node management page | T08.1; this package is backend-only |

**No tests have been run by the package authoring environment.** Codespaces is responsible for execution, test, regression and build results. Do not mark T07 PASS until the Codespaces runner completes and the actual logs have been reviewed.
