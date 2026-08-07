# QNAP Monitoring V9 Alpha.4 - SunPanel-style CPU + Physical Adapter Network

Target base branch: `v9-alpha3-realtime-refresh`
Target version: `9.0.0-alpha.4`

## Why Alpha.4

Alpha.3 fixed the frozen realtime exporter, but real NAS testing showed two accuracy problems:

1. CPU: the V9 custom 5-second `/proc/stat` delta did not track the QTS dashboard closely enough.
2. Network: the default route on QNAP can be `qvs0`, so using the default-route interface mixes QNAP Virtual Switch / Container Station traffic into the main network rate.

The user's TS-673A diagnostic showed:

- default route: `qvs0`
- physical `eth0` RX was close to the QTS displayed download rate
- `qvs0` included substantially different receive traffic
- `bond0` should be treated as an aggregate rather than as a physical Adapter

## CPU change

SunPanel's open-source implementation uses gopsutil `cpu.Percent(time.Second, false)`.
On Linux this means:

- read host `/proc/stat`
- wait one second
- read it again
- remove the duplicated guest/guest_nice contribution from total
- busy = total - idle - iowait

Alpha.4 reproduces those semantics without adding Go/gopsutil to the image. The existing Python realtime exporter reads the same host `/proc/stat` mount and uses a one-second sample window.

Main metric remains:

`qnap_host_cpu_usage_percent{cpu="total"}`

For diagnostics Alpha.4 also keeps:

`qnap_host_cpu_usage_including_iowait_percent`

## Network change

Alpha.4 stops using a QNAP Virtual Switch (`qvs*`) as the dashboard main network interface.

Main network selection:

1. If the default route is already a physical interface, use it.
2. Otherwise use the first active physical Adapter in natural interface order (`eth0`, `eth1`, ...).
3. If no physical interface is detectable, fall back to the previous available route interface behavior.

New current metrics are emitted per physical Adapter:

- `qnap_host_network_adapter_receive_bytes_per_second`
- `qnap_host_network_adapter_transmit_bytes_per_second`
- `qnap_host_network_adapter_speed_mbps`
- `qnap_host_network_adapter_info`

Bond/Trunk is emitted separately:

- `qnap_host_network_aggregate_receive_bytes_per_second`
- `qnap_host_network_aggregate_transmit_bytes_per_second`
- `qnap_host_network_aggregate_info`

`qvs*`, `docker*`, `veth*`, `lxcbr*` and `br-*` do not become physical Adapter rows.

The overview compatibility network metrics now point at the selected physical Adapter, so the existing chart/history API continues to work.

## Apply in Codespaces

```bash
git status --short
git switch v9-alpha3-realtime-refresh
git pull
git switch -c v9-alpha4-sunpanel-network
```

Upload the Alpha.4 overlay ZIP to the repository root, then:

```bash
unzip -o qnap-monitoring-v9-alpha4-sunpanel-network-overlay.zip -d .
python3 scripts/apply-alpha4-sunpanel-network-fix.py --check
```

Expected:

```text
State: ready
CPU: SunPanel/gopsutil-compatible 1-second host /proc/stat sampling
Network: physical Adapters first; Bond/Trunk separate; qvs/docker/veth excluded from main view
```

Apply:

```bash
python3 scripts/apply-alpha4-sunpanel-network-fix.py --apply
```

Validate:

```bash
python3 -m pip install --user PyYAML
python3 scripts/validate_project.py
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

Frontend build:

```bash
cd frontend
npm install
npm run build
cd ..
```

Review before commit:

```bash
git status --short
git diff --stat
git diff -- exporters/qnap-realtime-exporter/qnap-realtime-exporter.py
git diff -- app/collectors/manager.py
git diff -- frontend/src/App.vue
```

Commit/push only after review:

```bash
git add -A
git commit -m "Align realtime CPU with SunPanel and physical QNAP adapters"
git push -u origin v9-alpha4-sunpanel-network
```

GitHub Actions manual input:

- Branch: `v9-alpha4-sunpanel-network`
- version: `9.0.0-alpha.4`
- also_latest: `false`

## NAS validation

Deploy `milesxia/qnap-monitoring:9.0.0-alpha.4` while preserving `/share/Container/qnap-monitoring`.

Check these first:

1. Compare QTS CPU and Alpha.4 CPU for at least 30-60 seconds, not one isolated instant.
2. Confirm the overview network interface is `Adapter 1 · eth0` on the tested TS-673A rather than `qvs0`.
3. Compare Adapter 1 download/upload against the corresponding QTS Adapter values.
4. Confirm Adapter 2 is shown separately when active.
5. Confirm `bond0` is visible only in the Bond/Trunk detail section.
6. Confirm CPU/network still update automatically and the manual refresh button still works.

Do not promote to `latest` until NAS validation passes.
