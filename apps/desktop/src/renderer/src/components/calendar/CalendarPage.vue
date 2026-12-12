<script setup lang="ts">
import SystemSync from '../organizer/SystemSync.vue'
import RecurrenceFields from './RecurrenceFields.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { storeToRefs } from 'pinia'
import { ChevronLeft, ChevronRight, Plus, Repeat, Trash2, X } from '@lucide/vue'
import {
  calendarApi,
  formatClock,
  pad,
  type CalendarEvent,
  type CalendarGroup,
  type CalendarRecurrence,
  type EventScope
} from '../../lib/scheduleApi'
import {
  defaultReminder,
  describeRecurrence,
  reminderOptions,
  sameRecurrence
} from '../../lib/calendarRules'
import { useInterfaceStore } from '../../stores/interface'

const HOUR_HEIGHT = 52
const DAY_MS = 86_400_000
const weekNames = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
const swatches = ['#3b82f6', '#22c55e', '#f59e0b', '#ef4444', '#a855f7', '#14b8a6']

const ui = useInterfaceStore()
const { calendarView: view } = storeToRefs(ui)
const anchor = computed({
  get: () => startOfDay(new Date(ui.calendarAnchor ?? Date.now())),
  set: (date: Date) => {
    ui.calendarAnchor = date.getTime()
  }
})
const events = ref<CalendarEvent[]>([])
const groups = ref<CalendarGroup[]>([])
const error = ref('')
const now = ref(Date.now())
const scroller = ref<HTMLElement | null>(null)
let clock: ReturnType<typeof setInterval> | undefined
let loadNumber = 0

function startOfDay(date: Date): Date {
  const copy = new Date(date)
  copy.setHours(0, 0, 0, 0)
  return copy
}

function addDays(date: Date, days: number): Date {
  const copy = new Date(date)
  copy.setDate(copy.getDate() + days)
  return copy
}

const weekStart = computed(() => addDays(anchor.value, -anchor.value.getDay()))
const weekDays = computed(() => Array.from({ length: 7 }, (_, i) => addDays(weekStart.value, i)))
const monthStart = computed(() => new Date(anchor.value.getFullYear(), anchor.value.getMonth(), 1))
const monthCells = computed(() => {
  const first = addDays(monthStart.value, -monthStart.value.getDay())
  return Array.from({ length: 42 }, (_, i) => addDays(first, i))
})
const range = computed(() => {
  if (view.value === 'week') {
    return { start: weekStart.value.getTime(), end: addDays(weekStart.value, 7).getTime() }
  }
  const cells = monthCells.value
  return { start: cells[0].getTime(), end: addDays(cells[41], 1).getTime() }
})
const rangeLabel = computed(() => {
  if (view.value === 'month') {
    return `${anchor.value.getFullYear()} 年 ${anchor.value.getMonth() + 1} 月`
  }
  const first = weekDays.value[0]
  const last = weekDays.value[6]
  const head = `${first.getFullYear()} 年 ${first.getMonth() + 1} 月 ${first.getDate()} 日`
  return `${head} – ${last.getMonth() + 1} 月 ${last.getDate()} 日`
})
const groupById = computed(() => new Map(groups.value.map((group) => [group.id, group])))

// 重复日程的各次共用一个 id。
function keyOf(event: CalendarEvent): string {
  return `${event.id}:${event.start}`
}

function colorOf(event: CalendarEvent): string {
  return (event.groupId && groupById.value.get(event.groupId)?.color) || '#737373'
}

function sameDay(a: Date, b: Date): boolean {
  return a.toDateString() === b.toDateString()
}

function isToday(day: Date): boolean {
  return sameDay(day, new Date(now.value))
}

function overlapsDay(event: CalendarEvent, day: Date): boolean {
  const start = day.getTime()
  return event.start < start + DAY_MS && event.end > start
}

const allDayEvents = (day: Date): CalendarEvent[] =>
  events.value.filter((event) => event.allDay && overlapsDay(event, day))

interface PlacedEvent {
  event: CalendarEvent
  top: number
  height: number
  left: number
  width: number
}

