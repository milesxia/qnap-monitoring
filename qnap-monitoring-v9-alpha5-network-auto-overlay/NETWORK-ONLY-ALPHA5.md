# QNAP Monitoring V9 Alpha.5 - Network-only fix

Baseline: v9-alpha4-sunpanel-network
Target version: 9.0.0-alpha.5
Scope: network path selection and network UI only. CPU acquisition is intentionally unchanged.

Behavior:
- Follow the host default route through QNAP virtual switch / Linux bridge topology.
- Prefer an active Bond/Trunk backing the routed path.
- If route topology cannot be resolved but an active Bond exists, choose the active Bond with the highest sampled traffic.
- If there is no active Bond, choose the connected physical adapter backing the route; otherwise use the active physical adapter with the highest sampled traffic.
- Keep qvs/docker/veth style interfaces out of the main display unless no real backing path can be resolved.
- Show Bond members, active members, bond mode, and aggregate RX/TX in the dashboard.
- Remove stale primary-network metric label sets when the selected path changes.

Apply from repository root:

    python3 scripts/apply-alpha5-network-path-fix.py --check
    python3 scripts/apply-alpha5-network-path-fix.py --apply

Validate:

    python3 scripts/validate_project.py
    PYTHONPATH=. python3 -m unittest discover -s tests -v
    cd frontend
    npm install
    npm run build

The patch script includes a safety assertion that the realtime exporter's CPU section before the network block remains byte-for-byte unchanged.
