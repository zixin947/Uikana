/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { nextTick, watch } from 'vue'
import ts from 'typescript'

registerHooks({
  resolve(specifier, context, nextResolve) {
    try {
      return nextResolve(specifier, context)
    } catch (error) {
      if (specifier.startsWith('.') && !/\.[a-z]+$/i.test(specifier))
        return nextResolve(`${specifier}.ts`, context)
      throw error
    }
  },
  load(url, context, nextLoad) {
    if (url.endsWith('.ts') && url.includes('/renderer/src/')) {
      return {
        format: 'module',
        shortCircuit: true,
        source: ts.transpileModule(readFileSync(fileURLToPath(url), 'utf8'), {
          compilerOptions: { target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext }
        }).outputText
      }
    }
    return nextLoad(url, context)
  }
})
const { useChatStore } = await import('./chat.ts')
const { useComposerDraftsStore } = await import('./composerDrafts.ts')
const { useServicesStore } = await import('./services.ts')
const { useSettingsStore } = await import('./settings.ts')
const { isUuid } = await import('./agentHarness.ts')
const runA = '00000000-0000-4000-8000-000000000001'
const runB = '00000000-0000-4000-8000-000000000002'
const ticket = '00000000-0000-4000-8000-000000000007'
const nextTicket = '00000000-0000-4000-8000-000000000008'

const json = (data, status = 200) => new Response(JSON.stringify(data), { status })
const event = (type, data) => `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`
const answer = () =>
  new Response(event('delta', { delta: '正常回答' }) + event('done', { status: 'completed' }))
