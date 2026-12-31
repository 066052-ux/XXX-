# 企业微信回调接入（V1 基础层）

## 当前能力

服务端回调地址：

- GET/POST `/api/v1/integrations/wecom/callback`

实现内容：

1. GET URL 验证：校验 `msg_signature`，使用 EncodingAESKey 解密 `echostr`，并校验 CorpID。
2. POST 事件接收：校验签名、AES-CBC 解密、PKCS7 去填充、校验消息长度与 CorpID。
3. XML 解析：提取事件类型、变更类型及企业成员/外部联系人标识。
4. 多租户路由：当前基础版本通过 `WECOM_ORGANIZATION_SLUG` 将此回调入口绑定到一个组织。
5. 幂等收件箱：使用解密后消息的 SHA-256 摘要去重，重复回调返回 success。
6. 敏感标识加密：`ExternalUserID` 和 `UserID` 使用独立 Fernet 密钥加密后入库；不保存完整原始 XML 或聊天正文。

## 环境变量

需一次性配置以下全部变量，否则回调接口保持关闭并返回 HTTP 503：

- `WECOM_TOKEN`：企业微信回调 Token。
- `WECOM_ENCODING_AES_KEY`：企业微信后台提供的 43 位 EncodingAESKey。
- `WECOM_CORP_ID`：企业微信 CorpID。
- `WECOM_ORGANIZATION_SLUG`：本回调绑定的已初始化组织 slug。
- `WECOM_EVENT_ENCRYPTION_KEY`：独立 Fernet 密钥，用于加密回调中的用户标识。

生成 Fernet 密钥：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

生产环境应通过 Secret Manager 注入这些值，不要提交到 Git，不要复用 JWT 密钥。轮换加密密钥前，必须先设计历史密文重加密流程。

## 数据表

迁移：`0004_wecom_callback_events`

`wecom_callback_events` 保存：

- 组织 ID、事件摘要、事件类型、变更类型
- 加密后的外部联系人/企业成员 ID
- 接收时间、处理状态、处理完成时间

当前状态统一为 `received`。本阶段只完成安全接收和持久化，尚未将外部联系人自动绑定 CRM 客户，也不会自动生成互动记录或发送消息。

## 上线前要求

- 在企业微信管理后台配置可信回调域名、Token、EncodingAESKey，并开通相应客户联系权限。
- 通过 HTTPS 暴露回调地址。
- 仅在企业已开通相应权限并完成员工/客户告知与授权的前提下启用。
- 为回调收件箱增加监控、失败重试、死信处理和保留期限。
- 当前配置为单组织回调绑定；多组织 SaaS 需要按可信回调身份/独立应用凭据隔离配置，不能仅凭请求体中的 OrgID 路由。
- 真实企业微信联调、客户匹配、会话内容存档和消息发送尚未实现。

## 测试

```bash
cd services/api
python -m pip install -e ".[test]"
python -m pytest
alembic heads
```


## 管理端事件收件箱与人工客户绑定

- `GET /api/v1/integrations/wecom/events?status=received&limit=50`
  - 仅 `owner/admin/manager` 可查看当前组织的事件收件箱。
  - 返回事件类型、变更类型、接收时间和处理状态，不暴露加密标识。
- `POST /api/v1/integrations/wecom/events/{event_id}/link-customer`
  - 请求体：`{"customer_id":"<CRM customer UUID>"}`
  - 仅管理角色可执行；事件与客户必须属于当前组织。
  - 外部联系人 ID 使用 Fernet 加密保存，并以 SHA-256 摘要建立组织内唯一映射。
  - 操作写入审计日志，事件状态改为 `linked`。

这是人工审核绑定，不是自动客户识别。V1 当前尚未同步企业微信客户详情，也不会把事件自动转成互动时间线或自动发消息。


## 事件转销售跟进（V0.5）

管理者或该客户的负责人可以将已绑定事件转成 CRM 工作：

`POST /api/v1/integrations/wecom/events/{event_id}/create-follow-up`

请求示例：

```json
{
  "due_at": "2027-01-02T10:00:00+08:00",
  "task_title": "联系客户确认尊界 S800 试驾",
  "task_description": "确认客户关注配置、试驾时间和主要顾虑。",
  "priority": "high"
}
```

执行后：
- 在客户互动时间线写入一条 `wechat` / `internal` 记录。
- 创建跟进任务，并分配给 CRM 客户负责人。
- 将事件状态更新为 `processed`。
- 写入审计日志。
- 同一事件只能转换一次；重复请求返回 HTTP 409。

该流程不会把“新增外部联系人”错误解释为客户购买意向，也不会伪造聊天摘要。互动记录明确说明这只是平台事件，未获取聊天正文。下一步需通过获批的企业微信客户详情 API 或合规会话内容存档流程，才能提供更丰富的客户资料与沟通分析。


## 回调格式兼容说明

客户联系事件存在两类 XML 结构：

- 企业自建应用/系统应用常见结构：`ToUserName`、`Event`、`ChangeType`。
- 第三方应用指令回调结构：`AuthCorpId`、`InfoType`、`ChangeType`。

接收端兼容上述两种企业身份字段，并优先从 `Event` / `InfoType` 解析事件类型。配置的 CorpID 必须与回调中的 `ToUserName` 或 `AuthCorpId` 一致。

参考文档：
- 企业微信客户联系事件概述及回调配置：url企业微信客户联系事件概述https://qiyeweixin.apifox.cn/doc-417789
- 企业微信客户联系事件格式：url企业微信客户联系事件格式https://qiyeweixin.apifox.cn/doc-417790
- 企业微信获取客户详情 API：url获取客户详情 APIhttps://s.apifox.cn/apidoc/docs-site/406014/api-10061621


## 企业微信客户资料同步（V0.6）

### 前置配置

在原有回调配置基础上，额外配置独立的客户联系应用 Secret：

- `WECOM_CONTACT_SECRET`

该 Secret 必须来自已获客户基础信息权限的企业微信系统应用“客户联系”或获准调用的自建应用。它不是回调 Token，也不是 EncodingAESKey。

### API

`POST /api/v1/integrations/wecom/events/{event_id}/sync-profile`

仅允许：
- 管理角色同步组织内已绑定客户；
- Sales 同步自己负责的 CRM 客户；
- Analyst 不允许执行同步。

服务端先通过 `/cgi-bin/gettoken` 获取并缓存 Access Token，再调用 `/cgi-bin/externalcontact/get` 获取客户详情。每次核对返回的 `external_userid` 与请求目标一致。

### 数据最小化

当前仅保存：
- 对外展示名称、职位、企业名称；
- 联系人类型、添加来源、渠道 state；
- 可见跟进成员的 userid、备注、描述、添加时间和标签。

不保存头像、性别、unionid、备注手机号、完整客户原始响应或聊天正文。客户详情 API 的 follow_user 受应用可见范围限制；客户跟进人超过 500 人时，官方接口支持 cursor 分页，当前版本尚未实现该分页。

### 重要限制

- 当前使用单组织环境配置，尚未实现 SaaS 多租户凭据隔离。
- Access Token 缓存在当前 API 进程内；多副本部署需改为共享缓存或集中 Token 服务。
- 真实企业微信凭据联调尚未执行。
- 客户资料同步只写入独立微信资料表，不覆盖 CRM 客户姓名、手机号、预算、车型偏好或购买时间。
