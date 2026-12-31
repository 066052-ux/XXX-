# 尊界产品知识库 V0.9

## 目标

建立可追溯、可审核、按组织隔离的尊界车型知识库。当前阶段只建设数据结构与审核流程，不预置未经官方核实的车型参数、价格、权益、库存或交付承诺。

## 数据模型

每条知识记录包含：
- 车型与版本：`model_name`、`version_name`
- 分类与事实键：`category`、`fact_key`
- 事实内容：`fact_value`
- 来源：`source_url`、`source_title`、`source_type`
- 审核状态：`verification_status`、`verified_by_user_id`、`verified_at`
- 有效期：`valid_until`
- 组织归属与创建者：`organization_id`、`created_by_user_id`

## API

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/product-knowledge` | 查询已核验且未过期知识 |
| POST | `/api/v1/product-knowledge` | 管理角色提交待核验知识 |
| POST | `/api/v1/product-knowledge/{entry_id}/verify` | 管理角色人工核验 |
| GET | `/api/v1/product-knowledge/compare?model_name=...` | 按版本汇总已核验事实 |

## 来源与审核规则

- `official` 来源仅允许 HTTPS 且主机名属于 `hima.auto`、`huawei.com` 或 `consumer.huawei.com`。
- 创建知识时一律进入 `pending`，不能因提交者选择官方来源而自动可信。
- 只有 owner/admin/manager 可以提交和核验。
- sales 只能读取已核验且未过期内容。
- 过期知识不能核验，也不会出现在销售查询和版本对比结果中。
- 每次创建和核验写入审计日志。
- 比较结果只列出有证据的字段；缺失字段不能解释为“没有该配置”。

## 重要边界

域名白名单只验证来源主机名，不代表网页内容已经被系统自动读取或证实。人工核验必须确认页面内容、适用车型/版本、发布日期及当前有效性。当前没有真实产品参数被导入；此文档不构成车型配置说明。

## 后续

1. 建立官方资料采集和内容快照流程。
2. 为每个知识条目保存页面标题、发布日期、核验人和证据摘录。
3. 增加冲突检测与历史版本，不覆盖旧事实。
4. 将检索结果接入客户需求匹配与销售对话助手。
