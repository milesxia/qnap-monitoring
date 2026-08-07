# Codespaces V9 操作清单

## 1. 在仓库根目录解压覆盖包

```bash
unzip -o qnap-monitoring-v9-codespace-overlay.zip -d .
```

## 2. 先预览旧文件清理范围

```bash
chmod +x scripts/apply-v9.sh
./scripts/apply-v9.sh --check
```

## 3. 执行仓库清理

```bash
./scripts/apply-v9.sh --apply
```

注意：这里只删除 Git 仓库中的旧代码目录，不会连接 NAS，也不会删除 `/data/grafana` 或 `/data/prometheus`。

## 4. 验证

```bash
python3 -m pip install --user PyYAML
python3 scripts/validate_project.py
python3 -m unittest discover -s tests -v
```

## 5. 查看改动

```bash
git status --short
git diff --stat
```

## 6. 建议先提交 V9 分支

```bash
git switch -c v9-unified-dashboard
git add -A
git commit -m "Refactor QNAP Monitoring V9 unified Lite Full dashboard"
git push -u origin v9-unified-dashboard
```

## 7. 合并 main 后手动构建推送

GitHub → Actions → Build and Push QNAP Monitoring V9 → Run workflow

建议第一次：

```text
version = 9.0.0-alpha.1
also_latest = false
```
