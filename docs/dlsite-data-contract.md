# 作品资料的来源

[架构](architecture.md) · [期限特典](bonus-evidence-history.md) · [早期接口采样记录](archive/dlsite-data-contract.md)

以下说明应用如何处理响应。站点返回的字段可能随作品、语言和销售状态而变化。

## 编号与路由

`WorkCode` 统一解析 RJ、BJ、VJ 加 6 至 10 位数字，保留前导零，前缀转为大写。查询页可从作品链接和文件夹名中提取编号。多个不同编号由用户选择，批量整理时标记为歧义。

| 前缀 | 查询分区 |
| --- | --- |
| RJ | 使用当前站点配置 |
| BJ | `books` |
| VJ | 先查询 `soft`，根据作品页确定 `soft` 或 `pro`，必要时尝试 `pro` |

路由和请求顺序见 [client.py](../src/dlsite_organizer/providers/dlsite/client.py)。查询链接只取编号，后续请求由应用构造。

## 字段合并

1. `product/info/ajax` 提供标题、精确登记时间、封面、可售状态及翻译关系等基础信息。
2. `api/=/product.json` 补充社团、系列、CV、标签、语言和年龄分级。补充请求失败时保留可用的基础信息。
3. 结构化资料缺失时，应用还会尝试读取作品页内的 JSON-LD。页面未提供的字段保持缺失。

翻译版可能把译者列为社团。此时模板中的社团优先取自原作，译者单独展示。无法确认原作社团时，保留空值。字段级规则见 [merge_product_metadata](../src/dlsite_organizer/providers/dlsite/sources.py)。

## 缓存与观察记录

`work_metadata_cache` 按作品编号保存最近可复用的资料。切换语言后可用 `F5` 刷新。`metadata_observations` 追加各次观察，保留当时的来源和关联证据。查询历史关系时，仍能读到后来从站点消失的关系。

整理页只需要可用于命名的字段。单独打开作品查询时，还会合并当前与历史翻译信息、期限特典和人工判断。批量预览不会逐项展开这部分关系。
