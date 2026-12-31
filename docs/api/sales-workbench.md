# 销售工作台 API

版本：0.3.0

所有接口位于 `/api/v1`，需要通过 `Authorization: Bearer <access_token>` 提供登录令牌。

## 工作台概览

`GET /api/v1/workbench/summary`

返回当前用户可见范围内的客户总数、销售阶段分布、未完成任务数、逾期任务数、今日到期任务数、最近 10 条互动及最近/即将到期的 10 条未完成任务。

组织时区由 `organizations.timezone_name` 决定，新组织默认 `Asia/Shanghai`。时间戳以 ISO 8601 格式返回；逾期判断基于 UTC 绝对时间，今日到期边界按组织时区计算。

## 权限范围

| 角色 | 客户统计 | 任务 | 互动 |
| --- | --- | --- | --- |
| owner / admin / manager | 组织内全部 | 组织内全部 | 组织内全部 |
| sales | 本人负责 | 本人负责客户且分配给本人 | 本人负责客户 |
| analyst | 组织内全部 | 组织内全部 | 组织内全部 |

## 客户互动

- `POST /api/v1/customers/{customer_id}/interactions`
- `GET /api/v1/customers/{customer_id}/interactions`

支持 `phone`、`wechat`、`visit`、`test_drive`、`email`、`other` 渠道。保存沟通摘要；未经授权不得写入完整私人聊天记录。

## 跟进任务

- `POST /api/v1/customers/{customer_id}/tasks`
- `GET /api/v1/tasks?status=open&due_before=<ISO-8601>`
- `PATCH /api/v1/tasks/{task_id}`

状态：`open`、`in_progress`、`completed`、`cancelled`。优先级：`low`、`normal`、`high`、`urgent`。

销售只能为本人负责的客户创建任务，不能给其他员工分配任务；管理角色可向组织内有效成员分配任务。

## 本地验证

在 `services/api` 目录执行：

```bash
python -m pip install -e ".[test]"
python -m pytest
alembic heads
```

CI 未显示绿色之前，不应将此分支视为通过验证或可部署生产。
