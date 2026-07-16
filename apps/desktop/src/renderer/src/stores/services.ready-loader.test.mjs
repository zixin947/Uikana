/* eslint-disable @typescript-eslint/explicit-function-return-type */
import { createPinia, setActivePinia } from 'pinia'

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

function makeSnapshot(generation) {
  const makeService = (id) => ({
    id,
    phase: 'ready',
    managed: true,
    port: 0,
    restartAttempt: 0,
    startedAt: 1,
    readyAt: 2,
    exitCode: null,
    errorCode: null,
    message: null
  })

  return {
    generation,
    overall: 'ready',
    businessApi: makeService('business_api'),
    aiService: makeService('ai_service'),
    updatedAt: generation
  }
}

const nextTick = () => new Promise((resolve) => setTimeout(resolve, 0))
let statusListener = () => undefined
let unsubscribeCount = 0

globalThis.window = {
  setTimeout,
  clearTimeout,
  api: {
    services: {
      getStatus: async () => makeSnapshot(1),
      restart: async () => ({ ok: true, snapshot: makeSnapshot(1), error: null }),
      openLogs: async () => ({ ok: true, snapshot: makeSnapshot(1), error: null }),
      onStatusChanged(listener) {
        statusListener = listener
        return () => {
          unsubscribeCount += 1
        }
      }
    }
  }
}

setActivePinia(createPinia())
const { useServicesStore } = await import('./services.ts')
const store = useServicesStore()
const reasons = []
let attempt = 0
let rejectFirst = () => undefined
let resolveUnmounted = () => undefined

const unregister = store.registerBusinessReadyLoader(async (reason) => {
  attempt += 1
  reasons.push(reason)

  if (attempt === 1) {
    await new Promise((_, reject) => {
      rejectFirst = reject
    })
  }
  if (attempt === 4) {
    await new Promise((resolve) => {
      resolveUnmounted = resolve
    })
  }
})

await store.initialize()
await nextTick()
assert(attempt === 1, '首次 ready 应启动一次加载')
assert(store.readyLoaderPending, '首次加载期间应标记 pending')

statusListener(makeSnapshot(1))
await nextTick()
assert(attempt === 1, '重复服务快照不得并发加载')

rejectFirst(new Error('瞬时失败'))
await nextTick()
assert(store.completedReadyCycle === 0, '失败不得消费 ready cycle')
assert(!store.businessDataReady, '失败后不得假装业务数据已就绪')
assert(store.readyLoaderError.includes('重新加载'), '失败后应提供中文恢复提示')

await store.retryBusinessReadyLoader()
assert(attempt === 2, '手动重试应只启动一次新加载')
assert(store.completedReadyCycle === 1, '成功后才提交 ready cycle')
assert(store.businessDataReady, '重试成功后业务数据应就绪')
assert(
  reasons[0] === 'initial' && reasons[1] === 'recovery',
  '首次失败后的重试必须使用 recovery，避免重放初始化写请求'
)

statusListener(makeSnapshot(2))
await nextTick()
assert(attempt === 3, '新服务 generation 应触发一次恢复加载')
assert(reasons[2] === 'recovery', '首次成功后的新 cycle 应使用 recovery')

statusListener(makeSnapshot(3))
await nextTick()
assert(attempt === 4, '第三个 cycle 应开始加载')
unregister()
resolveUnmounted()
await nextTick()
assert(store.completedReadyCycle === 2, '组件卸载后的旧请求不得提交结果')

let replacementAttempt = 0
store.registerBusinessReadyLoader(async () => {
  replacementAttempt += 1
})
await nextTick()
assert(replacementAttempt === 1, '重新注册后应补载尚未完成的 cycle')
assert(store.completedReadyCycle === 3, '替换 loader 成功后应提交当前 cycle')

const cycleBeforeDispose = store.readyCycle
store.dispose()
statusListener(makeSnapshot(4))
await nextTick()
assert(store.readyCycle === cycleBeforeDispose, 'dispose 后旧订阅不得更新状态')
assert(unsubscribeCount === 1, 'dispose 应且只应解除一次订阅')
