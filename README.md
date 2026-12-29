# QNAP Monitoring

A self-hosted dashboard for QNAP NAS in one container: live hardware monitoring, a home page for your websites and containers, and Docker management.

**[中文说明 →](README.zh-CN.md)**

> This is a community project and is not affiliated with or endorsed by QNAP Systems, Inc. QNAP, QTS and QuTS hero are trademarks of QNAP Systems, Inc.

Current version: **11.0.0-alpha.11** (pre-release). Image: `milesxia/qnap-monitoring:11.0.0-alpha.11` (also `latest`), for linux/amd64 and linux/arm64.

## What it does

- **Home page in two parts.** System data on one side, your websites and Docker projects on the other, each scrolling on its own on computers and phones. Drag the divider to resize them; put the system data left, right, on top or at the bottom, phones separately. Phones show both parts at once or one at a time. Drag, resize and hide the system windows and the tiles in one edit mode.
- **One tile per container, sorted by itself.** Containers with a web port get a tile with their name, icon and internal address, in groups by purpose (media, downloads, network, smart home and so on); apps the panel does not know go to a group named after their Compose project. Works for this NAS and for SSH and Agent nodes. Move, resize or hide tiles; what you change is not touched again. Tiles show state, CPU and memory; right-click (long-press) one to start, stop or restart it or read its logs. Stopped containers stay visible.
- **Panels for 45 services**, one switch each: who is watching what, new posters, download progress, subscriptions, photos, smart home, ad blocking, reverse proxies, AI and more (Emby, Jellyfin, Plex, MoviePilot, *arr apps, Navidrome, qBittorrent, Transmission, Immich, Home Assistant and others).
- **Six design languages**, each in light and dark and drawn for phones too: Clear glass (moving landscapes or your own wallpaper), Blocks, Big type, Dot matrix, Grid and Keys. Frames, curves and backgrounds move; only services that are at work do. Motion can be soft or off, follows the system's reduced-motion setting and stops in background tabs.
- **Monitor.** CPU, memory, temperatures, fans, disks, volumes and shared folders, network (including link aggregation), graphics cards and other PCIe devices and the busiest processes: live, or the last hour up to 30 days, with CSV export. Saving history is a switch.
- **Containers.** Containers, images, networks and volumes (start, stop, restart, update, edit, delete; non-Compose containers can be taken over with a generated Compose file); Compose projects (edit YAML and `.env`, save and rebuild, pull and update, new projects); scheduled restarts.
- **Nodes.** Remote hosts over SSH or a small agent, with a web terminal, file browser and charts.
- **Settings**, all in one place: appearance, home page, history, image updates, proxy and mirrors, mount check, integrations, connection tests with error codes, a self-check with a report to copy, notifications (Telegram with buttons and commands, WeCom, DingTalk, Feishu, email), users and roles, tamper-evident audit log, encrypted backups, run log.
- **Wall display.** Full screen, keeps the screen on, rotates through the groups; display links for tablets and TVs.
- **Imports** from Sun-Panel, Docker-Panel, Homepage, Dashy, Homarr (legacy JSON), Heimdall and Flame. By default only names, addresses, descriptions and icons are imported. A Docker-Panel backup's integration accounts and keys are imported only when you tick the box, and are stored encrypted.
- **Chinese and English interface**, installable as an app (PWA) when opened over HTTPS.

## Install on a QNAP NAS

