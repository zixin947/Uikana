<script setup lang="ts">
import { computed } from 'vue'
import { intervalUnit, newRecurrence } from '../../lib/calendarRules'
import { pad, weekdayLabels, type CalendarRecurrence } from '../../lib/scheduleApi'

const DAY_MS = 86_400_000
const DEFAULT_COUNT = 10
const props = defineProps<{ start: number }>()
const rule = defineModel<CalendarRecurrence | null>({ required: true })

const options: { value: CalendarRecurrence['freq']; label: string }[] = [
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
  { value: 'monthly', label: '每月' },
  { value: 'yearly', label: '每年' }
]
const weekday = computed(() => {
  const start = Number.isFinite(props.start) ? props.start : Date.now()
  return (new Date(start).getDay() + 6) % 7
})
const limit = computed(() => {
  if (!rule.value) return 'never'
  if (rule.value.count !== null) return 'count'
  return rule.value.until === null ? 'never' : 'until'
})
const untilInput = computed(() => {
  const until = rule.value?.until
  if (until === null || until === undefined) return ''
  const date = new Date(until)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
})

function patch(fields: Partial<CalendarRecurrence>): void {
  if (rule.value) rule.value = { ...rule.value, ...fields }
}

function setFrequency(value: string): void {
  rule.value = value ? newRecurrence(value as CalendarRecurrence['freq'], weekday.value) : null
}

function setInterval(value: string): void {
  const parsed = Math.floor(Number(value))
  patch({ interval: Number.isFinite(parsed) ? Math.min(99, Math.max(1, parsed)) : 1 })
}

function toggleDay(day: number): void {
  if (!rule.value) return
  const days = rule.value.weekdays
  if (!days.includes(day)) patch({ weekdays: [...days, day].sort() })
  else if (days.length > 1) patch({ weekdays: days.filter((item) => item !== day) })
}

// 截止日期包含当天。
function endOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1).getTime() - 1
}

function setLimit(value: string): void {
  if (value === 'count') patch({ count: DEFAULT_COUNT, until: null })
  else if (value === 'until') {
    const start = Number.isFinite(props.start) ? props.start : Date.now()
    patch({ count: null, until: endOfDay(new Date(start + 30 * DAY_MS)) })
  } else patch({ count: null, until: null })
}

function setUntil(value: string): void {
  const date = new Date(`${value}T00:00`)
  if (Number.isFinite(date.getTime())) patch({ until: endOfDay(date) })
}

function setCount(value: string): void {
  const parsed = Math.floor(Number(value))
  patch({ count: Number.isFinite(parsed) ? Math.min(999, Math.max(1, parsed)) : DEFAULT_COUNT })
}
</script>

<template>
  <div class="recurrence">
    <label class="line">
      <span>重复</span>
      <select
        :value="rule?.freq ?? ''"
        @change="setFrequency(($event.target as HTMLSelectElement).value)"
      >
        <option value="">不重复</option>
        <option v-for="option in options" :key="option.value" :value="option.value">
          {{ option.label }}
        </option>
      </select>
    </label>
    <template v-if="rule">
      <label class="line">
        <span>间隔</span>
        <div class="inline">
          <input
            type="number"
            min="1"
            max="99"
            :value="rule.interval"
            @change="setInterval(($event.target as HTMLInputElement).value)"
          />
          <em>{{ intervalUnit(rule.freq) }}一次</em>
        </div>
      </label>
      <div v-if="rule.freq === 'weekly'" class="line">
        <span>星期</span>
        <div class="days">
          <button
            v-for="(label, day) in weekdayLabels"
            :key="day"
            type="button"
            :class="{ active: rule.weekdays.includes(day) }"
            :aria-pressed="rule.weekdays.includes(day)"
            :aria-label="`周${label}`"
            @click="toggleDay(day)"
          >
            {{ label }}
          </button>
        </div>
      </div>
      <div class="line">
        <span>结束</span>
        <div class="inline">
          <select
            aria-label="结束方式"
            :value="limit"
            @change="setLimit(($event.target as HTMLSelectElement).value)"
          >
            <option value="never">一直重复</option>
            <option value="until">到某天</option>
            <option value="count">重复几次</option>
          </select>
          <input
            v-if="limit === 'until'"
            type="date"
            aria-label="截止日期"
            :value="untilInput"
            @change="setUntil(($event.target as HTMLInputElement).value)"
          />
          <template v-else-if="limit === 'count'">
            <input
              type="number"
              min="1"
              max="999"
              aria-label="重复次数"
              :value="rule.count"
              @change="setCount(($event.target as HTMLInputElement).value)"
            />
            <em>次</em>
          </template>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.recurrence {
  display: grid;
  gap: 8px;
}
.line {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr);
  align-items: center;
  font-size: 13px;
}
.line > span {
  color: rgba(var(--ui-text-rgb), 0.6);
}
.inline {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.inline > * {
  min-width: 0;
}
.inline select,
.inline input[type='date'] {
  flex: 1;
}
.inline input[type='number'] {
  width: 72px;
}
em {
  color: rgba(var(--ui-text-rgb), 0.6);
  font-style: normal;
  white-space: nowrap;
}
select,
input {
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
select:focus,
input:focus {
  border-color: rgba(var(--ui-text-rgb), 0.25);
}
option {
  background: var(--ui-surface);
}
.days {
  display: flex;
  gap: 4px;
}
.days button {
  width: 30px;
  height: 30px;
  border: 1px solid var(--ui-border);
  border-radius: 999px;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  cursor: pointer;
}
.days button.active {
  border-color: transparent;
  background: var(--ui-text);
  color: var(--ui-bg);
}
</style>
