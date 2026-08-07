# QNAP Monitoring V9 Alpha.3 - Codespaces

本版本修复 Alpha.2 实机测试发现的 CPU / 主网络数值冻结，并增加 CPU、内存、网络联动手动刷新。

## 原因

V8.17 的 realtime exporter 只在 User-Agent 为 Prometheus 时重新读取 /proc。V9 已移除 Prometheus，Collector Manager 使用 qnap-monitoring-v9 User-Agent，因此后续请求一直取得 cached_payload。

## 使用

```bash
git switch v9-alpha2-817-parity
git pull
git switch -c v9-alpha3-realtime-refresh
unzip -o qnap-monitoring-v9-alpha3-realtime-refresh-overlay.zip -d .
python3 scripts/apply-alpha3-realtime-fix.py --check
python3 scripts/apply-alpha3-realtime-fix.py --apply
python3 scripts/validate_project.py
PYTHONPATH=. python3 -m unittest discover -s tests -v
cd frontend && npm install && npm run build && cd ..
```

Workflow: version `9.0.0-alpha.3`, `also_latest=false`.
