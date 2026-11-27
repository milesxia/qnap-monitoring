# 源码基线与依赖证据

本包基于已取回的实际历史交付文件编写，未把它们当作当前 Codespaces HEAD 的完整镜像。

| 来源包 | 用途 |
| --- | --- |
| qnap-monitoring-v11-t07.1-integration-center.zip | 本次直接前置；六个集成文件的原摘要与新内容配对 |
| qnap-monitoring-v11-t05-1-navigation-cards.zip | navigation_groups / navigation_cards、字段约束与布局数据 |
| qnap-monitoring-v11-t05-2-address-policies-lucky.zip | Lucky key、地址来源与字段级保护 |
| qnap-monitoring-v11-t05-3-identity-autodetect-v4.zip | 已有容器身份与重建连续性边界 |
| qnap-monitoring-v11-t05-4-icon-library.zip | 图标缓存 BLOB、资源约束、图片清理与引用规则 |
| 用户此前提供的源代码文本 | app/main.py、配置、角色鉴权、通知管理器及生命周期接入 |

T07.1 前置包 SHA256：

```text
b46574957e02e1ac7e938f14b07fcf84ffdfe3da7f91f3b891278bafa15f6b69
```

项目原 V10 基线为 `83c636fd3d81221624a432ea65fc77dfd3e81b38`，目标分支为 `v11-alpha1-integration`。这两个信息不代表已经读取了用户当前工作区的所有本地改动。

`PACKAGE.json` 保存前置包标识、源文件允许的旧摘要和本包文件清单；`SHA256SUMS.json` 保存实际交付文件摘要。安装器按内容和入口处理，保留不同于已知前置版本的用户源码。

## 运行数据变化

- 新建 `/data/security-center.db` 与 `/data/security-center.key`。
- 在 app.db 追加 `security_import_schema`、`security_import_sources`、`security_import_commits`。
- 复用真实 T05 表结构与资源处理方法，导入提交在同一 app.db 事务中完成。
- 原生维护状态位于 `/data/.qnap-maintenance/`；运行锁位于 `/data/.qnap-maintenance.lock`。
- 现有 T05 store 初始化仍由其所属模块执行。本包的原生档案与导入恢复点另行加密，不改变历史模块已有恢复文件的格式。

## 接口来源

Sun-Panel 与 Docker-Panel 的互操作依据、具体已知/未知结构见 `IMPORT_FORMATS.md`。网络、安全和备份实现使用现有 Python / cryptography 依赖，不增加 Redis、PostgreSQL、Prometheus 或 Grafana 等新服务容器。

QNAP 默认项目部署路径依据用户项目资料：`/share/Container/<项目名称>`。该默认值不替代多存储池及授权路径需求。
