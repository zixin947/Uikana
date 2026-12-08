// 重复规则与提醒时间的界面文案和默认值，weekday 以 0 表示周一。
import type { CalendarRecurrence } from './scheduleApi'

const weekdays = ['一', '二', '三', '四', '五', '六', '日']
const units: Record<CalendarRecurrence['freq'], [string, string]> = {
  daily: ['每天', '天'],
  weekly: ['每周', '周'],
  monthly: ['每月', '个月'],
  yearly: ['每年', '年']
}

export function intervalUnit(freq: CalendarRecurrence['freq']): string {
  return units[freq][1]
}

export function newRecurrence(
  freq: CalendarRecurrence['freq'],
  weekday: number
): CalendarRecurrence {
  return {
    freq,
    interval: 1,
    weekdays: freq === 'weekly' ? [weekday] : [],
    until: null,
    count: null
  }
}

export function sameRecurrence(
  a: CalendarRecurrence | null,
  b: CalendarRecurrence | null
): boolean {
  if (!a || !b) return a === b
  return (
    a.freq === b.freq &&
    a.interval === b.interval &&
    a.until === b.until &&
    a.count === b.count &&
    a.weekdays.join() === b.weekdays.join()
  )
}

export function describeRecurrence(rule: CalendarRecurrence): string {
  const [every, unit] = units[rule.freq]
  let text = rule.interval === 1 ? every : `每 ${rule.interval} ${unit}`
  if (rule.freq === 'weekly' && rule.weekdays.length) {
    const days = rule.weekdays.map((day) => weekdays[day]).join('、')
    text += rule.interval === 1 ? days : `的周${days}`
  }
  if (rule.count) text += `，共 ${rule.count} 次`
  if (rule.until !== null) {
    const date = new Date(rule.until)
    text += `，到 ${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`
  }
  return text
}

export interface ReminderOption {
  value: number | null
  label: string
}

const MORNING = -9 * 60
const DAY = 24 * 60
const timedReminders = [0, 5, 10, 15, 30, 60, DAY]
// 全天日程从零点开始，提醒放在上午 9 点。
const allDayReminders = [MORNING, MORNING + DAY, MORNING + 7 * DAY]

export function defaultReminder(allDay: boolean): number {
  return allDay ? MORNING : 0
}

function timedLabel(minutes: number): string {
  if (minutes === 0) return '开始时'
  if (minutes < 0) return `开始后 ${-minutes} 分钟`
  if (minutes % DAY === 0) return `提前 ${minutes / DAY} 天`
  if (minutes % 60 === 0) return `提前 ${minutes / 60} 小时`
  return `提前 ${minutes} 分钟`
}

function allDayLabel(minutes: number): string {
  const days = Math.ceil(minutes / DAY)
  const clock = days * DAY - minutes
  const time = `${Math.floor(clock / 60)}:${String(clock % 60).padStart(2, '0')}`
  return days <= 0 ? `当天 ${time}` : `提前 ${days} 天 ${time}`
}

// 已保存的值可能不在预设里，例如由 Agent 设置，此时把它补进选项。
export function reminderOptions(allDay: boolean, current: number | null): ReminderOption[] {
  const values = allDay ? [...allDayReminders] : [...timedReminders]
  if (current !== null && !values.includes(current)) {
    values.push(current)
    values.sort((a, b) => a - b)
  }
  return [
    { value: null, label: '不提醒' },
    ...values.map((value) => ({
      value,
      label: allDay ? allDayLabel(value) : timedLabel(value)
    }))
  ]
}
