# 导入格式、来源依据与未完成项

## 当前能力表

| 输入 | 本包状态 | 具体范围 |
| --- | --- | --- |
| QNAP 导航交换格式 v1 JSON | 已编写解析与提交 | 分组、导航卡片、内外地址、内嵌/内置/远程引用图标、已有布局数据 |
| Sun-Panel 配置结构 v1 JSON | 已编写解析与提交 | 按官方 `appName` 和结构版本识别；卡片与分组规范化；来源图标能力单列 |
| Sun-Panel V2 分享 ZIP | 待真实格式依据 | 官方确认 ZIP 分享与上传图标能力，但机器清单与资源引用规则尚未取得 |
| Sun-Panel v1.8+ / V2 完整备份 | 待真实格式依据 | 已知包含数据库与资源目录，仍缺相应版本 SQL 结构及可靠识别条件 |
| Docker-Panel v2.3.0 导出/备份 | 待真实格式依据 | 锁定指定产品；已确认有导出备份功能，未取得版本对应机器格式 |
| 其他 JSON / ZIP | 明确返回未支持 | 不按扩展名、同名产品或某个文件名推断兼容 |

“已编写”表示本次离线源码实现状态。目标环境执行结果在 Codespaces 回执中继续记录。

## Sun-Panel 的已知结构

来源为官方 `hslr-s/sun-panel` 的固定源码快照：

`59831cedac62d5388cd5c547aaa078a179b811a8`

顶层以 `appName="Sun-Panel-Config"`、`version=1` 识别，`icons` 保存分组及 children。这里的 v1 是**配置结构版本**，不能扩展成“所有 Sun-Panel V1 应用版本都已兼容”的承诺。

| 来源字段 | QNAP 对应 |
| --- | --- |
| 分组 title / sort | 分组名称与来源顺序 |
| 卡片 title | 导航标题 |
| url | external_url |
| lanUrl | internal_url |
| icon.itemType=2 + HTTP(S) src | 图标远程引用；不在解析过程中访问 URL |
| icon.itemType=2 + 相对路径 | 保留待补资源描述并提示缺少图片文件 |
| 文字图标 / 在线图标库标识 | 保留来源描述，不伪装成已下载的图片 |
| 扩展服务/容器字段 | 明确提示需独立映射，不据此接管现有容器 |

公开导出结构没有携带原始卡片稳定 ID，因此实现使用分组、名称与标准化地址生成衍生标识，并在预览中处理歧义。修改来源地址后不保证仍命中旧衍生 ID，可以通过标准化 URL、既有映射与显式匹配继续处理。

来源 `md5` 是格式元数据，不是身份签名。本包记录实际文件 SHA256 和规范内容摘要；没有把 Python 序列化结果冒充 JavaScript `JSON.stringify` 的完整 MD5 等价实现。

官方源码依据：

- [配置工具](https://github.com/hslr-s/sun-panel/blob/59831cedac62d5388cd5c547aaa078a179b811a8/src/utils/jsonImportExport/index.ts)
- [导入导出组件](https://github.com/hslr-s/sun-panel/blob/59831cedac62d5388cd5c547aaa078a179b811a8/src/components/apps/ImportExport/index.vue)
- [图标模型](https://github.com/hslr-s/sun-panel/blob/59831cedac62d5388cd5c547aaa078a179b811a8/service/models/datatype/itemIcon.go)
- [官方 FAQ：导入导出与备份](https://doc.sun-panel.top/zh_cn/faq/faq.html)
- [官方备份范围](https://doc.sun-panel.top/zh_cn/usage/backup.html)

## Docker-Panel 的产品身份

唯一来源为：

- [980513Myb/docker-panel-wiki](https://github.com/980513Myb/docker-panel-wiki)
- [官方 Wiki 站点](https://980513myb.github.io/docker-panel-wiki/)
- [mouyanbin/docker-panel](https://hub.docker.com/r/mouyanbin/docker-panel)

当前读取 Wiki 快照为 `80f124043128f0685c2a278510ee56c65ad8f42f`。它描述设置、卡片、分组、集成、Agent 信息以及上传资源的备份能力，也说明 `/app/data` 与 SQLite 配置；没有给出 v2.3.0 导出文件的机器 schema。文档中的 Docker labels 不能拿来充当导出 JSON 字段。

[Usage.md 固定版本](https://github.com/980513Myb/docker-panel-wiki/blob/80f124043128f0685c2a278510ee56c65ad8f42f/docs/Usage.md)

本包不会套用另一个名为 DPanel 的项目格式。实际版本或格式没有证据的部分保持待适配状态。

## 补齐解析所需材料

后续可用对应版本的一份真实导出样本，或同等完整的官方格式说明补齐。Docker-Panel 样本应带 v2.3.0 版本信息；Sun-Panel 应区分 V2 分享包与完整备份包。它们属于格式适配材料，不需要再提供另一份聊天记录。

若准备分享样本，优先在只含示例卡片的来源面板导出，避免携带真实 token、Agent 密钥或账号数据库。普通导航迁移不会导入源系统的账号与 Agent 凭据。

## QNAP 自有格式

下方为字段示意，属于本项目定义的交换格式：

```json
{
  "format": "qnap-monitoring.navigation",
  "schema_version": 1,
  "source_namespace": "qnap:EXAMPLE-INSTALLATION",
  "groups": [
    {"source_id":"media","name":"媒体","sort_order":0}
  ],
  "cards": [
    {
      "source_id":"moviepilot-main",
      "title":"MoviePilot V3",
      "group_source_id":"media",
      "internal_url":"http://192.168.1.10:3000/",
      "external_url":null,
      "icon_ref":null,
      "sort_order":0,
      "hidden":false,
      "desktop_layout":{},
      "mobile_layout":{}
    }
  ],
  "icons": []
}
```

示例端口只是导航地址示例，不是 MoviePilot API 端口配置。实际集成实例仍使用 T07.1 的独立 URL 与凭据。

内嵌图标字段为 `icon_ref / mime_type / content_base64`；卡片引用必须能在 icons 中找到，或为当前 T05 目录中存在的 `builtin:` ID，或安全的 HTTP(S) URL。内外 URL 不接受嵌入用户密码及明显凭据查询参数/fragment。交换文件不携带外部服务凭据。
