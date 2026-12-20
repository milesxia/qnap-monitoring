# QNAP Monitoring

A self-hosted dashboard for QNAP NAS in one container: live hardware monitoring, a personal service desktop for your home-lab apps, and Docker management.

**[中文说明 →](README.zh-CN.md)**

> This is a community project and is not affiliated with or endorsed by QNAP Systems, Inc. QNAP, QTS and QuTS hero are trademarks of QNAP Systems, Inc.

Current version: **11.0.0-alpha.6** (pre-release). Image: `milesxia/qnap-monitoring:11.0.0-alpha.6` (also `latest`), for linux/amd64 and linux/arm64.

## What it does

- **One-screen home page.** Live monitoring and service tiles side by side or one above the other, each scrolling on its own; ratio 4:6, 5:5 or 6:4, sides can be swapped; phones and portrait tablets stack them. The gear opens Home settings as a drawer over the live page; the admin area has the same panel.
- **Automatic container cards.** Containers with a web port get a card with their internal address, on this NAS and on SSH or Agent nodes. Deleted cards stay deleted; cards of removed containers are marked. Cards show the container's state, CPU and memory; right-click a card to open or copy its addresses.
- **Clock, search and group bar** above and below the cards; text icons, card corners, icon shapes, phone wallpapers, a light/dark switch, and a choice of how cards open (new tab, this page, small window or built-in viewer).
- **System dashboard.** CPU, memory, temperatures, fans, disks, volumes and shared folders, network (including link aggregation), PCIe devices and NVIDIA GPUs. *Lite* mode shows live data only; *Full* mode also keeps history for the History page. Twelve visual styles and ten layout templates.
- **Service desktop.** Tiles for your services, arranged per person and per device (computer and phone separately), with live data from more than 65 integrations (including CloudDrive2, OpenList, Nezha and Synology DSM) (download clients, media servers, *arr apps, Home Assistant and more). Ten layouts. A display mode for wall tablets and TVs: full screen, keeps the screen on, rotates through groups.
- **Admin area.** Docker containers, images, networks and volumes (start, stop, restart, update, edit, delete; non-Compose containers can be taken over with a generated Compose file); Compose projects (edit YAML and `.env`, save and rebuild, pull and update, new projects, a mount check); a proxy and registry mirror modes; protected containers only administrators see; a run log; remote hosts over SSH or a small agent (with a web terminal, file browser, CPU, memory, disk and network charts, and node cards for the home page); scheduled restarts and image updates; notifications through Telegram (with buttons and commands), WeCom (group robot, or an app with commands), DingTalk, Feishu and email; users and roles; a security centre with a tamper-evident audit log and encrypted backups.
- **Imports** from Sun-Panel, Docker-Panel, Homepage, Dashy, Homarr (legacy JSON), Heimdall and Flame. By default only names, addresses, descriptions and icons are imported. A Docker-Panel backup's integration accounts and keys are imported only when you tick the box, and are stored encrypted.
- **Themes and animated wallpapers**, Chinese and English interface, and installable as an app (PWA) when opened over HTTPS.

## Install on a QNAP NAS

