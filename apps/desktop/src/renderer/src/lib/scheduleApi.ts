// 日程与定时任务的 Business API 客户端，类型与 docs/openapi.json 中的 calendar / automations 一致。
const apiBase = 'http://127.0.0.1:8000/api/v1'

export interface CalendarEvent {
  id: string
  title: string
  groupId: string | null
  start: number
  end: number
  allDay: boolean
  notes: string
  createdAt: number
  updatedAt: number
}

export interface CalendarEventInput {
  title: string
  groupId: string | null
  start: number
  end: number
  allDay: boolean
  notes?: string
}

export interface CalendarGroup {
  id: string
  name: string
  color: string
  createdAt: number
}

export type ScheduleKind = 'interval' | 'daily' | 'weekly' | 'monthly' | 'once'
export type RunDays = 'everyday' | 'weekdays' | 'weekends' | 'custom'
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
  runCount: number
  running: boolean
  lastRunAt: number | null
  nextRunAt: number | null
  lastStatus: AutomationRunStatus | null
  createdAt: number
  updatedAt: number
}

export type AutomationPatch = Partial<
  Pick<Automation, 'title' | 'prompt' | 'enabled' | 'schedule' | 'maxRuns' | 'folderId'>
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

export const calendarApi = {
  listEvents: (start: number, end: number) =>
    request<{ items: CalendarEvent[] }>(`/calendar/events?start=${start}&end=${end}`).then(
      (data) => data.items
    ),
  createEvent: (input: CalendarEventInput) =>
    request<CalendarEvent>('/calendar/events', 'POST', input),
  updateEvent: (id: string, input: Partial<CalendarEventInput>) =>
    request<CalendarEvent>(`/calendar/events/${encodeURIComponent(id)}`, 'PATCH', input),
  deleteEvent: (id: string) =>
    request<{ ok: true }>(`/calendar/events/${encodeURIComponent(id)}`, 'DELETE'),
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