// 同一天内重叠的日程按列并排，列宽按该簇的最大并发数均分。
function placedEvents(day: Date): PlacedEvent[] {
  const dayStart = day.getTime()
  const items = events.value
    .filter((event) => !event.allDay && overlapsDay(event, day))
    .map((event) => ({
      event,
      start: Math.max(event.start, dayStart),
      end: Math.min(event.end, dayStart + DAY_MS)
    }))
    .sort((a, b) => a.start - b.start || b.end - a.end)
  const placed: PlacedEvent[] = []
  let cluster: { item: (typeof items)[number]; lane: number }[] = []
  let clusterEnd = 0
  const flush = (): void => {
    const lanes = Math.max(1, ...cluster.map((entry) => entry.lane + 1))
    for (const { item, lane } of cluster) {
      placed.push({
        event: item.event,
        top: ((item.start - dayStart) / 3_600_000) * HOUR_HEIGHT,
        height: Math.max(20, ((item.end - item.start) / 3_600_000) * HOUR_HEIGHT - 2),
        left: lane / lanes,
        width: 1 / lanes
      })
    }
    cluster = []
  }
  for (const item of items) {
    if (cluster.length && item.start >= clusterEnd) flush()
    const busy = new Set(
      cluster.filter((entry) => entry.item.end > item.start).map((entry) => entry.lane)
    )
    let lane = 0
    while (busy.has(lane)) lane += 1
    cluster.push({ item, lane })
    clusterEnd = Math.max(clusterEnd, item.end)
  }
  if (cluster.length) flush()
  return placed
}

function monthEvents(day: Date): CalendarEvent[] {
  return events.value
    .filter((event) => overlapsDay(event, day))
    .sort((a, b) => Number(b.allDay) - Number(a.allDay) || a.start - b.start)
}

const nowTop = computed(() => {
  const date = new Date(now.value)
  return (date.getHours() + date.getMinutes() / 60) * HOUR_HEIGHT
})

async function load(): Promise<void> {
  const number = ++loadNumber
  const { start, end } = range.value
  try {
    const [items, groupItems] = await Promise.all([
      calendarApi.listEvents(start, end),
      calendarApi.listGroups()
    ])
    if (number !== loadNumber) return
    events.value = items
    groups.value = groupItems
    error.value = ''
  } catch (reason) {
    if (number === loadNumber) error.value = (reason as Error).message
  }
}

watch(range, () => void load())

const WORK_HOUR = 8
let openingHour = WORK_HOUR

// 从系统通知或提醒卡片打开时，定位到对应日期和时间。全天日程从零点开始，仍显示工作时段。
watch(
  () => ui.calendarTarget,
  (target) => {
    if (target === null) return
    ui.calendarTarget = null
    const date = new Date(target)
    anchor.value = startOfDay(date)
    openingHour = target === anchor.value.getTime() ? WORK_HOUR : Math.max(0, date.getHours() - 1)
    void nextTick(() => scrollToHour(openingHour))
  },
  { immediate: true }
)

function move(step: number): void {
  if (view.value === 'week') anchor.value = addDays(anchor.value, step * 7)
  else anchor.value = new Date(anchor.value.getFullYear(), anchor.value.getMonth() + step, 1)
}

function goToday(): void {
  anchor.value = startOfDay(new Date())
  void nextTick(() => scrollToHour(WORK_HOUR))
}

function scrollToHour(hour: number): void {
  if (scroller.value) scroller.value.scrollTop = hour * HOUR_HEIGHT - 12
}

// ---- 新建与编辑 ----

interface Draft {
  // 正在编辑的日程，新建时为空。
  source: CalendarEvent | null
  title: string
  groupId: string | null
  allDay: boolean
  start: string
  end: string
  notes: string
  recurrence: CalendarRecurrence | null
  reminder: number | null
}

const draft = ref<Draft | null>(null)
// 重复日程保存或删除前，先选择影响范围。
const choosing = ref<'save' | 'delete' | null>(null)
const saving = ref(false)
const dialogError = ref('')
const groupFormOpen = ref(false)
const groupName = ref('')
const groupColor = ref(swatches[0])
const titleInput = ref<HTMLInputElement | null>(null)
const eventDialog = ref<HTMLElement | null>(null)
useDialogFocus(
  eventDialog,
  computed(() => !!draft.value),
  closeDialog
)
const draftStart = computed(() => (draft.value ? fromInput(draft.value.start) : Number.NaN))
const ruleChanged = computed(
  () =>
    !!draft.value?.source && !sameRecurrence(draft.value.source.recurrence, draft.value.recurrence)
)
const scopes = computed(() => {
  const items: { value: EventScope; label: string }[] = [
    { value: 'this', label: '仅此次' },
    { value: 'future', label: '此次及以后' },
    { value: 'all', label: '整个系列' }
  ]
  // 重复规则属于整个系列，改动后不能只用于一次。
  return choosing.value === 'save' && ruleChanged.value ? items.slice(1) : items
})

