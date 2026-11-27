# QNAP Monitoring V11 Remote Agent

The Agent is a small Python 3 process that initiates outbound HTTPS connections to the QNAP Monitoring panel. It does not expose a TCP listener and does not publish the Docker socket.

## Requirements

- Python 3.9 or later.
- Docker CLI and Docker Compose plugin on the remote host.
- A dedicated Linux service account with access to `/var/run/docker.sock`.
- Outbound HTTPS access to the panel.

**Security note:** membership in the `docker` group grants effective root-equivalent control over that host. Only deploy the Agent on machines you administer. Do not expose the Docker socket over TCP.

## Enroll

Copy `agent.py` to the remote host and run:

```bash
sudo install -d -o qnap-agent -g qnap-agent -m 0700 /etc/qnap-monitoring-agent
sudo -u qnap-agent python3 agent.py enroll \
  --panel-url https://monitor.example.com \
  --token ONE_TIME_ENROLLMENT_TOKEN \
  --config /etc/qnap-monitoring-agent/agent.json \
  --compose-roots /share/Container \
  --docker-binary docker
```

If the panel is reachable only over a private LAN and does not yet have TLS, an explicit opt-in is available:

```bash
sudo -u qnap-agent python3 agent.py enroll --panel-url http://192.168.1.20:8000 \
  --token ONE_TIME_ENROLLMENT_TOKEN --allow-http-private
```

Use HTTPS in production. HTTP enrollment is limited to a literal private IP address and should only be used on a trusted LAN.

The config is written with mode 0600 and contains the Agent shared secret. Run enrollment as the service account so it owns and can read the file; keep it private. `--docker-binary` accepts `docker` or an absolute path to the Docker CLI.

## Run manually

```bash
sudo python3 agent.py run --config /etc/qnap-monitoring-agent/agent.json
```

## systemd

Create a dedicated service user, add it to the Docker group, install `agent.py` under `/opt/qnap-monitoring-agent/`, copy `systemd/qnap-monitoring-agent.service` to `/etc/systemd/system/`, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now qnap-monitoring-agent
sudo systemctl status qnap-monitoring-agent
```

The unit assumes the account is named `qnap-agent`. Adjust `User=` and `Group=` to match the target host.

## Operations supported

- Docker info and container inventory.
- Container inspect and bounded logs.
- Start, stop, restart, pause and unpause.
- Compose project discovery.
- Compose `up -d`, `down`, `restart` and `pull` for files under configured roots.

No arbitrary shell execution is supported. The Agent checks the Compose path against configured roots and refuses symlinked paths. Jobs are signed, short-lived, capability-gated, and not queued while the node is offline.

## Secret rotation

The panel can issue a pending replacement secret. Update `agent_secret` in the local JSON config securely, preserve mode 0600, and restart the service. The server promotes the pending secret after the first valid signed request. Revoke the node in the panel to invalidate it immediately.

## Upgrade and rollback

Agent self-upgrade is not enabled in this release. Replace the script manually after reviewing the new package and retain the previous script for rollback.
