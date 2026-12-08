import assert from 'node:assert/strict'
import { test } from 'node:test'
import { openRequestFor, pollNotices } from './notices.ts'

const finished = {
  kind: 'automation',
  title: '日报 · 已完成',
  body: '三项改动',
  conversationId: 'conv_1',
  at: null
}

test('取走通知时带上宿主令牌，并逐条显示', async () => {
  const shown = []
  const calls = []
  await pollNotices({
    port: () => 8123,
    token: 'secret',
    show: (notice) => shown.push(notice.title),
    fetch: async (url, options) => {
      calls.push([url, options.method, options.headers.Authorization])
      return Response.json([finished])
    }
  })
  assert.deepEqual(calls, [
    ['http://127.0.0.1:8123/internal/v1/desktop/notices', 'POST', 'Bearer secret']
  ])
  assert.deepEqual(shown, ['日报 · 已完成'])
})

test('服务未就绪或返回错误时不显示通知', async () => {
  const host = { token: 'x', show: () => assert.fail('不应显示通知') }
  await pollNotices({ ...host, port: () => null, fetch: () => assert.fail('不应请求') })
  await pollNotices({
    ...host,
    port: () => 8123,
    fetch: async () => new Response('', { status: 403 })
  })
})

test('点按通知打开结果会话或日程', () => {
  assert.deepEqual(openRequestFor(finished), { kind: 'conversation', conversationId: 'conv_1' })
  const reminder = { ...finished, kind: 'reminder', conversationId: null, at: 5 }
  assert.deepEqual(openRequestFor(reminder), { kind: 'calendar', at: 5 })
  assert.equal(openRequestFor({ ...finished, conversationId: null }), null)
})
