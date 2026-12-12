<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { AlarmClock, Check } from '@lucide/vue'
import {
  calendarApi,
  formatClock,
  formatDateTime,
  type CalendarReminder
} from '../../lib/scheduleApi'
import { useInterfaceStore } from '../../stores/interface'
import SwipeNotice from './SwipeNotice.vue'

const POLL_MS = 10_000
const NOTICE_MS = 9_000
const ACKNOWLEDGED_MS = 420
const VISIBLE = 3
const snoozeOptions = [5, 10, 30, 60]
const ui = useInterfaceStore()
const reminders = ref<CalendarReminder[]>([])
const checkingCalendar = computed(() => ui.activePage === 'calendar')
const dismissedToasts = reactive(new Set<string>())
const settling = reactive(new Set<string>())
const acknowledged = reactive(new Map<string, { item: CalendarReminder; index: number }>())
const acknowledgementTimers = new Map<string, ReturnType<typeof setTimeout>>()
const toastEntries = computed(() =>
  reminders.value.filter((item) => !dismissedToasts.has(reminderKey(item)))
)
const entries = computed(() => {
  const source = checkingCalendar.value ? reminders.value : toastEntries.value
  const rows = source.filter((item) => !acknowledged.has(reminderKey(item)))
  for (const { item, index } of acknowledged.values()) rows.splice(index, 0, item)
  return rows
})
const visible = computed(() => entries.value.slice(0, VISIBLE))
const hidden = computed(() => entries.value.length - visible.value.length)
const pendingInCalendar = computed(() => reminders.value.length - toastEntries.value.length)
let timer: ReturnType<typeof setInterval> | undefined
let revision = 0
let disposed = false

function reminderKey(item: CalendarReminder): string {
  return `${item.eventId}:${item.start}`
}

watch(reminders, (items) => {
  const keys = new Set(items.map(reminderKey))
  for (const key of dismissedToasts) if (!keys.has(key)) dismissedToasts.delete(key)
})

function openPendingReminders(): void {
  const reminder = reminders.value.find((item) => dismissedToasts.has(reminderKey(item)))
  if (reminder) ui.openCalendar(reminder.start)
}

async function refresh(): Promise<void> {
  if (settling.size || disposed) return
  const current = ++revision
  try {
    const items = await calendarApi.listReminders()
    if (current === revision) reminders.value = items
  } catch {
    /* 服务短暂不可用时保留已显示的提醒，下一轮再读。 */
  }
}

async function settle(reminder: CalendarReminder, snooze: number | null): Promise<void> {
  const key = reminderKey(reminder)
  if (settling.has(key) || acknowledged.has(key)) return
  const index = entries.value.findIndex((item) => reminderKey(item) === key)
  settling.add(key)
  revision += 1
  try {
    await calendarApi.settleReminder(reminder, snooze)
    if (disposed) return
    if (snooze === null) {
      acknowledged.set(key, { item: reminder, index: Math.max(0, index) })
      acknowledgementTimers.set(
        key,
        setTimeout(() => {
          acknowledged.delete(key)
          acknowledgementTimers.delete(key)
        }, ACKNOWLEDGED_MS)
      )
    }
    reminders.value = reminders.value.filter((item) => reminderKey(item) !== key)
  } catch (error) {
    if (!disposed) ui.notify((error as Error).message, 'error')
  } finally {
    settling.delete(key)
    if (!disposed && !settling.size) void refresh()
  }
}

function snooze(reminder: CalendarReminder, event: Event): void {
  const select = event.target as HTMLSelectElement
  const minutes = Number(select.value)
  select.value = ''
  if (minutes) void settle(reminder, minutes)
}

function describe(reminder: CalendarReminder): string {
  if (reminder.allDay) return `${formatDateTime(reminder.start).split(' ')[0]} 全天`
  return `${formatDateTime(reminder.start)} – ${formatClock(reminder.end)}`
}

const onFocus = (): void => void refresh()

onMounted(() => {
  void refresh()
  timer = setInterval(() => void refresh(), POLL_MS)
  window.addEventListener('focus', onFocus)
})
onBeforeUnmount(() => {
  disposed = true
  revision += 1
  clearInterval(timer)
  for (const expiry of acknowledgementTimers.values()) clearTimeout(expiry)
  acknowledgementTimers.clear()
  window.removeEventListener('focus', onFocus)
})
</script>

