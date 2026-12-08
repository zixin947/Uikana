# 026 日程与定时任务对齐 参考应用

标题   : 把左侧图标栏的「日程」「自动化」从页面草稿改为真实功能，交互对齐 参考应用
影响域  : frontend、business_api
承接 Agent: backend（business_api）→ frontend

## 背景

两个入口目前由 `IntegrationPage` 渲染，显示"待接入后端"，内容只留在本次会话草稿里。
参考应用 的对应能力：

- 日程：周/月视图、全天行与小时网格、「新建日程 ⌘+N」弹窗（标题、分组、开始/结束、全天）。
- 定时任务：左侧任务列表（搜索、排序、运行会话），中间写任务描述，右侧配置
  （启用、运行频率、仅在每日时段内运行、运行日、运行次数上限、项目、运行一次）。
  任务以完全权限无人值守运行，结果保存在会话里，需要应用保持运行。

## 本期范围

做：日程增删改查与分组；定时任务增删改查、调度、手动运行一次、运行记录与结果会话。
不做（列为后续）：同步系统日历、飞书通知、用对话让 Agent 创建定时任务、按任务单独选模型
（当前沿用全局模型设置）。

后续进展：系统日历同步见 [027](027-desktop-capability-batches.md) 戊批。系统通知、单独选模型、
对话内创建任务、重复日程和到点提醒见 [028](028-schedule-notices-git-remote.md)。

## 契约变更（OpenAPI，新增，不改已有路由）

日程：

- `GET /api/v1/calendar/events?start=<ms>&end=<ms>` → `CalendarEventsOut { items }`
- `POST /api/v1/calendar/events` `CalendarEventIn` → `CalendarEventOut`
- `PATCH /api/v1/calendar/events/{eventId}` `CalendarEventUpdateIn` → `CalendarEventOut`
- `DELETE /api/v1/calendar/events/{eventId}` → `DeleteOut`
- `GET /api/v1/calendar/groups` → `CalendarGroupsOut { items }`
- `POST /api/v1/calendar/groups` `CalendarGroupIn { name, color }` → `CalendarGroupOut`
- `DELETE /api/v1/calendar/groups/{groupId}` → `DeleteOut`（该组日程回到未分组）

`CalendarEventOut`：`id, title, groupId|null, start(ms), end(ms), allDay, notes, createdAt, updatedAt`。
`end > start`；全天日程按本地日期起止保存。

定时任务：

- `GET /api/v1/automations` → `AutomationsOut { items }`
- `POST /api/v1/automations` `AutomationIn` → `AutomationOut`
- `PATCH /api/v1/automations/{taskId}` `AutomationUpdateIn` → `AutomationOut`
- `DELETE /api/v1/automations/{taskId}` → `DeleteOut`
- `POST /api/v1/automations/{taskId}/run` → `AutomationRunOut`（后台启动，立即返回）
- `GET /api/v1/automations/{taskId}/runs` → `AutomationRunsOut { items }`

`AutomationOut`：`id, title, prompt, enabled, schedule, maxRuns|null, folderId|null,
runCount, running, lastRunAt|null, nextRunAt|null, lastStatus|null, createdAt, updatedAt`。

`schedule`：

```
kind        : interval | daily | weekly | monthly | once
intervalMinutes : interval 用，1–10080
time        : "HH:MM"，daily/weekly/monthly 用
weekdays    : [0..6]（0=周一），weekly 用
dayOfMonth  : 1–31，monthly 用（超出当月天数取月末）
at          : ms，once 用
window      : { start: "HH:MM", end: "HH:MM" } | null，仅 interval
days        : everyday | weekdays | weekends | custom，interval/daily 用
customDays  : [0..6]，days=custom 时用
```

启用前提：标题与任务描述非空。`maxRuns` 计成功与失败；达到上限自动停用。

`AutomationRunOut`：`id, taskId, conversationId, status(running|completed|failed|cancelled),
error|null, startedAt, finishedAt|null`。

运行中断：应用正常退出时停止运行中的任务并记为 `cancelled`。进程异常退出后，下次启动会在
接收请求前把遗留的 `running` 记为 `cancelled`，并在结果会话写明未完成。中断的运行不会自动重跑。

SSE 与 `window.api`：不变。

## 数据结构（新增文件，无迁移）

- `store/v1/calendar/events.json`、`store/v1/calendar/groups.json`：`{ items: [...] }`
- `store/v1/automations/tasks.json`：`{ items: [...] }`
- `store/v1/automations/runs/<taskId>.json`：最近 50 次运行
- 写入走 `LocalStore.transaction()`，与现有原子替换和 journal 恢复一致。

## 执行方式

- 调度器随 Business API 生命周期启动，每 20 秒检查一次到期任务；按本机时区计算。
- 错过的触发点（应用未运行）在启动后只补跑一次，再从当前时间算下一次。
- 一次运行：在所选项目下新建会话「<任务名> · MM/DD HH:mm」→ 写入用户消息 →
  通过 Kernel 运行时跑一轮（会话权限为 auto，原生 ask 已停用）→ 写回助手回复与思考。
- 同一任务正在运行时，新的触发跳过。

## 验收

- pytest：日程增删改查与分组删除；调度时间计算（间隔+时段+运行日、每天、每周、每月、
  一次）；次数上限停用；运行一次写入会话消息（用替身运行器）。
- 实机（真实模型 + 真实 Electron 窗口）：新建日程在周/月视图显示、编辑、删除；
  新建定时任务 → 运行一次 → 结果会话出现在左侧运行记录与项目里，回复来自真实模型；
  设为每 1 分钟后能自动触发一次。
- `npm run typecheck`、`npm run lint`、backend pytest、ruff、mypy 通过。
