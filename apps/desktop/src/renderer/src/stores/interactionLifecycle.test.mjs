import assert from 'node:assert/strict'
import { test } from 'node:test'
import { setTimeout as wait } from 'node:timers/promises'
import { effectScope, nextTick, ref } from 'vue'
import { deferredSave } from '../lib/deferredSave.ts'
import { useDelayedIndicator, useLatestRequest } from '../lib/usePending.ts'

test('短请求不显示忙碌状态，延时内的旧请求可取消，组件卸载后中止最后一次请求', async () => {
  const scope = effectScope()
  const busy = ref(true)
  const { visible, request } = scope.run(() => ({
    visible: useDelayedIndicator(busy, 10),
    request: useLatestRequest()
  }))
  const first = request.begin()
  busy.value = false
  await nextTick()
  await wait(25)
  assert.equal(visible.value, false)
  const second = request.begin()
  assert.ok(first.aborted)
  assert.ok(!second.aborted)
  busy.value = true
  await nextTick()
  await wait(25)
  assert.ok(visible.value)
  busy.value = false
  await nextTick()
  assert.equal(visible.value, false)
  scope.stop()
  assert.ok(second.aborted)
})

test('连续调整只写最后的尺寸，关闭页面时立即保存并清除待执行的写入', async () => {
  let width = 200
  const saved = []
  const writer = deferredSave(() => saved.push(width), 10)
  for (; width < 270; width++) writer.schedule()
  await wait(25)
  assert.deepEqual(saved, [270])
  width = 320
  writer.schedule()
  writer.flush()
  writer.flush()
  await wait(25)
  assert.deepEqual(saved, [270, 320])
})
