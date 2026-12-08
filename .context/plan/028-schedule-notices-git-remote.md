# 028 定时任务通知、重复日程与 Git 远端操作

标题   : 补齐定时任务、日程和 Git 面板的缺项
影响域  : frontend、business_api、shell
承接 Agent: backend（business_api、shell）→ frontend
依赖新增: 无

## 范围

- 定时任务：运行结束弹系统通知，按任务选择模型渠道，Agent 在对话中管理任务。
- 日程：重复规则、到点提醒与稍后提醒，Agent 在对话中读写日程。
- Git 面板：新建分支、推送、拉取。

## 契约变更（OpenAPI，均为新增字段、参数或路由）

定时任务：

- `AutomationIn/UpdateIn/Out` 增加 `channelId` 与 `notify`，`AutomationOut` 另有 `failureCount`。
- `channelId` 为空时沿用模型设置，`default` 固定使用默认模型，其余为模型渠道 id。
  被任务使用的渠道不能删除，返回 409。
- `notify`：`always | success | error | never`，默认 `always`。用户停止的运行不通知。
- 连续失败 5 次后任务自动暂停。

日程：

- `CalendarEventIn/UpdateIn/Out` 增加 `recurrence` 与 `reminderMinutes`，`Out` 另有 `occurrence`。
- `recurrence`：`{ freq: daily|weekly|monthly|yearly, interval, weekdays(0=周一), until, count }`，
  `until` 与 `count` 只能设一项。按本机时区展开，当月没有对应日期时取月末。
- `reminderMinutes` 为提前分钟数，空值不提醒，负数表示开始之后，供全天日程在当天提醒。
- 按范围查询时，重复日程的每一次单独成为一项，`occurrence` 为该次的开始时间。
- `PATCH/DELETE /api/v1/calendar/events/{eventId}` 增加查询参数 `scope=this|future|all` 与
  `occurrence=<ms>`，默认 `all`。
- `GET /api/v1/calendar/reminders` 返回已到时间且未处理的提醒。
  `POST /api/v1/calendar/reminders/{eventId}` 接收 `{ start, snoozeMinutes: 5|10|30|60|null }`，
  空值表示确认。
- 重复日程及其中单独修改的某一次不参与 macOS 日历同步。

Git 面板（`/api/v1/conversations/{id}/workspace/git`）：

- 状态增加 `remotes`、`upstream`、`ahead`、`behind`。
- 操作增加 `create_branch { branch }`、`push`、`pull`。
- 首次推送建立跟踪。拉取优先快进。两边都有提交时按用户的 `pull.rebase` 设置处理，
  要求已跟踪的改动先提交，出现冲突则恢复到拉取前。
- 远端操作使用用户的全局 Git 配置、凭据助手、SSH 和应用代理设置，限时 120 秒，不弹出输入，
  不运行仓库钩子。仓库自带凭据、SSH、URL 改写或合并程序配置，或使用 LFS 时，提示改用终端。
- 项目团队的工作树不提供这三项操作，沿用原有的更新与合入流程。

内部接口：`POST /internal/v1/desktop/notices` 仅接受 Electron 主机令牌，取走待显示的通知。

## Agent 工具

- `list/get/create/update/delete_automation`、`run_automation_now`。
- `list/get/create/update/delete_calendar_event`，修改与删除可指定单次、以后或整个系列。
- 时间以本机时区的文本传递。计划模式和只读回合仅可读取。
- 定时任务运行时不能创建、启动或删除任务，可以更新自身。子会话和定时任务中不能删除。

## `window.api` 变更

`window.api.desktop` 增加 `takeOpenRequest()` 与 `onOpenRequest(listener)`，用于点按系统通知后
打开结果会话或日程。主进程每 10 秒取一次通知，窗口关闭后仍会弹出。

## 数据结构（无迁移）

- `automations/tasks.json`、`calendar/events.json` 增加上述字段，旧记录缺少时使用默认值。
- 新增 `calendar/reminders.json`，保存每个日程最近一次提醒的处理状态。
- 应用未运行时到期的提醒，7 天内启动会补发一次。

## 验收

- pytest：重复规则展开与单次修改、提醒与推迟、任务通知与暂停、Agent 工具权限、
  真实 Git 仓库的推送与拉取。
- 实机（真实模型 + 真实 Electron 窗口）：对话创建任务与重复日程并修改；任务用所选渠道运行，
  系统通知点按后打开结果会话；提醒卡片、稍后提醒、窗口关闭时的通知；
  新建分支、首次推送、拉取、推送被拒后先拉取再推送。