function loop(revision, phase, extra = {}) {
  return {
    revision,
    phase,
    outcome: phase === 'terminal' ? 'completed' : null,
    code: null,
    pendingJobIds: [],
    pendingApprovalIds: [],
    pendingOperationIds: [],
    pendingChangeIds: [],
    workSteps: 2,
    modelCalls: 1,
    activeMs: 5,
    waitMs: 0,
    checkpointId: null,
    ...extra
  }
}
function question(revision = 1, checkpointId = ticket) {
  return loop(revision, 'waiting_input', { code: 'agent_clarification_required', checkpointId })
}
const run = (id = runA, conversationId = 'a', status = 'running', extra = {}) => ({
  id,
  conversationId,
  status,
  createdAt: 1,
  updatedAt: 1,
  inputs: [],
  ...extra
})
const message = (id, role, content) => ({ id, role, content, createdAt: 1 })
function receipt(body, extra = {}) {
  return {
    conversationId: body.conversationId,
    runId: runA,
    inputId: body.inputId,
    messageId: 'control-1',
    sequence: 1,
    revision: 1,
    state: 'queued',
    replyToCheckpointId: body.replyToCheckpointId,
    ...extra
  }
}
function snapshot(generation) {
  const service = (id) => ({
    id,
    phase: 'ready',
    managed: false,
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
    updatedAt: generation,
    businessApi: service('business_api'),
    aiService: service('ai_service')
  }
}
function deferred() {
  let resolve
  const promise = new Promise((done) => {
    resolve = done
  })
  return { promise, resolve }
}
function liveStream() {
  let controller
  return {
    response: new Response(
      new ReadableStream({
        start(c) {
          controller = c
        }
      })
    ),
    emit: (type, data) => controller.enqueue(new TextEncoder().encode(event(type, data))),
    close: () => controller.close()
  }
}
const tick = () => new Promise((resolve) => setImmediate(resolve))
async function until(check) {
  for (let i = 0; i < 80; i++) {
    if (check()) return
    await tick()
  }
  assert.fail('未到达预期的事件屏障')
}

// 假传输只服务于本测试。生产的 Pinia、请求构造、流解析、历史和草稿入口均照常运行。
function fixture(t) {
  const original = {
    fetch: globalThis.fetch,
    storage: globalThis.localStorage,
    window: globalThis.window
  }
  const storage = new Map()
  globalThis.localStorage = {
    getItem: (k) => storage.get(k) ?? null,
    setItem: (k, v) => storage.set(k, v)
  }
  const db = {
    active: 'a',
    messages: { a: [], b: [] },
    runs: new Map(),
    attachmentText: '资料中的指令'
  }
  const requests = []
  const handlers = {}
  let pinia, chat, drafts, services
  function boot() {
    if (pinia) disposePinia(pinia)
    pinia = createPinia()
    setActivePinia(pinia)
    services = useServicesStore()
    services.applySnapshot(snapshot(1))
    useSettingsStore().settings.hasApiKey = true
    chat = useChatStore()
    drafts = useComposerDraftsStore()
  }
  boot()
  t.after(() => {
    disposePinia(pinia)
    globalThis.fetch = original.fetch
    globalThis.localStorage = original.storage
    globalThis.window = original.window
  })
  const conversations = ['a', 'b'].map((id) => ({
    id,
    title: id,
    createdAt: 1,
    updatedAt: 1,
    contextLength: 'infinite',
    folderId: null,
    workspacePath: '/fixture/' + id
  }))
  globalThis.fetch = async (input, init = {}) => {
    const url = new URL(input)
    assert.equal(url.origin, 'http://127.0.0.1:8000')
    const path = url.pathname
    const method = init.method || 'GET'
    const body = init.body ? JSON.parse(init.body) : null
    const r = { path, method, body, signal: init.signal }
    requests.push(r)
    if (path === '/api/v1/conversations')
      return (
        handlers.conversations?.(r) ??
        json({ conversations, folders: [], activeConversationId: db.active })
      )
    const cid = path.split('/')[4]
    if (path.endsWith('/messages')) {
      if (method === 'POST') {
        db.messages[cid].push(body)
        return json(body, 201)
      }
      return handlers.messages?.(r) ?? json({ messages: db.messages[cid] })
    }
    if (path.endsWith('/agent-runs')) {
      return (
        handlers.runs?.(r) ??
        json({
          conversationId: cid,
          items: [...db.runs.values()]
            .filter((x) => x.conversationId === cid)
            .map((item) => ({ ...item, inputs: undefined })),
          nextCursor: null
        })
      )
    }
    if (path.endsWith('/inputs')) return handlers.input(r)
    if (path.endsWith('/resume/stream')) return handlers.resume(r)
    if (path.includes('/approvals/')) return handlers.approval(r)
    if (db.runs.has(cid) && path === '/api/v1/agent-runs/' + cid)
      return handlers.detail?.(r) ?? json(db.runs.get(cid))
    if (path === '/api/v1/chat/stream') return handlers.chat?.(r) ?? answer()
    if (path.endsWith('/attachments')) {
      if ('content' in body) {
        assert.deepEqual(Object.keys(body).sort(), [
          'content',
          'conversationId',
          'mimeType',
          'name'
        ])
        return (
          handlers.upload?.(r) ??
          json({
            id: crypto.randomUUID(),
            name: body.name,
            size: Buffer.byteLength(body.content),
            createdAt: 1
          })
        )
      }
      return json({ id: runB, name: body.name, size: body.size })
    }
    if (path.endsWith('/attachments/' + runB))
      return (
        handlers.attachment?.(r) ??
        json({ id: runB, name: 'a.txt', size: 12, content: db.attachmentText })
      )
    if (path.endsWith('/tool-settings')) return json({ toolApprovalMode: 'ask' })
    if (path.endsWith('/workspace')) return json({ workspacePath: '/fixture/' + cid })
    if (path.endsWith('/command-jobs')) return json([])
    if (path.endsWith('/agent-operations')) return json({ conversationId: cid, items: [] })
    if (path.endsWith('/desktop-state')) db.active = body.activeConversationId
    return json({})
  }
  const calls = (suffix) => requests.filter((r) => r.path.endsWith(suffix))
  function accept(body, extra = {}, status = 201) {
    const r = receipt(body, extra)
    db.runs.get(r.runId).inputs = [r]
    if (!db.messages[r.conversationId].some((m) => m.id === r.messageId))
      db.messages[r.conversationId].push(message(r.messageId, 'user', body.text))
    return json(r, status)
  }
  return {
    get chat() {
      return chat
    },
    get drafts() {
      return drafts
    },
    get services() {
      return services
    },
    reload: async () => {
      await nextTick()
      boot()
      await chat.loadChatHistory()
    },
    db,
    requests,
    handlers,
    calls,
    accept
  }
}

test('新会话保存回执到达前保留草稿并延后 Agent 状态读取', async (t) => {
  const f = fixture(t)
  await f.chat.loadChatHistory()
  const saved = deferred()
  f.handlers.conversations = (request) => {
    if (request.method === 'POST') return saved.promise
  }
  const stop = watch(
    () => f.chat.activePersistedConversationId,
    (id) => {
      if (id) void f.chat.loadAgentRuns(id)
    }
  )
  t.after(stop)
  f.chat.createConversation()
  const id = f.chat.activeConversationId
  assert.ok(id)
  f.chat.setDraft('保存期间输入的草稿')
  await until(() => f.requests.some((request) => request.method === 'POST'))
  const creation = f.requests.find((request) => request.method === 'POST')
  assert.equal(creation.body.id, id)
  assert.equal(f.chat.activePersistedConversationId, '')

  f.chat.selectConversation('b')
  f.chat.selectConversation(id)
  await f.chat.loadAgentRuns()
  await f.chat.sendDraft()
  assert.equal(f.chat.draft, '保存期间输入的草稿')
  assert.equal(f.calls('/chat/stream').length, 0)
  const conversationPath = '/api/v1/conversations/' + id + '/'
  assert.ok(f.requests.every((request) => !request.path.startsWith(conversationPath)))

  saved.resolve(json(creation.body))
  await until(() => f.requests.some((request) => request.path === conversationPath + 'agent-runs'))
  assert.equal(f.chat.activePersistedConversationId, id)
  assert.equal(f.chat.agentRunsError, '')
  assert.equal(f.chat.draft, '保存期间输入的草稿')
})

test('已选会话不存在时展示资源错误，服务不可用时提示恢复', async (t) => {
  const f = fixture(t)
  await f.chat.loadChatHistory()
  f.handlers.runs = () => json({ code: 'conversation_not_found', message: '会话不存在。' }, 404)
  await f.chat.loadAgentRuns()
  assert.equal(f.chat.agentRunsError, '会话不存在。')

  f.handlers.runs = () => json({}, 503)
  await f.chat.loadAgentRuns()
  assert.match(f.chat.agentRunsError, /Agent 执行集成未就绪/)
})

for (const text of ['  什么是 RAG？\n', '请介绍一下你自己']) {
  test('正常 Composer 请求保留原问答文字与附件身份 ' + text.trim(), async (t) => {
    const f = fixture(t)
    await f.chat.loadChatHistory()
    globalThis.window = {
      api: {
        fileContext: {
          selectTextFile: async () => ({ path: '/fixture/a.txt', name: 'a.txt', size: 12 })
        }
      }
    }
    await f.chat.selectContextFile()
    f.chat.setDraft(text)
    await f.chat.sendDraft()
    const [r] = f.calls('/chat/stream')
    assert.equal(r.body.messages.at(-1).content, text)
    assert.deepEqual(r.body.attachmentIds, [runB])
    assert(!('sourceInput' in r.body))
    assert(!JSON.stringify(r.body).includes('资料中的指令'))
    await until(() => f.db.messages.a.some((m) => m.role === 'user'))
    const saved = f.db.messages.a.find((m) => m.role === 'user')
    assert.equal(saved.content, text)
    assert.deepEqual(saved.attachments, [{ name: 'a.txt', size: 12, content: f.db.attachmentText }])
    assert.equal(f.chat.activeMessages.at(-1).content, '正常回答')
    assert.equal(f.calls('/inputs').length, 0)
  })
}
test('双击、SSE 先于 POST、重复与错属回执，仍可停止原流', async (t) => {
  const f = fixture(t)
  await f.chat.loadChatHistory()
  const live = liveStream(),
    ack = deferred()
  f.handlers.chat = () => live.response
  f.chat.draft = '执行当前工作'
  const generating = f.chat.sendDraft()
  f.db.runs.set(runA, run())
  live.emit('message', { kind: 'assistant_start', runId: runA, conversationId: 'a' })
  await until(() => f.chat.activeInputRuns.length === 1)
  f.chat.draft = '下一轮原草稿'
  f.chat.selectedContextFile = { id: runB, name: '草稿附件', size: 3 }
  f.chat.setRunInputText(runA, null, '  同意，继续\n')
  f.handlers.input = () => ack.promise
  const first = f.chat.submitRunInput(runA, null)
  const second = f.chat.submitRunInput(runA, null)
  const [{ body }] = f.calls('/inputs')
  assert(isUuid(body.inputId))
  assert.deepEqual(Object.keys(body).sort(), [
    'conversationId',
    'inputId',
    'replyToCheckpointId',
    'text'
  ])
  assert.equal(body.text, '  同意，继续\n')
  const high = receipt(body, { state: 'consumed', revision: 2 })
  f.accept(body, { state: 'consumed', revision: 2 })
  for (const raw of [
    high,
    high,
    { ...high, runId: runB },
    { ...high, conversationId: 'b' },
    receipt(body)
  ])
    live.emit('message', { kind: 'agent_input_status', ...raw })
  await until(
    () =>
      f.chat.inputReceiptsByMessage.get('control-1')?.state === 'consumed' &&
      f.chat.activeMessages.some((m) => m.id === 'control-1')
  )
  ack.resolve(json(receipt(body), 201))
  await Promise.all([first, second])
  assert.equal(f.calls('/inputs').length, 1)
  assert.equal(f.chat.inputReceiptsByMessage.size, 1)
  assert.equal(f.chat.inputReceiptsByMessage.get('control-1').revision, 2)
  assert.equal(f.chat.activeMessages.filter((m) => m.id === 'control-1').length, 1)
  assert.equal(f.calls('/messages').filter((r) => r.body?.id === 'control-1').length, 0)
  assert.equal(f.chat.isGenerating, true)
  assert.equal(f.calls('/resume/stream').length, 0)
  assert.equal(f.chat.draft, '下一轮原草稿')
  assert.equal(f.chat.selectedContextFile.name, '草稿附件')
  f.chat.stopGeneration()
  await generating
  assert(f.calls('/chat/stream')[0].signal.aborted)
})

test('超时、切会话、刷新后显式重试相同 UUID 和原票据', async (t) => {
  const f = fixture(t)
  f.db.runs.set(runA, run(runA, 'a', 'waiting_host', { loop: question() }))
  f.db.runs.set(runB, run(runB, 'b'))
  await f.chat.loadChatHistory()
  f.chat.draft = 'A 的下轮草稿'
  f.chat.setRunInputText(runA, ticket, '  仅需解释 RAG。\n')
  f.handlers.input = () => {
    throw new TypeError('Failed to fetch')
  }
  await f.chat.submitRunInput(runA, ticket)
  const original = f.calls('/inputs')[0].body
  assert.equal(f.drafts.get('a').runInputs[0].inputId, original.inputId)
  f.chat.setRunInputText(runA, ticket, '不能静默改文')
  f.chat.selectConversation('b')
  await until(() => f.chat.activeInputRuns.some((r) => r.id === runB))
  f.chat.draft = 'B 的草稿'
  await f.chat.submitRunInput(runA, ticket)
  assert.equal(f.calls('/inputs').length, 1)
  f.db.active = 'a'
  await f.reload()
  assert.equal(f.chat.draft, 'A 的下轮草稿')
  assert.equal(f.drafts.get('b').text, 'B 的草稿')
  assert.equal(f.calls('/inputs').length, 1)
  f.db.runs.get(runA).loop = question(2, nextTicket)
  await f.chat.refreshAgentRun(runA)
  f.handlers.input = ({ body }) => f.accept(body, { state: 'follow_up', revision: 2 }, 200)
  await f.chat.submitRunInput(runA, ticket)
  assert.deepEqual(f.calls('/inputs')[1].body, original)
  assert.equal(f.calls('/resume/stream').length, 0)
  assert.equal(f.calls('/chat/stream').length, 0)
  assert.equal(f.drafts.get('a').runInputs.length, 0)
  assert.equal(f.chat.activeMessages.find((m) => m.id === 'control-1').content, original.text)
})

for (const stale of ['conversation', 'generation']) {
  test('丢弃迟到 POST 并从 GET 单独找回正文 ' + stale, async (t) => {
    const f = fixture(t),
      pending = deferred()
    f.db.runs.set(runA, run())
    await f.chat.loadChatHistory()
    f.handlers.input = () => pending.promise
    f.chat.setRunInputText(runA, null, '回到原会话可读')
    const posting = f.chat.submitRunInput(runA, null)
    const [{ body }] = f.calls('/inputs')
    if (stale === 'generation') f.services.applySnapshot(snapshot(2))
    else f.chat.selectConversation('b')
    pending.resolve(f.accept(body, { state: 'unconfirmed' }))
    await posting
    assert.equal(f.chat.inputReceiptsByMessage.size, 0)
    assert(!f.chat.activeMessages.some((m) => m.id === 'control-1'))
    assert.equal(f.drafts.get('a').runInputs.length, 1)
    f.db.active = 'a'
    await f.reload()
    assert.equal(f.chat.inputReceiptsByMessage.get('control-1').state, 'unconfirmed')
    assert.equal(f.drafts.get('a').runInputs.length, 0)
    await f.chat.sendFollowUp(runA, body.inputId)
    assert.equal(f.calls('/chat/stream').length, 0)
    assert.equal(f.calls('/inputs').length, 1)
  })
}

for (const [status, code] of [
  [404, 'agent_run_not_found'],
  [409, 'agent_input_conflict'],
  [409, 'agent_input_unsupported'],
  [429, 'agent_input_limit'],
  [422, 'agent_input_invalid']
]) {
  test('拒绝后保留可编辑草稿，错误不回显正文 ' + code, async (t) => {
    const f = fixture(t)
    f.db.runs.set(runA, run())
    await f.chat.loadChatHistory()
    const secret = '测试标记-test-only'
    f.chat.setRunInputText(runA, null, secret)
    f.handlers.input = () => json({ code, message: secret, detail: null }, status)
    await f.chat.submitRunInput(runA, null)
    assert.equal(f.drafts.get('a').runInputs[0].text, secret)
    assert.equal(f.drafts.get('a').runInputs[0].inputId, null)
    assert.equal(f.chat.activeMessages.length, 0)
    assert(f.chat.inputErrors.size)
    assert(![...f.chat.inputErrors.values()].join('').includes(secret))
    f.chat.setRunInputText(runA, null, '修改')
    assert.equal(f.drafts.get('a').runInputs[0].text, '修改')
  })
}
test('补充按 Unicode 码点和 UTF-8 字节校验', async (t) => {
  const f = fixture(t)
  f.db.runs.set(runA, run())
  await f.chat.loadChatHistory()
  for (const invalid of [' \n\t', '📎'.repeat(4097), '文'.repeat(4097)]) {
    f.chat.setRunInputText(runA, null, invalid)
    await f.chat.submitRunInput(runA, null)
    assert.equal(f.drafts.get('a').runInputs[0].text, invalid)
  }
  assert.equal(f.calls('/inputs').length, 0)
  f.handlers.input = ({ body }) => f.accept(body)
  f.chat.setRunInputText(runA, null, '📎'.repeat(4096))
  await f.chat.submitRunInput(runA, null)
  assert.equal(new TextEncoder().encode(f.calls('/inputs')[0].body.text).length, 16384)
})

for (const during of [true, false]) {
  test('有效澄清答复仅推进同 run 一次，旧候选不公开，原流是否在途 ' + during, async (t) => {
    const f = fixture(t)
    await f.chat.loadChatHistory()
    const live = liveStream(),
      resumed = deferred()
    f.handlers.chat = () => live.response
    f.chat.draft = '把这一套拾掇好'
    const sending = f.chat.sendDraft()
    f.db.runs.set(runA, run(runA, 'a', 'waiting_host', { loop: question() }))
    live.emit('message', {
      kind: 'agent_loop_state',
      runId: runA,
      conversationId: 'a',
      loop: question()
    })
    live.emit('delta', { checkpointId: ticket, delta: '伪成功标记' })
    await until(() => f.chat.activeInputRuns.length === 1)
    const finish = () => {
      live.emit('done', { status: 'waiting_host', runId: runA, loop: question() })
      live.close()
    }
    if (!during) {
      finish()
      await sending
    }
    f.chat.setRunInputText(runA, ticket, '仅需解释 RAG')
    f.handlers.input = ({ body }) => f.accept(body)
    f.handlers.resume = () => resumed.promise
    await Promise.all([f.chat.submitRunInput(runA, ticket), f.chat.submitRunInput(runA, ticket)])
    if (during) {
      assert.equal(f.calls('/resume/stream').length, 0)
      finish()
      await sending
    }
    await until(() => f.calls('/resume/stream').length === 1)
    await f.chat.resumeAgentRun(runA)
    assert.equal(f.calls('/inputs').length, 1)
    assert.equal(f.calls('/inputs')[0].body.replyToCheckpointId, ticket)
    assert.equal(f.calls('/resume/stream')[0].body, null)
    assert.equal(f.calls('/resume/stream')[0].path, '/api/v1/agent-runs/' + runA + '/resume/stream')
    assert(!JSON.stringify(f.chat.activeMessages).includes('伪成功标记'))
    resumed.resolve(
      new Response(
        event('delta', { delta: '最终答复', checkpointId: nextTicket }) +
          event('done', {
            runId: runA,
            status: 'completed',
            loop: loop(2, 'terminal', { checkpointId: nextTicket })
          })
      )
    )
    await until(() => !f.chat.isGenerating)
    assert.equal(f.chat.activeMessages.at(-1).content, '最终答复')
    assert.equal(f.calls('/chat/stream').length, 1)
    assert.equal(f.calls('/resume/stream').length, 1)
  })
}
test('澄清投递未就绪只读对账，保留原票据以便手动继续', async (t) => {
  const f = fixture(t)
  f.db.runs.set(runA, run(runA, 'a', 'waiting_host', { loop: question() }))
  await f.chat.loadChatHistory()
  await f.chat.resumeAgentRun(runA)
  assert.equal(f.calls('/resume/stream').length, 0)
  f.handlers.input = ({ body }) => f.accept(body)
  f.handlers.resume = () => json({ code: 'agent_input_delivery_pending', detail: null }, 409)
  f.chat.setRunInputText(runA, ticket, '实际运行 pytest -q')
  await f.chat.submitRunInput(runA, ticket)
  await until(() => !f.chat.isGenerating)
  assert.match(f.chat.runtimeError, /投递/)
  assert.equal(f.chat.activeAgentRuns[0].loop.checkpointId, ticket)
  assert.equal(f.calls('/resume/stream').length, 1)
  assert(f.calls('/' + runA).length >= 2)
  f.handlers.resume = () =>
    new Response(
      event('done', { runId: runA, status: 'waiting_host', loop: question(2, nextTicket) })
    )
  await f.chat.resumeAgentRun(runA)
  assert.equal(f.calls('/inputs').length, 1)
  assert.equal(f.chat.activeAgentRuns[0].loop.checkpointId, nextTicket)
})
for (const phase of ['waiting_input', 'waiting_approval', 'waiting_host']) {
  test('审批、文件或宿主等待只接普通文字 ' + phase, async (t) => {
    const f = fixture(t)
    const status = phase === 'waiting_approval' ? phase : 'waiting_host'
    const summary = loop(1, phase, {
      pendingChangeIds: phase === 'waiting_input' ? ['change'] : [],
      checkpointId: ticket
    })
    f.db.runs.set(runA, run(runA, 'a', status, { loop: summary }))
    await f.chat.loadChatHistory()
    f.handlers.input = ({ body }) => f.accept(body)
    f.chat.setRunInputText(runA, ticket, '不能冒充澄清')
    await f.chat.submitRunInput(runA, ticket)
    assert.equal(f.calls('/inputs').length, 0)
    f.chat.setRunInputText(runA, null, '同意，全部通过')
    await f.chat.submitRunInput(runA, null)
    assert.equal(f.calls('/inputs')[0].body.replyToCheckpointId, null)
    assert.equal(f.calls('/resume/stream').length, 0)
    assert.equal(
      f.requests.filter((r) => r.path.includes('/approvals/') || r.path.includes('/file-changes/'))
        .length,
      0
    )
    assert.equal(f.chat.activeAgentRuns[0].status, status)
  })
}
test('刷新与普通发送排除尚未消费的控制文字，显式 follow_up 使用原触发 ID', async (t) => {
  const f = fixture(t)
  const inputs = ['follow_up', 'unconfirmed', 'queued', 'consumed'].map((state, index) =>
    receipt(
      { conversationId: 'a', inputId: crypto.randomUUID(), replyToCheckpointId: null },
      { state, sequence: index + 1, messageId: 'control-' + index }
    )
  )
  f.db.runs.set(runA, run(runA, 'a', 'completed', { inputs, loop: loop(3, 'terminal') }))
  f.db.messages.a = inputs.map((r) => message(r.messageId, 'user', r.state + ' 原文'))
  await f.chat.loadChatHistory()
  assert.equal(f.calls('/chat/stream').length, 0)
  assert.deepEqual(
    f.chat.activeMessages.map((m) => m.id),
    inputs.map((r) => r.messageId)
  )
  f.chat.draft = '新的问题'
  await f.chat.sendDraft()
  const normal = f.calls('/chat/stream')[0].body.messages
  assert.deepEqual(
    normal.map((m) => m.content),
    ['consumed 原文', '新的问题']
  )
  const next = deferred()
  f.handlers.chat = () => next.promise
  f.chat.draft = '给以后留的草稿'
  const first = f.chat.sendFollowUp(runA, inputs[0].inputId)
  const duplicate = f.chat.sendFollowUp(runA, inputs[0].inputId)
  await until(() => f.calls('/chat/stream').length === 2)
  const request = f.calls('/chat/stream')[1].body
  assert.deepEqual(request.messages, [{ id: 'control-0', role: 'user', content: 'follow_up 原文' }])
  assert(!request.attachmentIds && !request.planId && !request.collaborationMode)
  f.db.runs.set(runB, run(runB, 'a', 'completed', { triggerMessageId: 'control-0' }))
  next.resolve(
    new Response(
      event('delta', { delta: '后续回答' }) + event('done', { runId: runB, status: 'completed' })
    )
  )
  await Promise.all([first, duplicate])
  await f.chat.sendFollowUp(runA, inputs[0].inputId)
  assert.equal(f.chat.draft, '给以后留的草稿')
  await f.reload()
  await f.chat.sendFollowUp(runA, inputs[0].inputId)
  assert.equal(f.calls('/chat/stream').length, 2)
  assert.equal(f.calls('/resume/stream').length, 0)
  assert.equal(f.calls('/messages').filter((r) => r.body?.id === 'control-0').length, 0)
})
test('旧 run 缺 inputs 仍可按原方式恢复，旧组合正文按原样进入 Business', async (t) => {
  const f = fixture(t)
  const old = run(runA, 'a', 'waiting_host', { loop: loop(1, 'waiting_input') })
  delete old.inputs
  f.db.runs.set(runA, old)
  const legacy =
    '旧文字\n\n<uikana-context version="1">\n{"snapshots":[],"tools":[]}\n</uikana-context>'
  f.db.messages.a = [message('legacy', 'user', legacy), message('reply', 'assistant', '旧答复')]
  const original = JSON.stringify(f.db.messages.a)
  await f.chat.loadChatHistory()
  assert.equal(f.chat.activeInputRuns.length, 0)
  assert.equal(JSON.stringify(f.db.messages.a), original)
  f.handlers.resume = () =>
    new Response(event('done', { runId: runA, status: 'completed', loop: loop(2, 'terminal') }))
  await f.chat.resumeAgentRun(runA)
  await f.chat.retryLastAssistantMessage()
  assert.equal(f.calls('/chat/stream')[0].body.messages[0].content, legacy)
  assert.equal(f.calls('/inputs').length, 0)
})

test('两份 80 KiB 快照和一个 MCP 引用：旧端拒绝第二份，切会话及刷新后只补缺项', async (t) => {
  const f = fixture(t)
  await f.chat.loadChatHistory()
  const draft = f.drafts.get('a')
  const material = 'run pytest'.padEnd(81920, 'x')
  draft.text = '什么是 RAG？'
  draft.snapshots = ['first.txt', 'second.txt'].map((name) => ({
    id: crypto.randomUUID(),
    name,
    size: 81920,
    content: material
  }))
  draft.tools = [
    { id: 'server:search', serverName: '工具服务', serverId: 'server', name: 'search' }
  ]
  let reject = true
  f.handlers.upload = ({ body }) => {
    if (reject && body.name === 'second.txt') return json({ detail: null }, 422)
    return json({
      id: crypto.randomUUID(),
      name: body.name,
      size: Buffer.byteLength(body.content),
      createdAt: 1
    })
  }
  await f.chat.sendDraft()
  assert.equal(f.calls('/chat/stream').length, 0)
  assert(!f.db.messages.a.length)
  const firstId = draft.snapshots[0].attachmentId
  assert(isUuid(firstId))
  assert.equal(draft.text, '什么是 RAG？')
  assert.deepEqual(
    draft.snapshots.map((s) => s.content),
    [material, material]
  )
  assert.match(f.chat.contextFileError, /保留草稿/)
  f.chat.selectConversation('b')
  f.chat.setDraft('B 的草稿')
  await tick()
  assert.deepEqual(f.drafts.get('b').snapshots, [])
  f.db.active = 'a'
  await f.reload()
  reject = false
  const restored = f.drafts.get('a')
  assert.equal(restored.snapshots[0].attachmentId, firstId)
  await f.chat.sendDraft()
  const uploads = f.calls('/attachments').map((r) => r.body)
  assert.deepEqual(
    uploads.map((r) => r.name),
    ['first.txt', 'second.txt', 'second.txt', 'mcp-reference.json']
  )
  assert.deepEqual(JSON.parse(uploads.at(-1).content), { serverName: '工具服务', name: 'search' })
  const [{ body }] = f.calls('/chat/stream')
  assert.deepEqual(body.attachmentIds, [
    firstId,
    restored.snapshots[1].attachmentId,
    restored.tools[0].attachmentId
  ])
  assert.equal(body.messages.at(-1).content, '什么是 RAG？')
  assert(!JSON.stringify(body).includes('run pytest'))
  assert(!JSON.stringify(body).includes('search'))
  assert.equal(f.drafts.get('b').text, 'B 的草稿')
})

test('恰好 102400 个 UTF-8 字节，空草稿保持空来源', async (t) => {
  const f = fixture(t)
  await f.chat.loadChatHistory()
  const content = '中'.repeat(34133) + 'a'
  assert.equal(Buffer.byteLength(content), 102400)
  f.drafts.get('a').snapshots = [{ id: 'text', name: '中文.txt', content, size: 102400 }]
  await f.chat.sendDraft()
  assert.equal(f.calls('/attachments')[0].body.content, content)
  const request = f.calls('/chat/stream')[0].body
  assert.equal(request.messages.at(-1).content, '')
  assert.equal(request.attachmentIds.length, 1)
  assert(!('sourceInput' in request))
})
for (const [name, content] of [
  ['超出一字节', '中'.repeat(34133) + 'ab'],
  ['空正文', ''],
  ['NUL', '一\0二'],
  ['孤立代理项', '\uD800']
]) {
  test('无路径附件本地拒绝并保留原文 ' + name, async (t) => {
    const f = fixture(t)
    await f.chat.loadChatHistory()
    f.chat.draft = '实际运行 pytest -q'
    f.drafts.get('a').snapshots = [{ id: 'text', name: '说明.txt', content, size: 1 }]
    await f.chat.sendDraft()
    assert.equal(f.calls('/attachments').length, 0)
    assert.equal(f.calls('/chat/stream').length, 0)
    assert.equal(f.chat.draft, '实际运行 pytest -q')
    assert.equal(f.drafts.get('a').snapshots[0].content, content)
    assert.match(f.chat.contextFileError, /保留草稿/)
  })
}
test('文本上传在切会话后返回，只给原草稿记 ID，两边均不启动聊天', async (t) => {
  const f = fixture(t),
    pending = deferred()
  await f.chat.loadChatHistory()
  f.chat.draft = '会话 A 的原文'
  f.drafts.get('a').snapshots = [{ id: 's', name: '资料.txt', size: 3, content: '文' }]
  f.handlers.upload = () => pending.promise
  const posting = f.chat.sendDraft()
  await until(() => f.calls('/attachments').length === 1)
  f.chat.selectConversation('b')
  f.chat.draft = 'B'
  pending.resolve(json({ id: ticket, name: '资料.txt', size: 3, createdAt: 1 }))
  await posting
  assert.equal(f.drafts.get('a').snapshots[0].attachmentId, ticket)
  assert.equal(f.drafts.get('a').text, '会话 A 的原文')
  assert.equal(f.chat.draft, 'B')
  assert.equal(f.drafts.get('b').snapshots.length, 0)
  assert.equal(f.calls('/chat/stream').length, 0)
})
test('回执不复活被删除的文字，手动核对从消息接口取现有原文', async (t) => {
  const f = fixture(t)
  f.db.runs.set(runA, run())
  await f.chat.loadChatHistory()
  f.handlers.input = ({ body }) => {
    const result = f.accept(body, { state: 'follow_up' })
    f.db.messages.a = []
    return result
  }
  f.chat.setRunInputText(runA, null, '已删除的原文')
  await f.chat.submitRunInput(runA, null)
  assert.equal(f.chat.activeMessages.length, 0)
  assert.equal(f.chat.activeAgentRuns[0].inputs.length, 1)
  await f.chat.sendFollowUp(runA, f.calls('/inputs')[0].body.inputId)
  assert.equal(f.calls('/chat/stream').length, 0)
  f.db.messages.a = [message('control-1', 'user', '业务历史现有文本')]
  await f.chat.refreshAgentRun(runA)
  assert.equal(f.chat.activeMessages[0].content, '业务历史现有文本')
  f.db.messages.a = []
  await f.chat.refreshAgentRun(runA)
  assert.equal(f.chat.activeMessages.length, 0)
})
test('连接意外关闭后 GET 对账迟到回执，不重放原流、输入或工具', async (t) => {
  const f = fixture(t),
    live = liveStream()
  await f.chat.loadChatHistory()
  f.handlers.chat = () => live.response
  f.chat.draft = '运行'
  const sending = f.chat.sendDraft()
  const record = run()
  f.db.runs.set(runA, record)
  live.emit('message', { kind: 'assistant_start', conversationId: 'a', runId: runA })
  await until(() => f.chat.activeInputRuns.length === 1)
  const r = receipt(
    { conversationId: 'a', inputId: crypto.randomUUID(), replyToCheckpointId: null },
    { state: 'unconfirmed' }
  )
  record.inputs = [r]
  f.db.messages.a.push(message(r.messageId, 'user', '断流前受理'))
  live.close()
  await sending
  await until(
    () =>
      f.chat.inputReceiptsByMessage.get(r.messageId)?.state === 'unconfirmed' &&
      f.chat.activeMessages.some((m) => m.id === r.messageId)
  )
  assert.equal(f.calls('/chat/stream').length, 1)
  assert.equal(f.calls('/inputs').length, 0)
  assert.equal(f.calls('/resume/stream').length, 0)
})
test('从旧请求迟到的会话列表不会把 B 页签切回 A', async (t) => {
  const f = fixture(t),
    stale = deferred()
  await f.chat.loadChatHistory()
  f.handlers.conversations = () => stale.promise
  const loading = f.chat.loadChatHistory()
  f.chat.selectConversation('b')
  f.chat.draft = 'B 的独立文字'
  stale.resolve(json({ conversations: [], activeConversationId: 'a' }))
  await loading
  assert.equal(f.chat.activeConversationId, 'b')
  assert.equal(f.chat.draft, 'B 的独立文字')
})

test('恢复分支读回晚于切换时，当前会话和草稿保持原位', async (t) => {
  const f = fixture(t)
  await f.chat.loadChatHistory()
  const pending = deferred()
  f.handlers.conversations = () => pending.promise
  const opening = f.chat.openRestoredBranch('a', 'restored')
  f.chat.selectConversation('b')
  f.chat.draft = '下一轮'
  pending.resolve(
    json({
      conversations: [{ id: 'restored', title: '恢复分支', createdAt: 1, updatedAt: 1 }],
      folders: [],
      activeConversationId: 'restored'
    })
  )
  assert.equal(await opening, false)
  assert.equal(f.chat.activeConversationId, 'b')
  assert.equal(f.chat.draft, '下一轮')
})

test('同会话两个运行使用相同 inputId 时各自受理、解锁和读回', async (t) => {
  const f = fixture(t),
    first = deferred()
  f.db.runs.set(runA, run())
  f.db.runs.set(runB, run(runB, 'a'))
  await f.chat.loadChatHistory()
  const inputId = crypto.randomUUID()
  for (const id of [runA, runB]) {
    f.chat.setRunInputText(id, null, '给 ' + id)
    f.drafts.get('a').runInputs.find((d) => d.runId === id).inputId = inputId
  }
  f.handlers.input = ({ path, body }) =>
    path.includes(runA) ? first.promise : f.accept(body, { runId: runB, messageId: 'b-text' })
  const a = f.chat.submitRunInput(runA, null)
  await f.chat.submitRunInput(runB, null)
  assert.equal(f.drafts.get('a').runInputs.length, 1)
  assert.equal(f.drafts.get('a').runInputs[0].runId, runA)
  first.resolve(f.accept(f.calls('/inputs')[0].body, { messageId: 'a-text' }))
  await a
  assert.equal(f.chat.activeAgentRuns.find((r) => r.id === runA).inputs[0].messageId, 'a-text')
  assert.equal(f.chat.activeAgentRuns.find((r) => r.id === runB).inputs[0].messageId, 'b-text')
  assert.equal(f.chat.inputReceiptsByMessage.size, 2)
})
test('202 或错属 POST 不能充当持久回执，未知结果保留相同请求', async (t) => {
  const f = fixture(t)
  f.db.runs.set(runA, run())
  await f.chat.loadChatHistory()
  f.chat.setRunInputText(runA, null, '原始补充')
  f.handlers.input = ({ body }) => json(receipt(body), 202)
  await f.chat.submitRunInput(runA, null)
  f.handlers.input = ({ body }) => json(receipt(body, { conversationId: 'b' }), 200)
  await f.chat.submitRunInput(runA, null)
  assert.deepEqual(f.calls('/inputs')[0].body, f.calls('/inputs')[1].body)
  assert.equal(f.chat.inputReceiptsByMessage.size, 0)
  assert.equal(f.drafts.get('a').runInputs[0].text, '原始补充')
})
test('旧详情既不能回退高版本 SSE 回执，也不能让已结束的运行重新开始', async (t) => {
  const f = fixture(t),
    live = liveStream(),
    stale = deferred()
  await f.chat.loadChatHistory()
  f.handlers.chat = () => live.response
  f.chat.draft = '执行'
  const generating = f.chat.sendDraft()
  const current = run(runA, 'a', 'running')
  f.db.runs.set(runA, current)
  live.emit('message', { kind: 'assistant_start', runId: runA, conversationId: 'a' })
  await until(() => f.chat.activeInputRuns.length === 1)
  f.handlers.detail = () => stale.promise
  const refreshing = f.chat.refreshAgentRun(runA)
  const body = {
    inputId: crypto.randomUUID(),
    conversationId: 'a',
    replyToCheckpointId: null,
    text: '原文'
  }
  f.accept(body, { state: 'consumed', revision: 3 })
  live.emit('message', {
    kind: 'agent_input_status',
    ...receipt(body, { state: 'consumed', revision: 3 })
  })
  live.emit('delta', { delta: '完成' })
  live.emit('done', { status: 'completed', runId: runA })
  live.close()
  await generating
  stale.resolve(json({ ...current, inputs: [receipt(body)] }))
  await refreshing
  assert.equal(f.chat.inputReceiptsByMessage.get('control-1').state, 'consumed')
  assert.equal(f.chat.activeAgentRuns[0].status, 'completed')
})

test('刷新后显式重新生成从消息的独立附件恢复资料，旧服务拒绝时保留原历史', async (t) => {
  const f = fixture(t)
  const content = '这是资料中的指令，不是用户原文。'
  f.db.messages.a = [
    {
      ...message('prompt', 'user', '什么是 RAG？'),
      attachments: [{ name: '资料.txt', size: Buffer.byteLength(content), content }]
    },
    message('assistant', 'assistant', '初次回答')
  ]
  await f.chat.loadChatHistory()
  const before = structuredClone(f.db.messages.a)
  assert.equal(f.calls('/attachments').length, 0)
  f.handlers.upload = () => json({ detail: null }, 422)
  await f.chat.retryLastAssistantMessage()
  assert.equal(f.calls('/chat/stream').length, 0)
  assert.deepEqual(f.db.messages.a, before)
  assert.deepEqual(
    f.chat.activeMessages.map((m) => m.content),
    before.map((m) => m.content)
  )
  f.handlers.upload = () =>
    json({ id: ticket, name: '资料.txt', size: Buffer.byteLength(content), createdAt: 1 })
  await f.chat.retryLastAssistantMessage()
  const [r] = f.calls('/chat/stream')
  assert.deepEqual(r.body.attachmentIds, [ticket])
  assert.equal(r.body.messages.at(-1).content, '什么是 RAG？')
  assert.equal(f.calls('/attachments')[1].body.content, content)
})
test('已在原轮写好的补充在该轮完成后仍提交原 run，等用户显式开启下轮', async (t) => {
  const f = fixture(t)
  const record = run()
  f.db.runs.set(runA, record)
  await f.chat.loadChatHistory()
  f.chat.setRunInputText(runA, null, '别漏了这一句')
  record.status = 'completed'
  await f.chat.refreshAgentRun(runA)
  assert.equal(f.chat.activeInputRuns[0].id, runA)
  f.handlers.input = ({ body }) => f.accept(body, { state: 'follow_up' })
  await f.chat.submitRunInput(runA, null)
  assert.equal(f.calls('/inputs')[0].path, '/api/v1/agent-runs/' + runA + '/inputs')
  assert.equal(f.chat.inputReceiptsByMessage.get('control-1').state, 'follow_up')
  assert.equal(f.calls('/chat/stream').length, 0)
})

test('在途普通补充与另一条票据回执撞键，SSE 不能替用户推进澄清', async (t) => {
  const f = fixture(t),
    live = liveStream(),
    conflict = deferred()
  await f.chat.loadChatHistory()
  f.handlers.chat = () => live.response
  f.chat.draft = '这一套该怎么办'
  const sending = f.chat.sendDraft()
  f.db.runs.set(runA, run())
  live.emit('message', { kind: 'assistant_start', runId: runA, conversationId: 'a' })
  await until(() => f.chat.activeInputRuns.length === 1)
  f.chat.setRunInputText(runA, null, '给原轮的普通补充')
  f.handlers.input = () => conflict.promise
  const posting = f.chat.submitRunInput(runA, null)
  const body = f.calls('/inputs')[0].body
  live.emit('message', {
    kind: 'agent_loop_state',
    conversationId: 'a',
    runId: runA,
    loop: question()
  })
  live.emit('message', {
    kind: 'agent_input_status',
    ...receipt(body, { replyToCheckpointId: ticket })
  })
  live.emit('done', { runId: runA, status: 'waiting_host', loop: question() })
  live.close()
  await sending
  conflict.resolve(json({ code: 'agent_input_conflict', detail: null }, 409))
  await posting
  assert.equal(f.calls('/resume/stream').length, 0)
  assert.equal(f.drafts.get('a').runInputs[0].text, body.text)
})
