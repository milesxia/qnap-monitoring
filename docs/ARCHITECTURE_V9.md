# V9 Architecture

```text
Browser
   |
   | :3300
   v
FastAPI + Vue static frontend
   |
   +--> Auth / Settings --> /data/app.db
   |
   +--> Latest metric cache <---------------------------+
   |                                                    |
   +--> History API --> /data/metrics.db                 |
                        ^                                |
                        | Full only                      |
                        |                                |
                 Metrics writer                         |
                        ^                                |
                        |                                |
                Collector Manager ----------------------+ 
                        |
        +---------------+-------------------------------+
        |        |        |        |        |           |
      9273     9274     9277     9276     9275        9278
      SNMP     Host   Realtime   Process    PCIe        Fan
```

Exporter 继续使用现有代码，V9 的 Collector Manager 通过容器内回环地址读取 Prometheus text exposition format，但不再运行 Prometheus Server。

Lite 与 Full 的采集链路相同。差异只发生在 Collector Manager 获取到样本之后：

- Lite：更新内存中的 latest cache，结束。
- Full：更新 latest cache，并将允许持久化的指标批量写入 SQLite。

数据库拆分：

- `app.db`：账号、Session、设置、审计。
- `metrics.db`：时序指标。

这样 Lite 仍然可以保存账号配置，但不会持续写监控历史。