// 新建时只选了开始当天，改日期后跟随到新的星期。
watch(draftStart, (start, previous) => {
  const value = draft.value
  if (!value || value.source || value.recurrence?.freq !== 'weekly') return
  if (!Number.isFinite(start) || !Number.isFinite(previous)) return
  const weekday = (ms: number): number => (new Date(ms).getDay() + 6) % 7
  if (value.recurrence.weekdays.join() === String(weekday(previous)))
    value.recurrence = { ...value.recurrence, weekdays: [weekday(start)] }
})

function toInput(ms: number, allDay: boolean): string {
  const date = new Date(ms)
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  return allDay ? day : `${day}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function fromInput(value: string): number {
  if (!value) return Number.NaN
  return value.length <= 10 ? new Date(`${value}T00:00`).getTime() : new Date(value).getTime()
}

function openCreate(start?: Date): void {
  const begin = start ? new Date(start) : new Date(now.value)
  if (!start) {
    begin.setMinutes(0, 0, 0)
    begin.setHours(begin.getHours() + 1)
  }
  const end = begin.getTime() + 3_600_000
  choosing.value = null
  draft.value = {
    source: null,
    title: '',
    groupId: null,
    allDay: false,
    start: toInput(begin.getTime(), false),
    end: toInput(end, false),
    notes: '',
    recurrence: null,
    reminder: defaultReminder(false)
  }
  dialogError.value = ''
  groupFormOpen.value = false
  void nextTick(() => titleInput.value?.focus())
}

function openEdit(event: CalendarEvent): void {
  choosing.value = null
  draft.value = {
    source: event,
    title: event.title,
    groupId: event.groupId,
    allDay: event.allDay,
    start: toInput(event.start, event.allDay),
    // 全天日程保存为次日零点结束，编辑时显示为最后一天。
    end: toInput(event.allDay ? event.end - DAY_MS : event.end, event.allDay),
    notes: event.notes,
    recurrence: event.recurrence,
    reminder: event.reminderMinutes
  }
  dialogError.value = ''
  groupFormOpen.value = false
}

function toggleAllDay(): void {
  if (!draft.value) return
  const value = draft.value
  const start = fromInput(value.start)
  const end = fromInput(value.end)
  value.allDay = !value.allDay
  if (value.reminder !== null) value.reminder = defaultReminder(value.allDay)
  if (value.allDay) {
    value.start = toInput(start, true)
    value.end = toInput(Math.max(start, end), true)
    return
  }
  // 从全天切回定时，默认放在开始当天 09:00–10:00。
  const morning = startOfDay(new Date(start)).getTime() + 9 * 3_600_000
  value.start = toInput(morning, false)
  value.end = toInput(morning + 3_600_000, false)
}

function closeDialog(): void {
  if (!saving.value) draft.value = null
}

async function saveDraft(scope?: EventScope): Promise<void> {
  const value = draft.value
  if (!value || saving.value) return
  dialogError.value = ''
  const title = value.title.trim()
  let start = fromInput(value.start)
  let end = fromInput(value.end)
  if (value.allDay) {
    start = startOfDay(new Date(start)).getTime()
    end = startOfDay(new Date(end)).getTime() + DAY_MS
  }
  if (!title) return void (dialogError.value = '请填写日程标题。')
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    return void (dialogError.value = '请选择完整的开始和结束时间。')
  }
  if (end <= start) return void (dialogError.value = '结束时间必须晚于开始时间。')
  const source = value.source
  if (source?.recurrence && !scope) return void (choosing.value = 'save')
  saving.value = true
  try {
    const input = {
      title,
      groupId: value.groupId,
      start,
      end,
      allDay: value.allDay,
      notes: value.notes,
      reminderMinutes: value.reminder,
      ...(!source || ruleChanged.value ? { recurrence: value.recurrence } : {})
    }
    if (source) await calendarApi.updateEvent(source, input, scope)
    else await calendarApi.createEvent(input)
    draft.value = null
    await load()
  } catch (reason) {
    dialogError.value = (reason as Error).message
  } finally {
    saving.value = false
  }
}

async function deleteDraft(scope?: EventScope): Promise<void> {
  const source = draft.value?.source
  if (!source || saving.value) return
  if (source.recurrence && !scope) return void (choosing.value = 'delete')
  saving.value = true
  try {
    await calendarApi.deleteEvent(source, scope)
    draft.value = null
    await load()
  } catch (reason) {
    dialogError.value = (reason as Error).message
  } finally {
    saving.value = false
  }
}

async function addGroup(): Promise<void> {
  const name = groupName.value.trim()
  if (!name) return
  try {
    const group = await calendarApi.createGroup(name, groupColor.value)
    groups.value = [...groups.value, group]
    if (draft.value) draft.value.groupId = group.id
    groupName.value = ''
    groupFormOpen.value = false
  } catch (reason) {
    dialogError.value = (reason as Error).message
  }
}

async function removeGroup(group: CalendarGroup): Promise<void> {
  try {
    await calendarApi.deleteGroup(group.id)
    if (draft.value?.groupId === group.id) draft.value.groupId = null
    await load()
  } catch (reason) {
    dialogError.value = (reason as Error).message
  }
}

function slotClick(day: Date, event: MouseEvent): void {
  const target = event.currentTarget as HTMLElement
  const offset = event.clientY - target.getBoundingClientRect().top
  const hour = Math.min(23, Math.max(0, Math.floor(offset / HOUR_HEIGHT)))
  const start = new Date(day)
  start.setHours(hour, 0, 0, 0)
  openCreate(start)
}

function monthCellClick(day: Date): void {
  const start = new Date(day)
  start.setHours(9, 0, 0, 0)
  openCreate(start)
}

function onNewEventRequest(): void {
  openCreate()
}

onMounted(() => {
  void load().then(() => nextTick(() => scrollToHour(openingHour)))
  clock = setInterval(() => {
    now.value = Date.now()
    // Agent 可能在后台改动日程。
    if (!draft.value) void load()
  }, 60_000)
  window.addEventListener('uikana:calendar-new', onNewEventRequest)
})

onBeforeUnmount(() => {
  if (clock) clearInterval(clock)
  window.removeEventListener('uikana:calendar-new', onNewEventRequest)
})
</script>

<template>
  <section class="calendar-page">
    <header class="page-bar" data-window-drag>
      <h1>日程</h1>
      <button type="button" class="new-event" @click="openCreate()">
        <Plus :size="15" /><span>新建日程</span>
        <span class="shortcut" aria-hidden="true"><kbd>⌘</kbd>+<kbd>N</kbd></span>
      </button>
    </header>
    <SystemSync kind="calendar" :groups="groups" @synced="load" />

    <div class="toolbar">
      <div class="segmented" role="tablist" aria-label="视图">
        <button
          type="button"
          role="tab"
          :aria-selected="view === 'week'"
          :class="{ active: view === 'week' }"
          @click="view = 'week'"
        >
          周
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="view === 'month'"
          :class="{ active: view === 'month' }"
          @click="view = 'month'"
        >
          月
        </button>
      </div>
      <button type="button" class="ghost" @click="goToday">今天</button>
      <div class="nav">
        <button type="button" class="icon" aria-label="上一页" @click="move(-1)">
          <ChevronLeft :size="16" />
        </button>
        <button type="button" class="icon" aria-label="下一页" @click="move(1)">
          <ChevronRight :size="16" />
        </button>
      </div>
      <span class="range-label">{{ rangeLabel }}</span>
      <p v-if="error" class="load-error" role="alert">{{ error }}</p>
    </div>

    <div v-if="view === 'week'" class="week">
      <div class="week-head">
        <div class="gutter" />
        <div
          v-for="day in weekDays"
          :key="day.getTime()"
          class="day-head"
          :class="{ today: isToday(day) }"
        >
          <span>{{ weekNames[day.getDay()] }}</span>
          <strong>{{ day.getDate() }}</strong>
        </div>
      </div>
      <div class="all-day-row">
        <div class="gutter">全天</div>
        <div v-for="day in weekDays" :key="day.getTime()" class="all-day-cell">
          <button
            v-for="event in allDayEvents(day)"
            :key="keyOf(event)"
            type="button"
            class="chip"
            :style="{ '--event-color': colorOf(event) }"
            @click="openEdit(event)"
          >
            {{ event.title }}
          </button>
        </div>
      </div>
      <div ref="scroller" class="week-body">
        <div class="hours">
          <div
            v-for="hour in 24"
            :key="hour"
            class="hour-label"
            :style="{ height: HOUR_HEIGHT + 'px' }"
          >
            <span v-if="hour > 1">{{ pad(hour - 1) }}:00</span>
          </div>
        </div>
        <div
          v-for="day in weekDays"
          :key="day.getTime()"
          class="day-column"
          :style="{ height: HOUR_HEIGHT * 24 + 'px' }"
          @click.self="slotClick(day, $event)"
        >
          <div
            v-for="hour in 24"
            :key="hour"
            class="hour-line"
            :style="{ top: (hour - 1) * HOUR_HEIGHT + 'px' }"
          />
          <div v-if="isToday(day)" class="now-line" :style="{ top: nowTop + 'px' }" />
          <button
            v-for="item in placedEvents(day)"
            :key="keyOf(item.event)"
            type="button"
            class="event"
            :style="{
              top: item.top + 'px',
              height: item.height + 'px',
              left: `calc(${item.left * 100}% + 2px)`,
              width: `calc(${item.width * 100}% - 4px)`,
              '--event-color': colorOf(item.event)
            }"
            @click="openEdit(item.event)"
          >
            <strong
              ><Repeat v-if="item.event.recurrence" :size="10" class="repeats" />{{
                item.event.title
              }}</strong
            >
            <span>{{ formatClock(item.event.start) }} – {{ formatClock(item.event.end) }}</span>
          </button>
        </div>
      </div>
    </div>

    <div v-else class="month">
      <div class="month-head">
        <span v-for="name in weekNames" :key="name">{{ name }}</span>
      </div>
      <div class="month-grid">
        <div
          v-for="day in monthCells"
          :key="day.getTime()"
          class="month-cell"
          :class="{ outside: day.getMonth() !== anchor.getMonth(), today: isToday(day) }"
          @click.self="monthCellClick(day)"
        >
          <span class="date" @click="monthCellClick(day)">{{ day.getDate() }}</span>
          <button
            v-for="event in monthEvents(day).slice(0, 3)"
            :key="keyOf(event)"
            type="button"
            class="month-event"
            :style="{ '--event-color': colorOf(event) }"
            @click="openEdit(event)"
          >
            <i />
            <span v-if="!event.allDay" class="time">{{ formatClock(event.start) }}</span>
            <span class="title">{{ event.title }}</span>
          </button>
          <small v-if="monthEvents(day).length > 3"
            >还有 {{ monthEvents(day).length - 3 }} 项</small
          >
        </div>
      </div>
    </div>

    <div v-if="draft" class="dialog-backdrop" @click.self="closeDialog">
      <form
        ref="eventDialog"
        class="event-dialog"
        role="dialog"
        aria-modal="true"
        :aria-label="draft.source ? '编辑日程' : '新建日程'"
        @submit.prevent="saveDraft()"
      >
        <div class="dialog-title-row">
          <input
            ref="titleInput"
            v-model="draft.title"
            class="title-input"
            placeholder="新建日程"
            maxlength="200"
          />
          <label class="group-select">
            <i
              :style="{
                background: (draft.groupId && groupById.get(draft.groupId)?.color) || '#d4d4d4'
              }"
            />
            <select v-model="draft.groupId" aria-label="分组">
              <option :value="null">未分组</option>
              <option v-for="group in groups" :key="group.id" :value="group.id">
                {{ group.name }}
              </option>
            </select>
          </label>
          <button
            type="button"
            class="icon"
            :aria-expanded="groupFormOpen"
            aria-label="管理分组"
            title="管理分组"
            @click="groupFormOpen = !groupFormOpen"
          >
            <Plus :size="16" />
          </button>
        </div>

        <div v-if="groupFormOpen" class="group-form">
          <div class="group-new">
            <input
              v-model="groupName"
              placeholder="分组名称"
              maxlength="60"
              @keydown.enter.prevent="addGroup"
            />
            <button
              v-for="color in swatches"
              :key="color"
              type="button"
              class="swatch"
              :class="{ active: groupColor === color }"
              :style="{ background: color }"
              :aria-label="`颜色 ${color}`"
              @click="groupColor = color"
            />
            <button type="button" class="ghost" :disabled="!groupName.trim()" @click="addGroup">
              添加
            </button>
          </div>
          <ul v-if="groups.length">
            <li v-for="group in groups" :key="group.id">
              <i :style="{ background: group.color }" />{{ group.name }}
              <button
                type="button"
                class="icon"
                :aria-label="`删除分组 ${group.name}`"
                @click="removeGroup(group)"
              >
                <X :size="13" />
              </button>
            </li>
          </ul>
        </div>

        <div class="time-block">
          <div class="time-head">
            <span>时间</span>
            <label class="all-day"
              ><input type="checkbox" :checked="draft.allDay" @change="toggleAllDay" />全天</label
            >
          </div>
          <div class="time-fields">
            <label>
              <span>开始</span>
              <input v-model="draft.start" :type="draft.allDay ? 'date' : 'datetime-local'" />
            </label>
            <label>
              <span>结束</span>
              <input v-model="draft.end" :type="draft.allDay ? 'date' : 'datetime-local'" />
            </label>
          </div>
        </div>

        <div class="time-block">
          <RecurrenceFields v-model="draft.recurrence" :start="draftStart" />
          <small v-if="draft.recurrence" class="rule">{{
            describeRecurrence(draft.recurrence)
          }}</small>
          <label class="reminder">
            <span>提醒</span>
            <select v-model="draft.reminder">
              <option
                v-for="option in reminderOptions(draft.allDay, draft.reminder)"
                :key="String(option.value)"
                :value="option.value"
              >
                {{ option.label }}
              </option>
            </select>
          </label>
        </div>

        <textarea
          v-if="draft.source"
          v-model="draft.notes"
          class="notes"
          rows="3"
          placeholder="备注"
          maxlength="20000"
        />

        <p v-if="dialogError" class="dialog-error" role="alert">{{ dialogError }}</p>

        <footer v-if="choosing" class="scope" role="group" aria-label="影响范围">
          <span>{{ choosing === 'delete' ? '删除哪些日程？' : '修改哪些日程？' }}</span>
          <div class="actions">
            <button type="button" class="ghost" :disabled="saving" @click="choosing = null">
              返回
            </button>
            <button
              v-for="scope in scopes"
              :key="scope.value"
              type="button"
              :class="choosing === 'delete' ? 'danger-ghost' : 'ghost'"
              :disabled="saving"
              @click="choosing === 'delete' ? deleteDraft(scope.value) : saveDraft(scope.value)"
            >
              {{ scope.label }}
            </button>
          </div>
        </footer>
        <footer v-else>
          <button
            v-if="draft.source"
            type="button"
            class="danger-ghost"
            :disabled="saving"
            @click="deleteDraft()"
          >
            <Trash2 :size="14" />删除
          </button>
          <span v-else class="hint">更多信息可在创建后补充</span>
          <div class="actions">
            <button type="button" class="ghost" @click="closeDialog">取消</button>
            <button type="submit" class="primary" :disabled="saving || !draft.title.trim()">
              {{ draft.source ? '保存' : '创建' }}
            </button>
          </div>
        </footer>
      </form>
    </div>
  </section>
</template>

<style scoped>
.calendar-page {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  background: var(--ui-bg);
  color: var(--ui-text);
}
.page-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 52px;
  padding: 0 20px 0 28px;
  flex: 0 0 auto;
}
.page-bar h1 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.new-event {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: var(--ui-text);
  color: var(--ui-bg);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}
.new-event .shortcut {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-left: 4px;
  font-size: 10px;
  opacity: 0.6;
}
.new-event kbd {
  display: inline-grid;
  min-width: 16px;
  height: 16px;
  place-items: center;
  border: 0.5px solid currentColor;
  border-radius: 4px;
  font: inherit;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 20px 12px 28px;
  border-bottom: 1px solid var(--ui-border);
  flex: 0 0 auto;
}
.toolbar .ghost {
  flex: none;
  white-space: nowrap;
}
.segmented {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
}
.segmented button {
  height: 28px;
  padding: 0 12px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
  cursor: pointer;
}
.segmented button.active {
  background: rgba(var(--ui-text-rgb), 0.08);
  color: var(--ui-text);
}
.ghost,
.icon,
.danger-ghost {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  font-size: 13px;
  cursor: pointer;
}
.icon {
  width: 30px;
  padding: 0;
  border-color: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
}
.icon:hover,
.ghost:hover:enabled {
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-text);
}
.ghost:disabled {
  opacity: 0.4;
  cursor: default;
}
.nav {
  display: inline-flex;
}
.range-label {
  margin-left: 4px;
  font-size: 14px;
  font-weight: 500;
}
.load-error {
  margin: 0 0 0 auto;
  color: var(--ui-danger);
  font-size: 12px;
}

/* ---- 周视图 ---- */
.week {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
}
.week-head,
.all-day-row {
  display: grid;
  grid-template-columns: 64px repeat(7, minmax(0, 1fr));
  border-bottom: 1px solid var(--ui-border);
  flex: 0 0 auto;
}
.gutter {
  border-right: 1px solid var(--ui-border);
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 12px;
  text-align: right;
  padding: 8px 10px 0 0;
}
.day-head {
  display: grid;
  justify-items: center;
  gap: 4px;
  padding: 10px 0 12px;
  border-right: 1px solid var(--ui-border);
  font-size: 12px;
  color: rgba(var(--ui-text-rgb), 0.75);
}
.day-head strong {
  display: grid;
  min-width: 26px;
  height: 26px;
  place-items: center;
  border-radius: 999px;
  font-size: 14px;
  font-weight: 500;
  color: var(--ui-text);
}
.day-head.today strong {
  background: var(--ui-text);
  color: var(--ui-bg);
}
.all-day-row {
  min-height: 40px;
}
.all-day-cell {
  display: grid;
  align-content: start;
  gap: 2px;
  padding: 4px;
  border-right: 1px solid var(--ui-border);
}
.chip {
  overflow: hidden;
  padding: 2px 6px;
  border: 0;
  border-left: 3px solid var(--event-color);
  border-radius: 4px;
  background: color-mix(in srgb, var(--event-color) 22%, transparent);
  color: var(--ui-text);
  font-size: 12px;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}
.week-body {
  display: grid;
  grid-template-columns: 64px repeat(7, minmax(0, 1fr));
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.hours {
  border-right: 1px solid var(--ui-border);
}
.hour-label {
  position: relative;
}
.hour-label span {
  position: absolute;
  top: -8px;
  right: 10px;
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.day-column {
  position: relative;
  border-right: 1px solid var(--ui-border);
  cursor: cell;
}
.hour-line {
  position: absolute;
  right: 0;
  left: 0;
  border-top: 1px solid rgba(var(--ui-text-rgb), 0.05);
  pointer-events: none;
}
.now-line {
  position: absolute;
  right: 0;
  left: 0;
  z-index: 2;
  border-top: 2px solid var(--ui-danger);
  pointer-events: none;
}
.now-line::before {
  position: absolute;
  top: -5px;
  left: -4px;
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: var(--ui-danger);
  content: '';
}
.event {
  position: absolute;
  z-index: 1;
  display: flex;
  overflow: hidden;
  flex-direction: column;
  gap: 1px;
  padding: 3px 6px;
  border: 0;
  border-left: 3px solid var(--event-color);
  border-radius: 4px;
  background: color-mix(in srgb, var(--event-color) 24%, var(--ui-bg));
  color: var(--ui-text);
  font-size: 12px;
  line-height: 16px;
  text-align: left;
  cursor: pointer;
}
/* 高度不足时先保留标题。 */
.event strong {
  flex: 0 0 auto;
  overflow: hidden;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.event span {
  color: rgba(var(--ui-text-rgb), 0.65);
  font-size: 11px;
}

.repeats {
  margin-right: 3px;
  vertical-align: -1px;
}

/* ---- 月视图 ---- */
.month {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
}
.month-head {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  border-bottom: 1px solid var(--ui-border);
}
.month-head span {
  padding: 10px 0;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 12px;
  text-align: center;
}
.month-grid {
  display: grid;
  flex: 1;
  min-height: 0;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  grid-template-rows: repeat(6, minmax(0, 1fr));
}
.month-cell {
  display: flex;
  min-height: 0;
  overflow: hidden;
  flex-direction: column;
  gap: 2px;
  padding: 6px;
  border-right: 1px solid var(--ui-border);
  border-bottom: 1px solid var(--ui-border);
  cursor: cell;
}
.month-cell.outside {
  color: rgba(var(--ui-text-rgb), 0.35);
}
.month-cell .date {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border-radius: 999px;
  font-size: 13px;
}
.month-cell.today .date {
  background: var(--ui-text);
  color: var(--ui-bg);
}
.month-event {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  padding: 1px 4px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.month-event:hover {
  background: rgba(var(--ui-text-rgb), 0.06);
}
.month-event i {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 999px;
  background: var(--event-color);
}
.month-event .time {
  color: rgba(var(--ui-text-rgb), 0.55);
  font-variant-numeric: tabular-nums;
}
.month-event .title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.month-cell small {
  padding-left: 4px;
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 11px;
}

/* ---- 弹窗 ---- */
.dialog-backdrop {
  position: fixed;
  inset: 0;
  z-index: 40;
  display: grid;
  place-items: center;
  background: rgba(0, 0, 0, 0.35);
}
.event-dialog {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  width: min(440px, calc(100vw - 32px));
  max-height: calc(100vh - 32px);
  padding: 16px;
  overflow-y: auto;
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-elevated, var(--ui-surface));
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.35);
}
.dialog-title-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 132px 30px;
  gap: 8px;
}
.title-input,
.group-select,
.time-fields input,
.notes,
.group-new input {
  border: 1px solid transparent;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.05);
  color: var(--ui-text);
  font: inherit;
  font-size: 14px;
  outline: none;
}
.title-input {
  min-width: 0;
  height: 36px;
  padding: 0 10px;
  font-size: 15px;
}
.title-input:focus,
.time-fields input:focus,
.notes:focus,
.group-new input:focus {
  border-color: rgba(var(--ui-text-rgb), 0.25);
}
.group-select {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 8px;
}
.group-select i,
.group-form li i {
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
  border-radius: 999px;
}
.group-select select {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  outline: none;
}
.dialog-title-row .icon {
  height: 36px;
}
.group-form {
  display: grid;
  gap: 8px;
  padding: 10px;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.03);
}
.group-new {
  display: flex;
  align-items: center;
  gap: 6px;
}
.group-new input {
  flex: 1;
  min-width: 0;
  height: 30px;
  padding: 0 8px;
  font-size: 13px;
}
.swatch {
  width: 18px;
  height: 18px;
  padding: 0;
  border: 2px solid transparent;
  border-radius: 999px;
  cursor: pointer;
}
.swatch.active {
  border-color: var(--ui-text);
}
.group-form ul {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.group-form li {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding-left: 8px;
  border: 1px solid var(--ui-border);
  border-radius: 999px;
  font-size: 12px;
}
.group-form li .icon {
  width: 22px;
  height: 22px;
}
.time-block {
  display: grid;
  gap: 8px;
}
.time-head {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
}
.all-day {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: rgba(var(--ui-text-rgb), 0.75);
  cursor: pointer;
}
.time-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.time-fields label {
  display: grid;
  gap: 6px;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 12px;
}
.time-fields input {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 36px;
  padding: 0 8px;
  color-scheme: light dark;
}
.notes {
  padding: 8px 10px;
  resize: vertical;
}
.dialog-error {
  margin: 0;
  color: var(--ui-danger);
  font-size: 12px;
}
.reminder {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr);
  align-items: center;
  font-size: 13px;
}
.reminder span {
  color: rgba(var(--ui-text-rgb), 0.6);
}
.reminder select {
  height: 32px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.05);
  color: var(--ui-text);
  font: inherit;
  outline: none;
  color-scheme: light dark;
}
.reminder option {
  background: var(--ui-surface);
}
.rule {
  padding-left: 44px;
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 12px;
}
.scope > span {
  font-size: 13px;
}
.event-dialog footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.hint {
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 12px;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  margin-inline-start: auto;
  gap: 8px;
}
.actions .ghost {
  border-color: transparent;
}
.primary {
  height: 32px;
  padding: 0 14px;
  border: 0;
  border-radius: 6px;
  background: var(--ui-text);
  color: var(--ui-bg);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}
.primary:disabled {
  opacity: 0.45;
  cursor: default;
}
.danger-ghost {
  border-color: transparent;
  color: var(--ui-danger);
}
@media (max-width: 440px) {
  .toolbar {
    padding-inline: 12px;
  }
  .range-label {
    flex-basis: 100%;
  }
  .time-fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
