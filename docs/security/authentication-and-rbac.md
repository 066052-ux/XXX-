# 身份认证与 RBAC V1

## 已实现接口

- POST /api/v1/auth/login：邮箱、密码、组织 slug 换取短时效 JWT。
- GET /api/v1/customers：按组织过滤；sales 角色仅返回本人负责客户。
- POST /api/v1/customers：创建客户，归属从认证身份推导。
- GET /api/v1/customers/{id}：仅在当前组织与授权数据范围内读取。
- PATCH /api/v1/customers/{id}：仅在当前组织与授权数据范围内修改。

## 角色

| 角色 | 客户读取 | 创建/修改 | 数据范围 |
|---|---|---|---|
| owner | 是 | 是 | 当前组织 |
| admin | 是 | 是 | 当前组织 |
| manager | 是 | 是 | 当前组织 |
| sales | 是 | 是 | 本人负责客户 |
| analyst | 是 | 否 | 当前组织，只读 |

## 安全设计

- 密码使用 Argon2 哈希，明文密码不入库。
- JWT 只承载 user_id 与 organization_id；每次请求重新查询用户、组织和 Membership 状态。
- 客户组织和负责人由服务端身份推导。
- 跨组织或越权读取统一返回 404，减少资源存在性泄露。
- 客户创建和修改写入 AuditLog。
- 登录令牌默认 30 分钟有效。

## 首次管理员初始化

完成数据库迁移后，使用 services/api/scripts/bootstrap_admin.py 创建第一个组织和 owner。脚本通过环境变量接收初始化密码，不提供公开注册接口，也不允许重复初始化。

## 尚未完成的生产安全项

- 生产环境 JWT secret 强制校验与 Secret Manager 接入。
- 登录速率限制、账号锁定、密码重置与 MFA。
- PostgreSQL RLS（行级安全）策略。
- 完整审计覆盖、request_id 与结构化日志。
- RBAC 与跨组织/跨销售人员隔离的集成测试。
- HTTPS、CORS 白名单、备份与恢复演练。

当前版本是开发基线，不可直接承载生产客户数据。
