// 日程与定时任务的 Business API 客户端，类型与 docs/openapi.json 中的 calendar / automations 一致。
const apiBase = 'http://127.0.0.1:8000/api/v1'

// 重复规则，weekdays 以 0 表示周一，仅每周重复使用。
export interface CalendarRecurrence {
  freq: 'daily' | 'weekly' | 'monthly' | 'yearly'
  interval: number
  weekdays: number[]
  until: number | null
  count: number | null
}

// 重复日程的修改范围：仅此次、此次及以后、整个系列。
export type EventScope = 'this' | 'future' | 'all'

export interface CalendarEvent {
  id: string
  title: string
  groupId: string | null
  start: number
  end: number
  allDay: boolean
  notes: string
  recurrence: CalendarRecurrence | null
  // 提前提醒的分钟数，负数表示开始之后，空值表示不提醒。
  reminderMinutes: number | null
  // 重复日程的每一次单独成为一项，此处为该次的开始时间。
  occurrence: number | null
  createdAt: number
  updatedAt: number
}

export interface CalendarReminder {
  eventId: string
  title: string
  start: number
  end: number
  allDay: boolean
}

export interface CalendarEventInput {
  title: string
  groupId: string | null
  start: number
  end: number
  allDay: boolean
  notes?: string
  recurrence?: CalendarRecurrence | null
  reminderMinutes?: number | null
}

export interface CalendarGroup {
  id: string
  name: string
  color: string
  createdAt: number
}

export type ScheduleKind = 'interval' | 'daily' | 'weekly' | 'monthly' | 'once'
export type RunDays = 'everyday' | 'weekdays' | 'weekends' | 'custom'
export type AutomationNotify = 'always' | 'success' | 'error' | 'never'
export type AutomationRunStatus = 'running' | 'completed' | 'failed' | 'cancelled'

export interface AutomationSchedule {
  kind: ScheduleKind
  intervalMinutes: number
  time: string
  weekdays: number[]
  dayOfMonth: number
  at: number | null
  window: { start: string; end: string } | null
  days: RunDays
  customDays: number[]
}

export interface Automation {
  id: string
  title: string
  prompt: string
  enabled: boolean
  schedule: AutomationSchedule
  maxRuns: number | null
  folderId: string | null
  // 空值沿用模型设置，default 固定使用默认模型，其余为模型渠道 id。
  channelId: string | null
  notify: AutomationNotify
  runCount: number
  failureCount: number
  running: boolean
  lastRunAt: number | null
  nextRunAt: number | null
  lastStatus: AutomationRunStatus | null
  createdAt: number
  updatedAt: number
}

export type AutomationPatch = Partial<
  Pick<
    Automation,
    'title' | 'prompt' | 'enabled' | 'schedule' | 'maxRuns' | 'folderId' | 'channelId' | 'notify'
  >
>

export interface AutomationRun {
  id: string
  taskId: string
  conversationId: string
  status: AutomationRunStatus
  error: string | null
  startedAt: number
  finishedAt: number | null
}

export class ScheduleApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string
  ) {
    super(message)
  }
}

async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(apiBase + path, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(15000)
    })
  } catch {
    throw new ScheduleApiError(0, 'network', '无法连接本地服务，请确认服务已启动。')
  }
  if (!response.ok) {
    const error = (await response.json().catch(() => null)) as {
      code?: string
      message?: string
    } | null
    throw new ScheduleApiError(
      response.status,
      error?.code ?? 'request_failed',
      error?.message || '操作失败，请重试。'
    )
  }
  return (await response.json()) as T
}

function eventPath(id: string, scope: EventScope, occurrence: number | null): string {
  const query = new URLSearchParams({ scope })
  if (occurrence !== null) query.set('occurrence', String(occurrence))
  return `/calendar/events/${encodeURIComponent(id)}?${query}`
}