<template>
  <section v-if="entries.length || pendingInCalendar" class="reminder-rail" aria-label="日程提醒">
    <SwipeNotice
      v-for="item in visible"
      :key="`${reminderKey(item)}:${checkingCalendar}`"
      :duration="checkingCalendar ? 0 : NOTICE_MS"
      :busy="settling.has(reminderKey(item)) || acknowledged.has(reminderKey(item))"
      :class="{ acknowledged: acknowledged.has(reminderKey(item)) }"
      @dismiss="dismissedToasts.add(reminderKey(item))"
    >
      <button
        type="button"
        role="checkbox"
        class="reminder-check"
        :aria-label="`${acknowledged.has(reminderKey(item)) ? '已查看' : '确认已查看'} ${item.title}`"
        :aria-checked="acknowledged.has(reminderKey(item))"
        :aria-disabled="settling.has(reminderKey(item)) || acknowledged.has(reminderKey(item))"
        title="标记为已查看"
        data-notice-action
        @click="settle(item, null)"
      >
        <Check :size="14" aria-hidden="true" />
      </button>
      <button
        type="button"
        class="body"
        :title="`${item.title}\n在日历中查看`"
        @click="ui.openCalendar(item.start)"
      >
        <strong>{{ item.title }}</strong>
        <span>{{ describe(item) }}</span>
      </button>
      <div class="snooze" data-notice-action>
        <select
          data-notice-action
          :aria-label="`稍后提醒 ${item.title}`"
          :disabled="settling.has(reminderKey(item)) || acknowledged.has(reminderKey(item))"
          @change="snooze(item, $event)"
        >
          <option value="">稍后提醒</option>
          <option v-for="minutes in snoozeOptions" :key="minutes" :value="minutes">
            {{ minutes === 60 ? '1 小时后' : `${minutes} 分钟后` }}
          </option>
        </select>
        <span role="status">
          <template v-if="acknowledged.has(reminderKey(item))">已查看</template>
          <template v-else-if="settling.has(reminderKey(item))">处理中…</template>
        </span>
      </div>
    </SwipeNotice>
    <small v-if="hidden">另有 {{ hidden }} 条提醒</small>
    <button
      v-if="!checkingCalendar && pendingInCalendar"
      type="button"
      class="reminder-summary"
      @click="openPendingReminders"
    >
      <AlarmClock :size="14" />
      {{ pendingInCalendar }} 条待处理的日程提醒
    </button>
  </section>
</template>

<style scoped>
.reminder-rail {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  gap: 7px;
  pointer-events: auto;
}
article {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  padding: 6px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated);
  box-shadow: var(--ui-shadow);
  color: var(--ui-text);
}
button,
select {
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
}
button:focus-visible,
select:focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 1px;
}
.body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  flex: 1 1 120px;
  min-width: 0;
  min-height: 44px;
  align-content: center;
  gap: 2px;
  padding: 0;
  text-align: left;
  overflow-wrap: anywhere;
}
.body strong {
  display: -webkit-box;
  overflow: hidden;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.acknowledged .body strong {
  color: var(--ui-muted);
  text-decoration: line-through;
}
.body span,
small {
  color: var(--ui-muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.snooze {
  display: grid;
  width: 88px;
  min-height: 44px;
  margin-left: auto;
  font-size: 12px;
}
.snooze > * {
  grid-area: 1 / 1;
}
.snooze span {
  place-self: center;
  font-weight: 600;
  pointer-events: none;
}
.snooze select {
  width: 100%;
  min-height: 44px;
}
.snooze select:disabled {
  visibility: hidden;
}
select:hover:not(:disabled) {
  background: var(--ui-hover);
}
option {
  background: var(--ui-surface);
}
.reminder-check {
  position: relative;
  display: grid;
  width: 44px;
  height: 44px;
  flex: none;
  place-items: center;
  padding: 0;
}
.reminder-check::before {
  position: absolute;
  inset: 0;
  width: 19px;
  height: 19px;
  margin: auto;
  border: 1px solid var(--ui-muted);
  border-radius: inherit;
  content: '';
}
.reminder-check svg {
  position: relative;
  color: var(--ui-bg);
  stroke-dasharray: 24;
  stroke-dashoffset: 24;
  transition: stroke-dashoffset 105ms 55ms cubic-bezier(0.23, 1, 0.32, 1);
}
.reminder-check:hover:not([aria-disabled='true']) {
  background: var(--ui-hover);
}
.acknowledged .reminder-check::before {
  border-color: var(--ui-success);
  background: var(--ui-success);
}
.acknowledged .reminder-check svg {
  stroke-dashoffset: 0;
}
@media (prefers-reduced-motion: reduce) {
  .reminder-check svg {
    transition: none;
  }
}
small {
  justify-self: end;
  padding: 3px 8px;
  border-radius: 6px;
  background: var(--ui-elevated);
}
.reminder-summary {
  display: inline-flex;
  min-height: 44px;
  align-items: center;
  justify-self: end;
  gap: 6px;
  padding: 5px 8px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated);
  color: var(--ui-muted);
  font-size: 12px;
}
.reminder-summary:hover {
  color: var(--ui-text);
}
@media (max-height: 520px) {
  .reminder-rail {
    max-height: calc(100dvh - var(--window-titlebar-inset, 0px) - 32px);
    overflow-y: auto;
    overscroll-behavior: contain;
  }
}
</style>
