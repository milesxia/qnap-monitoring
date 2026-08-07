# Codespaces：V9 Alpha.2 / V8.17 监控能力回归

此覆盖包用于已经完成 `9.0.0-alpha.1` 的 V9 仓库，不重新引入 Grafana / Prometheus Server。

## 应用

在仓库根目录：

```bash
git switch v9-unified-dashboard
git pull
git switch -c v9-alpha2-817-parity

unzip -o qnap-monitoring-v9-alpha2-817-parity-overlay.zip -d .
chmod +x scripts/validate_project.py
chmod +x exporters/qnap-host-exporter/qnap-host-disk.sh
```

验证：

```bash
python3 -m pip install --user PyYAML
python3 scripts/validate_project.py
PYTHONPATH=. python3 -m unittest discover -s tests -v

cd frontend
npm install
npm run build
cd ..
```

查看修改：

```bash
git status --short
git diff --stat
git diff -- Dockerfile exporters/qnap-host-exporter/qnap-host-disk.sh
```

提交：

```bash
git add -A
git commit -m "Restore V8.17 monitoring parity in V9"
git push -u origin v9-alpha2-817-parity
```

在 GitHub 合并/确认分支后手动运行 Workflow：

```text
version = 9.0.0-alpha.2
also_latest = false
```

## NAS 验证重点

首次测试建议先看容器日志确认 Host Exporter 已启动，再观察页面。共享文件夹/数据卷第一次扫描可能比 CPU/内存慢，这是原 V8.17 深度扫描逻辑的正常特性。

主要应恢复：内存总量/可用/使用率、数据卷总量/已用/剩余/使用率、共享文件夹明细、物理硬盘清单、CPU/内存趋势、温度趋势、风扇趋势、网络趋势、Full 数据卷历史，以及完整高负载进程字段。
