/* eslint-disable @typescript-eslint/explicit-function-return-type */
import { createToolSettingsRequestRegistry } from './toolSettingsRequests.ts'

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

function deferred() {
  let resolve = () => undefined
  let reject = () => undefined
  const promise = new Promise((next, fail) => {
    resolve = next
    reject = fail
  })
  return { promise, resolve, reject }
}

const registry = createToolSettingsRequestRegistry()
const modes = { conversationA: 'auto', conversationB: 'auto' }
let activeConversationId = 'conversationA'
let currentError = ''

async function persist(owner, request) {
  try {
    const mode = await request
    if (registry.owns(owner)) {
      modes[owner.conversationId] = mode
    }
  } catch (error) {
    if (registry.owns(owner) && activeConversationId === owner.conversationId) {
      currentError = String(error)
    }
  } finally {
    registry.finish(owner)
  }
}

const requestA = deferred()
const ownerA = registry.begin('conversationA')
assert(ownerA, '会话 A 应取得 PUT owner')
const pendingA = persist(ownerA, requestA.promise)
assert(registry.isSaving('conversationA'), 'A 挂起时应仅标记 A saving')

activeConversationId = 'conversationB'
assert(!ownerA.controller.signal.aborted, '切换到 B 后 A 的保存应继续')
assert(registry.begin('conversationA') === null, 'A 的保存未返回时不得重复提交')
const requestB = deferred()
const ownerB = registry.begin('conversationB')
assert(ownerB, 'A 未完成时 B 仍应立即取得独立 PUT owner')
const pendingB = persist(ownerB, requestB.promise)

requestA.resolve('plan')
await pendingA
assert(modes.conversationA === 'plan', 'A 的晚到响应应保存到 A')
assert(modes.conversationB === 'auto', 'A 的晚到响应不得覆盖 B')
assert(registry.isSaving('conversationB'), 'A 的 finally 不得复位 B 的 saving')

requestB.resolve('plan')
await pendingB
assert(modes.conversationB === 'plan', 'B 应正常保存自身的模式')
assert(!registry.isSaving('conversationB'), 'B 自己的 finally 应释放 B owner')

activeConversationId = 'conversationA'
const failingA = deferred()
const failingOwnerA = registry.begin('conversationA')
assert(failingOwnerA, 'A 应可开始新的 PUT')
const pendingFailureA = persist(failingOwnerA, failingA.promise)
activeConversationId = 'conversationB'
const secondOwnerB = registry.begin('conversationB')
assert(secondOwnerB, 'A 失败未返回时 B 操作不得被静默忽略')
failingA.reject(new Error('A failed'))
await pendingFailureA
assert(currentError === '', 'A 的晚到 error 不得污染 B 错误状态')
assert(registry.owns(secondOwnerB), 'A 的 error/finally 不得注销 B owner')
registry.cancel('conversationB')
assert(secondOwnerB.controller.signal.aborted, '删除 B 应取消 B 的保存')
assert(!registry.isSaving('conversationB'), '删除 B 应释放 B owner')
