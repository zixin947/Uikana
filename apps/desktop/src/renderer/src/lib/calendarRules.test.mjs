import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  defaultReminder,
  describeRecurrence,
  newRecurrence,
  reminderOptions,
  sameRecurrence
} from './calendarRules.ts'

test('重复规则的文字说明', () => {
  const weekly = newRecurrence('weekly', 0)
  assert.equal(describeRecurrence(weekly), '每周一')
  assert.equal(
    describeRecurrence({ ...weekly, interval: 2, weekdays: [0, 4], count: 5 }),
    '每 2 周的周一、五，共 5 次'
  )
  assert.equal(describeRecurrence(newRecurrence('daily', 3)), '每天')
  const until = new Date(2026, 11, 31, 23, 59).getTime()
  assert.equal(
    describeRecurrence({ ...newRecurrence('monthly', 3), interval: 3, until }),
    '每 3 个月，到 2026/12/31'
  )
})

test('比较重复规则时区分是否改动', () => {
  const weekly = newRecurrence('weekly', 0)
  assert.equal(sameRecurrence(weekly, { ...weekly, weekdays: [0] }), true)
  assert.equal(sameRecurrence(weekly, { ...weekly, weekdays: [1] }), false)
  assert.equal(sameRecurrence(weekly, null), false)
  assert.equal(sameRecurrence(null, null), true)
})

// eslint-disable-next-line @typescript-eslint/explicit-function-return-type
function labels(allDay, current = null) {
  return reminderOptions(allDay, current).map((option) => option.label)
}

test('全天日程的提醒落在上午，预设外的值仍可显示', () => {
  assert.deepEqual(labels(true), ['不提醒', '当天 9:00', '提前 1 天 9:00', '提前 7 天 9:00'])
  assert.ok(labels(false).includes('提前 1 天'))
  assert.ok(labels(false, 20).includes('提前 20 分钟'))
  assert.ok(labels(true, 0).includes('当天 0:00'))
  assert.equal(defaultReminder(false), 0)
  assert.equal(defaultReminder(true), -540)
})
