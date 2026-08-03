# QNAP 统一监控 v8.16（组件化 Docker Hub 版）

本项目从 `qnap-monitoring-single-yaml-v8.16` 拆分而来，完整保留：

- CPU、内存、温度、系统风扇、CPU HAL 风扇监控
- 当前上传/下载与时间范围累计上传/下载
- QTS / QuTS hero 自动识别
- 共享文件夹容量扫描和硬盘清单缓存
- PCIe、GPU、网卡、NVMe、传感器动态看板
- 高负载进程表
- Dashboard 模板哈希缓存和实时采集器状态

## 设计原则

用户只需要修改 `.env`。所有脚本、Prometheus 配置、Grafana 数据源和看板 JSON 均封装在镜像中，根据环境变量自动运行。

此外，本版本把 Dashboard Builder 状态文件放入独立命名卷，Grafana 的看板目录中只保留真正的 `qnap-cn.json`，避免状态 JSON 被 Grafana 当作看板反复报错。拆分后的看板 JSON 也会原样保留 `$__range`，不会再被 Compose 插值吞掉。

## 一、上传到 GitHub 后构建镜像

你已经在仓库中添加：

- Repository variable：`DOCKERHUB_USERNAME`
- Repository secret：`DOCKERHUB_TOKEN`

将本项目全部上传到仓库根目录后：

1. 打开 GitHub 仓库的 **Actions**。
2. 选择 **Build and Push Docker Images**。
3. 点击 **Run workflow**。
4. 版本保持 `8.16`。
5. 等待 9 个镜像全部显示绿色。

生成的镜像包括：

- qnap-exporter
- qnap-host-exporter
- qnap-realtime-exporter
- qnap-process-exporter
- qnap-pcie-exporter
- qnap-fan-exporter
- qnap-dashboard-builder
- qnap-prometheus
- qnap-grafana

每个镜像会同时发布 `8.16` 和 `latest` 标签，并构建 `linux/amd64`、`linux/arm64` 两种架构。

## 二、准备部署配置

复制环境变量模板：

```bash
cp .env.example .env
```

至少修改：

```dotenv
DOCKERHUB_USERNAME=你的DockerHub用户名
NAS_IP=NAS的IP地址
SNMP_COMMUNITY=NAS中配置的SNMP团体名称
GRAFANA_ADMIN_PASSWORD=新的Grafana密码
DATABASE_PASSWORD=新的数据库密码
```

不要把真实 `.env` 上传到公开 GitHub 仓库；项目已经通过 `.gitignore` 忽略它。

## 三、启动

```bash
docker compose --env-file .env config
docker compose --env-file .env pull
docker compose --env-file .env up -d
```

Grafana 默认地址：

```text
http://NAS_IP:3300
```

默认用户名来自 `GRAFANA_ADMIN_USER`，密码来自 `GRAFANA_ADMIN_PASSWORD`。

## 四、更新版本

修改 `.env`：

```dotenv
QNAP_MONITORING_TAG=8.16
```

然后执行：

```bash
docker compose --env-file .env pull
docker compose --env-file .env up -d
```

## 配置说明

所有可修改项目都列在 `.env.example`，包括 NAS IP、SNMP、时区、数据目录、数据库账号密码、Grafana 账号密码、全部外部端口、数据保留周期、共享目录扫描周期、进程面板、PCIe 和风扇采集参数。
