# QNAP Monitoring V9 Architecture

## 产品边界

QNAP Monitoring V9 是通用 QNAP NAS 系统资源看板。兼容逻辑以设备能力探测为中心，而不是以具体型号为中心。

```text
Browser :3300
    |
FastAPI + Vue/ECharts
    |
    +---- app.db        用户 / Session / 设置
    |
    +---- Latest Cache --------------------------+
    |                                            |
    +---- History API ---- metrics.db            |
                           ^                      |
                           | Full only            |
                      Metrics Writer              |
                           ^                      |
                           |                      |
                    Collector Manager ------------+
                           |
       +---------+---------+---------+---------+---------+
       |         |         |         |         |         |
     9273      9274      9277      9276      9275      9278
     QNAP      Host    Realtime   Process     PCIe       Fan
     SNMP      host      /proc      /proc     /sys       SNMP/
               files                                      HAL/hwmon
```

Exporter 仍输出 Prometheus text exposition format，但 V9 不运行 Prometheus Server。Collector Manager 只消费这些已有输出。

## V8.17 获取方式必须保持

- CPU / 网络 / uptime / load：`qnap-realtime-exporter`，读取宿主机 `/proc` / `/sys`。
- 内存：`qnap-host-memory.sh`，保持 QTS / QuTS hero / ZFS ARC 识别口径。
- 数据卷/共享文件夹：`qnap-refresh-shared-folders.sh` + 缓存读取；保持池去重和嵌套共享目录去重。
- 物理硬盘清单：`qnap-disk-once.conf` 的 QNAP SNMP OID。
- CPU/系统/硬盘温度：QNAP SNMP Exporter。
- 风扇：原统一 Fan Exporter，动态合并其既有来源。
- 进程：`qnap-process-exporter` 读取宿主机 `/proc`。
- PCIe/GPU/NVMe：原 PCIe Exporter，自适应存在的设备。

V9 可以重写 API、数据库和页面，但不应为“方便显示”而换掉上述采集来源。

## Alpha.2 关键回归修复

V8.17 Host Exporter 的入口脚本固定读取 `/etc/telegraf/telegraf.conf`，硬盘刷新脚本固定读取 `/etc/telegraf/qnap-disk-once.conf`。Alpha.1 Dockerfile 曾把两份文件复制到 `/etc/qnap-monitoring/`，导致 Host Exporter 数据链路断开。Alpha.2 恢复 V8.17 原路径，并在 `scripts/validate_project.py` 中加入静态回归检查。

## 存储口径

V9 Dashboard 的“存储概览”必须使用：

```text
qnap_shared_folder_summary_total_bytes
qnap_shared_folder_summary_used_bytes
qnap_shared_folder_summary_free_bytes
qnap_shared_folder_summary_used_percent
qnap_shared_folder_summary_share_count
```

物理盘总容量和数据卷已用空间是不同概念，不允许用物理硬盘容量求和替代数据卷，也不允许用临时 statfs used/free 算法替换 V8.17 的共享目录汇总口径。

## Lite / Full

Lite 和 Full 不改变采集器，只改变样本到达 Collector Manager 后是否进入 SQLite。

```text
Exporter -> Collector Manager -> Latest Cache -> Dashboard
                           |
                           +-> Full only -> SQLite
```

因此模式切换不会改变“当前值”的获取方式。
