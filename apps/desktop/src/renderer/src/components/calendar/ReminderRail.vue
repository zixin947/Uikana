<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { AlarmClock, X } from '@lucide/vue'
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
const VISIBLE = 3
const snoozeOptions = [5, 10, 30, 60]
const ui = useInterfaceStore()
const reminders = ref<CalendarReminder[]>([])
const checkingCalendar = computed(() => ui.activePage === 'calendar')
const dismissedToasts = reactive(new Set<string>())
const toastEntries = computed(() =>
  reminders.value.filter((item) => !dismissedToasts.has(reminderKey(item)))
)
const entries = computed(() => (checkingCalendar.value ? reminders.value : toastEntries.value))
const visible = computed(() => entries.value.slice(0, VISIBLE))
const hidden = computed(() => entries.value.length - visible.value.length)
const pendingInCalendar = computed(() => reminders.value.length - toastEntries.value.length)
let timer: ReturnType<typeof setInterval> | undefined
let revision = 0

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
  const current = ++revision
  try {
    const items = await calendarApi.listReminders()
    if (current === revision) reminders.value = items
  } catch {
    /* 服务短暂不可用时保留已显示的提醒，下一轮再读。 */
  }
}

async function settle(reminder: CalendarReminder, snooze: number | null): Promise<void> {
  const current = ++revision
  try {
    const items = await calendarApi.settleReminder(reminder, snooze)
    if (current === revision) reminders.value = items
  } catch (error) {
    ui.notify((error as Error).message, 'error')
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
  revision += 1
  clearInterval(timer)
  window.removeEventListener('focus', onFocus)
})
</script>

<template>
  <section v-if="reminders.length" class="reminder-rail" aria-label="日程提醒">
    <SwipeNotice
      v-for="item in visible"
      :key="`${reminderKey(item)}:${checkingCalendar}`"
      :duration="checkingCalendar ? 0 : NOTICE_MS"
      @dismiss="dismissedToasts.add(reminderKey(item))"
    >
      <AlarmClock :size="16" />
      <button type="button" class="body" title="在日历中查看" @click="ui.openCalendar(item.start)">
        <strong>{{ item.title }}</strong>
        <span>{{ describe(item) }}</span>
      </button>
      <select aria-label="稍后提醒" data-notice-action @change="snooze(item, $event)">
        <option value="">稍后提醒</option>
        <option v-for="minutes in snoozeOptions" :key="minutes" :value="minutes">
          {{ minutes === 60 ? '1 小时后' : `${minutes} 分钟后` }}
        </option>
      </select>
      <button
        type="button"
        class="close"
        :aria-label="`知道了：${item.title}`"
        title="知道了"
        data-notice-action
        @click="settle(item, null)"
      >
        <X :size="14" />
      </button>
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
  gap: 7px;
  pointer-events: auto;
}
article {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 8px 10px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated);
  box-shadow: var(--ui-shadow);
  color: var(--ui-text);
}
article > svg {
  flex: none;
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
.body {
  display: grid;
  flex: 1;
  min-width: 0;
  padding: 0;
  text-align: left;
}
.body strong {
  overflow: hidden;
  font-size: 13px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.body span,
small {
  color: var(--ui-muted);
  font-size: 12px;
}
select {
  width: 84px;
  height: 26px;
  font-size: 12px;
}
select:hover,
.close:hover {
  background: var(--ui-hover);
}
option {
  background: var(--ui-surface);
}
.close {
  display: grid;
  width: 24px;
  height: 24px;
  flex: none;
  place-items: center;
}
small {
  justify-self: end;
}
.reminder-summary {
  display: inline-flex;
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
</style>