1. **Turn on SNMP in QTS.** Control Panel → Network & File Services → SNMP: enable the SNMP service, choose SNMP V1/V2 and set a community name.
2. **Create the application.** In Container Station choose Create → Create Application, name it `qnap-monitoring`, and paste [`docker-compose.yml`](docker-compose.yml). Change two values: `NAS_IP` (this NAS's LAN address) and `SNMP_COMMUNITY` (the community from step 1).
3. **Sign in.** Open `http://<NAS IP>:3300`. The user name is `qnap`. The first start generates a random password: find it in the container's log in Container Station, or in `initial-admin-password.txt` in `/share/Container/qnap-monitoring`. You must change it at first sign-in; the file is then deleted.

The data folder `/share/Container/qnap-monitoring` holds everything the panel stores. Download an encrypted backup from Admin → Security centre from time to time.

## Using it from outside your home

Publish the panel through QNAP's own reverse proxy with HTTPS (QTS Control Panel → Network Access → Reverse Proxy, with a myQNAPcloud or your own certificate) rather than forwarding port 3300. Over HTTPS the panel can be installed as an app, wall screens can keep the screen on, and sign-in cookies are marked secure automatically. The panel trusts the forwarding headers of the proxy on the container's own gateway; set `QNAP_TRUSTED_PROXIES` if your proxy runs elsewhere.

Sign-in failures are throttled and every account must replace its initial password. Display links for wall screens only work from the local network.

## Roles

| Role | Can |
|---|---|
| Viewer | Use the dashboard and the service desktop |
| Operator | Also start, stop, restart and update containers, manage Compose projects and remote hosts |
| Administrator | Everything, including users, settings, the web terminal, backups and imports |

Cards on the service desktop can be limited to certain people, for example so children only see media services.

## Security notes

- **`privileged: true` and the Docker socket are equivalent to root on the NAS.** Anyone who controls the panel as an operator or administrator can control every container. Give those roles only to people you trust. To run without container management, remove the `docker.sock` line and set `QNAP_DOCKER_ENABLED` to `"false"`.
- The web terminal is for administrators only and asks for the password again before it opens; it closes after 15 minutes idle.
- Passwords, keys and tokens for integrations, notification channels and remote hosts are stored encrypted, with the keys in the data folder. Keep the data folder and its backups private.
- The panel never changes QTS settings. SSH and SNMP checks only read.
- The new-version notice reads the public tag list of the image on Docker Hub and sends nothing about your installation. Set `QNAP_UPDATE_CHECK` to `"false"` to turn it off.

## Settings

The ones you are most likely to change (all in `docker-compose.yml`):

| Variable | Default | Meaning |
|---|---|---|
| `NAS_IP` | — | This NAS's LAN IP address |
| `SNMP_COMMUNITY` | `public` | SNMP V1/V2 community set in QTS |
| `QNAP_ADMIN_USER` / `QNAP_ADMIN_PASSWORD` | `qnap` / random | First administrator; only used when the database is first created |
| `QNAP_DEFAULT_MODE` | `lite` | `lite` (live only) or `full` (also history) |
| `QNAP_HISTORY_RETENTION_DAYS` / `QNAP_RAW_RETENTION_HOURS` | `30` / `24` | How long history is kept |
| `QNAP_DOCKER_ENABLED` / `QNAP_DOCKER_MUTATIONS_ENABLED` | `true` / `true` | Container management and container actions |
| `QNAP_REMOTE_MUTATIONS_ENABLED` | `true` | Container actions on remote hosts (each host must also allow it) |
| `QNAP_COMPOSE_ROOTS` / `QNAP_COMPOSE_WRITABLE_ROOTS` | `/share/Container` and Container Station's application folder / same as the first | Where Compose projects are found / may be saved (the folder must also be mounted writable at the same path) |
| `QNAP_TRUSTED_PROXIES` | automatic | Reverse proxies whose forwarding headers are trusted; `none` trusts none |
| `QNAP_ALLOWED_ORIGINS` | empty | Extra addresses the panel is opened from, e.g. `https://nas.example.com`; usually not needed, set it only if actions report that the origin is not allowed |
| `QNAP_UPDATE_CHECK` | `true` | New-version notice in the admin area |

More in [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md).

## Upgrading

Change the image version in Container Station and recreate the container; the data folder is kept and migrated automatically. Download an encrypted backup first. Coming from V10, add the Docker socket mount and the new settings from [`docker-compose.yml`](docker-compose.yml) to your application. Coming from 11.0.0-alpha.3, alpha.4 or alpha.5, only the image version changes; update remote Agents to 1.1.0 for CPU usage and container CPU/memory. Since alpha.6 the exporter ports 9273–9278 listen inside the container only; set `QNAP_EXPORTER_BIND=0.0.0.0` if you read them from outside with host networking. If a reverse proxy forbids framing, the admin Home settings page says so and opens the same settings on the home page. Coming from 11.0.0-alpha.1 or alpha.2, add the two Compose folder mounts from `docker-compose.yml` (same path inside and outside) and update `QNAP_COMPOSE_ROOTS` to edit Compose projects in the panel. See [CHANGELOG.md](CHANGELOG.md).

## Development

```sh
python3 -m pip install -r requirements.txt pytest httpx
python3 -m pytest -q                                   # backend
cd frontend && npm ci && npm test && npm run build     # frontend
```

The interface is written in Chinese; the English interface comes from a catalogue. After changing text, run `python3 scripts/i18n_extract.py`, list untranslated strings with `--list --missing`, and add English with `scripts/i18n_add.py`. A test fails while any string is untranslated.

## License

[MIT](LICENSE)