export const calendarApi = {
  listEvents: (start: number, end: number) =>
    request<{ items: CalendarEvent[] }>(`/calendar/events?start=${start}&end=${end}`).then(
      (data) => data.items
    ),
  createEvent: (input: CalendarEventInput) =>
    request<CalendarEvent>('/calendar/events', 'POST', input),
  updateEvent: (
    event: Pick<CalendarEvent, 'id' | 'occurrence'>,
    input: Partial<CalendarEventInput>,
    scope: EventScope = 'all'
  ) => request<CalendarEvent>(eventPath(event.id, scope, event.occurrence), 'PATCH', input),
  deleteEvent: (event: Pick<CalendarEvent, 'id' | 'occurrence'>, scope: EventScope = 'all') =>
    request<{ ok: true }>(eventPath(event.id, scope, event.occurrence), 'DELETE'),
  listReminders: () =>
    request<{ items: CalendarReminder[] }>('/calendar/reminders').then((data) => data.items),
  settleReminder: (reminder: CalendarReminder, snoozeMinutes: number | null) =>
    request<{ items: CalendarReminder[] }>(
      `/calendar/reminders/${encodeURIComponent(reminder.eventId)}`,
      'POST',
      { start: reminder.start, snoozeMinutes }
    ).then((data) => data.items),
  listGroups: () =>
    request<{ items: CalendarGroup[] }>('/calendar/groups').then((data) => data.items),
  createGroup: (name: string, color: string) =>
    request<CalendarGroup>('/calendar/groups', 'POST', { name, color }),
  deleteGroup: (id: string) =>
    request<{ ok: true }>(`/calendar/groups/${encodeURIComponent(id)}`, 'DELETE')
}

export const automationApi = {
  list: () => request<{ items: Automation[] }>('/automations').then((data) => data.items),
  create: (input: AutomationPatch = {}) => request<Automation>('/automations', 'POST', input),
  update: (id: string, patch: AutomationPatch) =>
    request<Automation>(`/automations/${encodeURIComponent(id)}`, 'PATCH', patch),
  remove: (id: string) => request<{ ok: true }>(`/automations/${encodeURIComponent(id)}`, 'DELETE'),
  run: (id: string) => request<AutomationRun>(`/automations/${encodeURIComponent(id)}/run`, 'POST'),
  runs: (id: string) =>
    request<{ items: AutomationRun[] }>(`/automations/${encodeURIComponent(id)}/runs`).then(
      (data) => data.items
    )
}

export const weekdayLabels = ['一', '二', '三', '四', '五', '六', '日']

// 前端 Date.getDay() 以周日为 0，后端以周一为 0。
export function backendWeekday(date: Date): number {
  return (date.getDay() + 6) % 7
}

export function pad(value: number): string {
  return String(value).padStart(2, '0')
}

export function formatClock(ms: number): string {
  const date = new Date(ms)
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function formatDateTime(ms: number): string {
  const date = new Date(ms)
  const now = new Date()
  const sameDay = date.toDateString() === now.toDateString()
  const tomorrow = new Date(now)
  tomorrow.setDate(now.getDate() + 1)
  const prefix = sameDay
    ? '今天'
    : date.toDateString() === tomorrow.toDateString()
      ? '明天'
      : `${date.getMonth() + 1}/${date.getDate()}`
  return `${prefix} ${formatClock(ms)}`
}

export function describeSchedule(schedule: AutomationSchedule): string {
  const days: Record<RunDays, string> = {
    everyday: '',
    weekdays: '工作日',
    weekends: '周末',
    custom: '指定日'
  }
  switch (schedule.kind) {
    case 'interval': {
      const minutes = schedule.intervalMinutes
      const every = minutes % 60 === 0 ? `每 ${minutes / 60} 小时` : `每 ${minutes} 分钟`
      const window = schedule.window ? ` · ${schedule.window.start}–${schedule.window.end}` : ''
      return `${days[schedule.days]}${every}${window}`
    }
    case 'daily':
      return `${days[schedule.days] || '每天'} ${schedule.time}`
    case 'weekly':
      return `每周${schedule.weekdays.map((day) => weekdayLabels[day]).join('、')} ${schedule.time}`
    case 'monthly':
      return `每月 ${schedule.dayOfMonth} 日 ${schedule.time}`
    case 'once':
      return schedule.at ? `仅一次 · ${formatDateTime(schedule.at)}` : '仅一次'
  }
}