1. **Turn on SNMP in QTS.** Control Panel → Network & File Services → SNMP: enable the SNMP service, choose SNMP V1/V2 and set a community name.
2. **Create the application.** In Container Station choose Create → Create Application, name it `qnap-monitoring`, and paste [`docker-compose.yml`](docker-compose.yml). Change two values: `NAS_IP` (this NAS's LAN address) and `SNMP_COMMUNITY` (the community from step 1).
3. **Sign in.** Open `http://<NAS IP>:3300`. The user name is `qnap`. The first start generates a random password: find it in the container's log in Container Station, or in `initial-admin-password.txt` in `/share/Container/qnap-monitoring`. You must change it at first sign-in; the file is then deleted.

The data folder `/share/Container/qnap-monitoring` holds everything the panel stores. Download an encrypted backup from Settings → Users & security → Audit & backup from time to time.

## Using it from outside your home

Publish the panel through QNAP's own reverse proxy with HTTPS (QTS Control Panel → Network Access → Reverse Proxy, with a myQNAPcloud or your own certificate) rather than forwarding port 3300. Over HTTPS the panel can be installed as an app, wall screens can keep the screen on, and sign-in cookies are marked secure automatically. The panel trusts the forwarding headers of the proxy on the container's own gateway; set `QNAP_TRUSTED_PROXIES` if your proxy runs elsewhere.

Sign-in failures are throttled and every account must replace its initial password. Display links for wall screens only work from the local network.

## Roles

| Role | Can |
|---|---|
| Viewer | Use the home page and the monitor |
| Operator | Also start, stop, restart and update containers, manage Compose projects and remote hosts |
| Administrator | Everything, including users, settings, the web terminal, backups and imports |

Tiles can be limited to certain people, for example so children only see media services.

## Security notes

- **`privileged: true` and the Docker socket are equivalent to root on the NAS.** Anyone who controls the panel as an operator or administrator can control every container. Give those roles only to people you trust. To run without container management, remove the `docker.sock` line and set `QNAP_DOCKER_ENABLED` to `"false"`.
- The web terminal is for administrators only and asks for the password again before it opens; it closes after 15 minutes idle.
- Passwords, keys and tokens for integrations, notification channels and remote hosts are stored encrypted, with the keys in the data folder. Keep the data folder and its backups private.
- The panel never changes QTS settings. SSH and SNMP checks only read.
- Connections to private addresses that an administrator enters (integrations, notifications, the outbound proxy) leave from the NAS's own network, because QTS keeps Docker networks apart. Services that listen only on the NAS's loopback stay closed to the panel. Set `QNAP_HOST_NETWORK` to `"false"` to connect only from the panel's own Docker network.
- The new-version notice reads the public tag list of the image on Docker Hub and sends nothing about your installation. Set `QNAP_UPDATE_CHECK` to `"false"` to turn it off.

## Settings

The ones you are most likely to change (all in `docker-compose.yml`):

| Variable | Default | Meaning |
|---|---|---|
| `NAS_IP` | — | This NAS's LAN IP address |
| `SNMP_COMMUNITY` | `public` | SNMP V1/V2 community set in QTS |
| `QNAP_ADMIN_USER` / `QNAP_ADMIN_PASSWORD` | `qnap` / random | First administrator; only used when the database is first created |
| `QNAP_HISTORY_RETENTION_DAYS` / `QNAP_RAW_RETENTION_HOURS` | `30` / `24` | How long history is kept (minute averages in days, full detail in hours) |
| `QNAP_DOCKER_ENABLED` / `QNAP_DOCKER_MUTATIONS_ENABLED` | `true` / `true` | Container management and container actions |
| `QNAP_REMOTE_MUTATIONS_ENABLED` | `true` | Container actions on remote hosts (each host must also allow it) |
| `QNAP_COMPOSE_ROOTS` / `QNAP_COMPOSE_WRITABLE_ROOTS` | `/share/Container` and Container Station's application folder / same as the first | Where Compose projects are found / may be saved (the folder must also be mounted writable at the same path) |
| `QNAP_TRUSTED_PROXIES` | automatic | Reverse proxies whose forwarding headers are trusted; `none` trusts none |
| `QNAP_ALLOWED_ORIGINS` | empty | Extra addresses the panel is opened from, e.g. `https://nas.example.com`; usually not needed, set it only if actions report that the origin is not allowed |
| `QNAP_UPDATE_CHECK` | `true` | New-version notice in the admin area |
| `QNAP_HOST_NETWORK` | `true` | Connect to services from the NAS's own network, so that containers in other Docker networks can be reached |

More in [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md).

## Upgrading

Change the image version in Container Station and recreate the container; the data folder is kept and migrated automatically. Download an encrypted backup first. Coming from V10, add the Docker socket mount and the new settings from [`docker-compose.yml`](docker-compose.yml) to your application. Coming from 11.0.0-alpha.3 to alpha.6, only the image version changes; update remote Agents to 1.1.0 for CPU usage and container CPU/memory. Since alpha.6 the exporter ports 9273–9278 listen inside the container only; set `QNAP_EXPORTER_BIND=0.0.0.0` if you read them from outside with host networking. If a reverse proxy forbids framing, the admin Home settings page says so and opens the same settings on the home page. Coming from 11.0.0-alpha.1 or alpha.2, add the two Compose folder mounts from `docker-compose.yml` (same path inside and outside) and update `QNAP_COMPOSE_ROOTS` to edit Compose projects in the panel. See [CHANGELOG.md](CHANGELOG.md).

## Development

```sh
python3 -m pip install -r requirements.txt pytest httpx
python3 -m pytest -q                                   # backend
cd frontend && npm ci && npm test && npm run build     # frontend
```

The interface is written in Chinese; the English interface comes from a catalogue. After changing text, run `python3 scripts/i18n_extract.py`, list untranslated strings with `--list --missing`, and add English with `scripts/i18n_add.py`. A test fails while any string is untranslated.

## License

[MIT](LICENSE)
