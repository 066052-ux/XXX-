# Sales Workbench API

## Endpoint

`GET /api/v1/workbench/summary`

Requires a valid bearer access token. The endpoint returns one compact payload for the sales home screen.

## Response fields

| Field | Meaning |
|---|---|
| `generated_at` | UTC timestamp when the summary was generated |
| `timezone` | Time basis used for task-day boundaries; currently UTC |
| `customer_count` | Customers visible to the current principal |
| `customers_by_stage` | Customer count grouped by CRM stage |
| `open_task_count` | Open and in-progress tasks visible to the current principal |
| `overdue_task_count` | Open and in-progress tasks with a due time before now |
| `due_today_task_count` | Open and in-progress tasks due during the current UTC day |
| `upcoming_tasks` | Up to 10 next open/in-progress tasks |
| `recent_interactions` | Up to 10 latest interaction summaries |

## Access scope

- `owner`, `admin`, `manager`: all customers, tasks and interactions in the active organization.
- `sales`: only customers owned by the current user, tasks assigned to the current user and attached to their own customers, and interactions attached to their own customers.
- `analyst`: organization-wide read-only summary.

All queries are constrained by the authenticated organization. Cross-organization data is never included.

## Example request

```http
GET /api/v1/workbench/summary HTTP/1.1
Authorization: Bearer <access-token>
```

## Operational notes

- This endpoint is read-only and does not create audit events.
- Task counts exclude completed and cancelled tasks.
- The current implementation uses UTC for day boundaries. A future organization-level timezone setting should replace this fixed policy before multi-region rollout.
- Interaction summaries should contain only business-relevant notes. Do not ingest private chat contents unless the organization has the required platform permissions and customer notices/consents.
