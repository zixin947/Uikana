/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { createPinia, disposePinia, setActivePinia } from 'pinia'

const hook = registerHooks({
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
const { useServicesStore } = await import('./services.ts')
const { useSettingsStore } = await import('./settings.ts')
const { useFileChangesStore } = await import('./fileChanges.ts')
const { normalizeAgentLoop } = await import('./agentLoop.ts')

function json(body, status = 200) {
  return new Response(JSON.stringify(body), { status })
}
function event(type, data) {
  return `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`
}
function loop(revision, phase, outcome = null, extra = {}) {
  return {
    revision,
    phase,
    outcome,
    code: null,
    pendingJobIds: [],
    pendingApprovalIds: [],
    pendingOperationIds: [],
    pendingChangeIds: [],
    workSteps: 3,
    modelCalls: 2,
    waitMs: 20,
    activeMs: 30,
    checkpointId: null,
    ...extra
  }
}
function state(summary, runId = 'run', conversationId = 'a') {
  return event('message', { kind: 'agent_loop_state', runId, conversationId, loop: summary })
}
function snapshot(generation = 1, ready = true) {
  const service = (id) => ({
    id,
    phase: ready ? 'ready' : 'failed',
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
    overall: ready ? 'ready' : 'failed',
    businessApi: service('business_api'),
    aiService: service('ai_service'),
    updatedAt: generation
  }
}
function deferred() {
  let resolve
  const promise = new Promise((next) => {
    resolve = next
  })
  return { promise, resolve }
}
async function flush() {
  for (let i = 0; i < 80; i += 1) await Promise.resolve()
}
function fixture() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const services = useServicesStore()
  services.applySnapshot(snapshot())
  useSettingsStore().settings.hasApiKey = true
  const chat = useChatStore()
  chat.conversations = ['a', 'b'].map((id) => ({
    id,
    title: id,
    createdAt: 1,
    updatedAt: 1,
    contextLength: 'infinite',
    folderId: null
  }))
  chat.activeConversationId = 'a'
  chat.messages.a = [{ id: 'old', role: 'assistant', content: '原有回答', createdAt: 1 }]
  chat.messages.b = []
  const requests = []
  let responder = () => json({})
  globalThis.fetch = async (input, init = {}) => {
    const request = {
      url: String(input),
      method: init.method ?? 'GET',
      body: init.body ? JSON.parse(init.body) : undefined,
      signal: init.signal
    }
    requests.push(request)
    return responder(request)
  }
  return {
    chat,
    services,
    requests,
    respond: (handler) => {
      responder = handler
    },
    dispose: () => disposePinia(pinia)
  }
}

let cases = 0
async function run(name, test) {
  const f = fixture()
  try {
    await test(f)
    cases += 1
    console.log(`通过：${name}`)
  } finally {
    f.dispose()
  }
}

try {
  assert.equal(normalizeAgentLoop({ revision: 1, phase: 'unknown' }), null)
  await run('自然问答保留普通 delta/done', async ({ chat, respond, requests }) => {
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            event('delta', { delta: '正常回答' }) + event('done', { status: 'completed' })
          )
        : json({})
    )
    chat.draft = '你好'
    await chat.sendDraft()
    await flush()
    assert.equal(chat.messages.a.at(-1).content, '正常回答')
    assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 1)
  })
  await run('等待任务实时 Thinking/输出且不落最终历史', async ({ chat, respond, requests }) => {
    let controller
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            new ReadableStream({
              start(c) {
                controller = c
              }
            })
          )
        : json({})
    )
    chat.draft = '运行任务'
    const sending = chat.sendDraft()
    await flush()
    controller.enqueue(
      new TextEncoder().encode(
        state(loop(1, 'waiting_job', null, { pendingJobIds: ['job'] })) +
          event('message', { kind: 'agent_thinking', runId: 'run', content: '等待真实任务' }) +
          event('message', {
            kind: 'command_job_started',
            runId: 'run',
            job: { id: 'job', runId: 'run', status: 'running', commandPreview: '测试' }
          }) +
          event('message', {
            kind: 'command_job_output',
            jobId: 'job',
            output: '输出',
            outputCursor: 2
          })
      )
    )
    await flush()
    assert.equal(chat.isGenerating, true)
    assert.equal(chat.activeAgentRuns[0].loop.phase, 'waiting_job')
    assert(chat.messages.a.at(-1).thinking.includes('等待真实任务'))
    assert.equal(chat.activeCommandJobs[0].output, '输出')
    controller.enqueue(
      new TextEncoder().encode(
        event('message', {
          kind: 'command_job_output',
          jobId: 'job',
          output: '输出',
          outputCursor: 2
        }) +
          event('message', {
            kind: 'command_job_status',
            runId: 'run',
            job: { id: 'job', runId: 'run', status: 'succeeded' }
          }) +
          event('delta', { delta: '未复核的候选回答' })
      )
    )
    await flush()
    assert.equal(chat.activeCommandJobs[0].output, '输出')
    assert.equal(chat.activeAgentRuns[0].status, 'running', '单个命令成功不能把 run 标成完成')
    assert.equal(chat.messages.a.at(-1).content, '', '执行候选必须等合法终结后才显示')
    assert.equal(chat.activeThinkingCommandId, 'job')
    controller.enqueue(
      new TextEncoder().encode(
        state(loop(2, 'waiting_input', null, { pendingChangeIds: ['change'] })) +
          event('done', {
            status: 'waiting_host',
            runId: 'run',
            loop: loop(2, 'waiting_input', null, { pendingChangeIds: ['change'] })
          })
      )
    )
    controller.close()
    await sending
    await flush()
    assert.equal(chat.messages.a.at(-1).content, '')
    assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 0)
    assert.equal(chat.activeAgentRuns[0].status, 'waiting_host')
    assert.equal(chat.activeAgentRuns[0].finishedAt, null)
    const historyLength = chat.messages.a.length
    chat.draft = '不应另开运行'
    await chat.sendDraft()
    await chat.retryLastAssistantMessage()
    await chat.resendEditedUserMessage('old', '修改')
    assert.equal(chat.messages.a.length, historyLength)
    assert.equal(requests.filter((r) => r.url.endsWith('/chat/stream')).length, 1)
  })
  await run(
    '原 run 单次 resume、最终 checkpoint 单次入历史',
    async ({ chat, respond, requests }) => {
      respond((r) =>
        r.url.endsWith('/chat/stream')
          ? new Response(
              state(loop(1, 'waiting_input')) +
                event('done', {
                  runId: 'run',
                  status: 'waiting_host',
                  loop: loop(1, 'waiting_input')
                })
            )
          : json({})
      )
      chat.draft = '修改文件'
      await chat.sendDraft()
      const response = deferred()
      respond((r) => (r.url.endsWith('/resume/stream') ? response.promise : json({})))
      const first = chat.resumeAgentRun('run')
      const duplicate = chat.resumeAgentRun('run')
      await flush()
      assert.equal(requests.filter((r) => r.url.endsWith('/resume/stream')).length, 1)
      const final = loop(2, 'terminal', 'completed', { checkpointId: 'checkpoint' })
      response.resolve(
        new Response(
          event('delta', { delta: '已通过验收', checkpointId: 'checkpoint' }) +
            event('done', { status: 'completed', runId: 'run', loop: final }) +
            event('done', { status: 'completed', runId: 'run', loop: final })
        )
      )
      await Promise.all([first, duplicate])
      await flush()
      await chat.resumeAgentRun('run')
      await flush()
      assert.equal(requests.filter((r) => r.url.endsWith('/resume/stream')).length, 1)
      assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 1)
      assert.equal(chat.messages.a.at(-1).content, '已通过验收')
      assert.equal(chat.messages.a.at(-1).thinking, undefined)
    }
  )
  for (const outcome of ['blocked', 'budget_exhausted']) {
    await run(`${outcome} 映射失败并保留进度`, async ({ chat, respond }) => {
      const summary = loop(4, 'terminal', outcome, {
        code: outcome === 'blocked' ? 'agent_permission_blocked' : 'agent_budget_exhausted',
        workSteps: 7
      })
      respond((r) =>
        r.url.endsWith('/chat/stream')
          ? new Response(
              state(summary) +
                event('delta', { delta: '任务未完成，已保留进度。' }) +
                event('done', { status: 'failed', runId: 'run', loop: summary })
            )
          : json({})
      )
      chat.draft = '执行'
      await chat.sendDraft()
      assert.equal(chat.activeAgentRuns[0].status, 'failed')
      assert.equal(chat.activeAgentRuns[0].loop.outcome, outcome)
      assert.equal(chat.activeAgentRuns[0].loop.workSteps, 7)
    })
  }
  await run('未知 done 状态安全失败', async ({ chat, respond, requests }) => {
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            event('delta', { delta: '不应成功' }) +
              event('done', { status: 'mystery', runId: 'run' })
          )
        : json({})
    )
    chat.draft = '执行'
    await chat.sendDraft()
    await flush()
    assert.equal(chat.activeAgentRuns[0].status, 'failed')
    assert(chat.runtimeError.includes('状态'))
    assert.equal(requests.filter((r) => r.body?.content === '不应成功').length, 0)
  })
  await run('GET 分页恢复、旧 GET 不覆盖高 revision SSE', async ({ chat, respond }) => {
    const late = deferred()
    respond((r) =>
      r.url.includes('/agent-runs?')
        ? late.promise
        : r.url.endsWith('/chat/stream')
          ? new Response(
              state(loop(5, 'waiting_approval')) +
                state(loop(3, 'running')) +
                state(loop(6, 'running'), 'other-run') +
                event('done', {
                  status: 'waiting_approval',
                  runId: 'run',
                  loop: loop(5, 'waiting_approval')
                })
            )
          : json({})
    )
    const loading = chat.loadAgentRuns('a')
    chat.draft = '执行'
    await chat.sendDraft()
    late.resolve(
      json({
        conversationId: 'a',
        items: [{ id: 'run', conversationId: 'a', status: 'running', loop: loop(1, 'running') }],
        nextCursor: null
      })
    )
    await loading
    assert.equal(chat.activeAgentRuns[0].loop.revision, 5)
    assert.equal(chat.activeAgentRuns[0].status, 'waiting_approval')
    assert.equal(chat.activeAgentRuns.length, 1)
  })
  await run('切会话迟到 GET/SSE 隔离并允许 GET 重建', async ({ chat, respond }) => {
    const late = deferred()
    respond((r) => (r.url.includes('/agent-runs?') ? late.promise : json({})))
    const loading = chat.loadAgentRuns('a')
    chat.activeConversationId = 'b'
    late.resolve(
      json({
        conversationId: 'a',
        items: [{ id: 'late', conversationId: 'a', status: 'running', loop: loop(1, 'running') }],
        nextCursor: null
      })
    )
    await loading
    assert.equal(chat.activeAgentRuns.length, 0)
    let pages = 0
    respond((r) => {
      if (!r.url.includes('/agent-runs?')) return json({})
      pages += 1
      if (pages === 1) return json({ conversationId: 'b', items: [], nextCursor: 'opaque:next+/=' })
      assert.equal(new URL(r.url).searchParams.get('cursor'), 'opaque:next+/=')
      return json({
        conversationId: 'b',
        items: [
          {
            id: 'restored',
            conversationId: 'b',
            status: 'waiting_host',
            loop: loop(2, 'waiting_input')
          }
        ],
        nextCursor: null
      })
    })
    await chat.loadAgentRuns('b')
    assert.equal(chat.activeAgentRuns[0].id, 'restored')
    assert.equal(pages, 2)
  })
  await run('恢复网络失败保留等待态、手动重试不重放审批', async ({ chat, respond, requests }) => {
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            state(loop(1, 'waiting_host')) +
              event('done', { status: 'waiting_host', runId: 'run', loop: loop(1, 'waiting_host') })
          )
        : json({})
    )
    chat.draft = '执行'
    await chat.sendDraft()
    respond(() => {
      throw new TypeError('fetch failed')
    })
    await chat.resumeAgentRun('run')
    await flush()
    assert.equal(chat.activeAgentRuns[0].status, 'waiting_host')
    assert(chat.runtimeError)
    assert.equal(requests.filter((r) => r.url.endsWith('/resume/stream')).length, 1)
    assert.equal(requests.filter((r) => r.url.includes('/approvals/')).length, 0)
  })
  for (const decision of ['allow_once', 'deny']) {
    await run(`审批 ${decision} 只决定一次并恢复原 run`, async ({ chat, respond, requests }) => {
      respond((r) =>
        r.url.endsWith('/chat/stream')
          ? new Response(
              state(loop(1, 'waiting_approval', null, { pendingApprovalIds: ['approval'] })) +
                event('message', {
                  kind: 'approval_requested',
                  id: 'approval',
                  runId: 'run',
                  toolName: 'bash',
                  subject: '保持该任务在后台运行，任务答复后不停止',
                  status: 'pending'
                }) +
                event('done', {
                  runId: 'run',
                  status: 'waiting_approval',
                  loop: loop(1, 'waiting_approval', null, { pendingApprovalIds: ['approval'] })
                })
            )
          : json({})
      )
      chat.draft = '执行'
      await chat.sendDraft()
      const pending = chat.activeApprovals[0]
      const response = deferred()
      respond((r) => {
        if (r.url.includes('/approvals/')) return response.promise
        if (r.url.endsWith('/resume/stream')) {
          const terminal = loop(2, 'terminal', decision === 'deny' ? 'blocked' : 'completed')
          return new Response(
            event('delta', {
              delta: decision === 'deny' ? '权限被拒绝，任务受阻。' : '已确认就绪，持续任务保留。'
            }) +
              event('done', {
                runId: 'run',
                status: decision === 'deny' ? 'failed' : 'completed',
                loop: terminal
              })
          )
        }
        return json({})
      })
      const first = chat.resolveApproval(pending, decision)
      const duplicate = chat.resolveApproval(pending, decision)
      await flush()
      assert.equal(requests.filter((r) => r.url.includes('/approvals/')).length, 1)
      response.resolve(json({ ...pending, status: 'resolved' }))
      await Promise.all([first, duplicate])
      await flush()
      assert.equal(
        requests.filter((r) => r.url.endsWith('/agent-runs/run/resume/stream')).length,
        1
      )
      const submitted = requests.find((r) => r.url.includes('/approvals/')).body
      assert.deepEqual(
        submitted,
        decision === 'deny'
          ? { decision: 'denied', decisionScope: null }
          : { decision: 'approved', decisionScope: 'once' }
      )
      assert.equal(chat.activeAgentRuns[0].status, decision === 'deny' ? 'failed' : 'completed')
    })
  }
  await run('文件决定后恢复原 run，失败决定不重放', async ({ chat, respond, requests }) => {
    const files = useFileChangesStore()
    const meta = {
      exists: true,
      sha256: 'a'.repeat(64),
      size: 10,
      encoding: 'utf-8',
      binary: false,
      truncated: false,
      contentAvailable: true
    }
    const change = {
      id: 'change',
      runId: 'run',
      conversationId: 'a',
      toolCallId: 'call',
      toolName: 'edit_file',
      relativePath: 'src/main.ts',
      sequence: 1,
      previousChangeId: null,
      status: 'pending',
      revision: 1,
      actionable: true,
      blockedByChangeId: null,
      before: meta,
      after: meta,
      createdAt: 1,
      updatedAt: 1,
      decidedAt: null
    }
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            state(loop(1, 'waiting_input', null, { pendingChangeIds: ['change'] })) +
              event('done', {
                runId: 'run',
                status: 'waiting_host',
                loop: loop(1, 'waiting_input', null, { pendingChangeIds: ['change'] })
              })
          )
        : r.url.includes('/agent-runs?')
          ? json({ conversationId: 'a', items: [], nextCursor: null })
          : json({})
    )
    await files.activateConversation('a')
    chat.draft = '修改'
    await chat.sendDraft()
    let fail = true
    respond((r) => {
      if (r.method === 'PATCH')
        return fail
          ? json({ code: 'file_change_revision_conflict', message: '冲突' }, 409)
          : json({ ...change, status: 'accepted', revision: 2 })
      if (r.url.endsWith('/resume/stream'))
        return new Response(
          event('delta', { delta: '文件决定已复核。' }) +
            event('done', {
              runId: 'run',
              status: 'completed',
              loop: loop(2, 'terminal', 'completed')
            })
        )
      return json({ items: [change] })
    })
    await files.decideChange(change, 'accepted')
    await flush()
    assert.equal(requests.filter((r) => r.method === 'PATCH').length, 1)
    assert.equal(requests.filter((r) => r.url.endsWith('/resume/stream')).length, 0)
    fail = false
    await files.decideChange(change, 'accepted')
    assert.equal(files.activeChanges[0].status, 'accepted')
    await Promise.all([
      chat.continueAgentRunAfterFileDecision('run'),
      chat.continueAgentRunAfterFileDecision('run')
    ])
    assert.equal(requests.filter((r) => r.url.endsWith('/agent-runs/run/resume/stream')).length, 1)
    assert.equal(requests.filter((r) => r.url.endsWith('/chat/stream')).length, 1)
  })
  await run('切会话后迟到流不串入，切换本身不取消 run', async ({ chat, respond, requests }) => {
    let controller
    let streamSignal
    respond((r) => {
      if (r.url.endsWith('/chat/stream')) {
        streamSignal = r.signal
        return new Response(
          new ReadableStream({
            start(c) {
              controller = c
            }
          })
        )
      }
      return json({})
    })
    chat.draft = '执行'
    const sending = chat.sendDraft()
    await flush()
    chat.activeConversationId = 'b'
    controller.enqueue(
      new TextEncoder().encode(
        state(loop(1, 'waiting_host')) +
          event('delta', { delta: '旧回答' }) +
          event('done', { status: 'waiting_host', runId: 'run', loop: loop(1, 'waiting_host') })
      )
    )
    controller.close()
    await sending
    await flush()
    assert.equal(chat.activeAgentRuns.length, 0)
    assert.equal(chat.messages.b.length, 0)
    assert.equal(streamSignal.aborted, false)
    assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 0)
  })
  await run(
    '刷新失败保留 SSE 状态，恢复与重复服务快照无写重放',
    async ({ chat, services, respond, requests }) => {
      respond((r) =>
        r.url.endsWith('/chat/stream')
          ? new Response(
              state(loop(2, 'waiting_host')) +
                event('done', {
                  status: 'waiting_host',
                  runId: 'run',
                  loop: loop(2, 'waiting_host')
                })
            )
          : json({})
      )
      chat.draft = '执行'
      await chat.sendDraft()
      respond(() => json({ message: 'internal diagnostics' }, 503))
      await chat.loadAgentRuns('a')
      assert.equal(chat.activeAgentRuns[0].loop.revision, 2)
      assert(chat.agentRunsError)
      assert(chat.agentRunsError.includes('集成未就绪'))
      assert(!chat.agentRunsError.includes('internal'))
      const writes = requests.filter((r) => r.method !== 'GET').length
      services.applySnapshot(snapshot(2, false))
      services.applySnapshot(snapshot(3))
      services.applySnapshot(snapshot(3))
      await flush()
      assert.equal(requests.filter((r) => r.method !== 'GET').length, writes)
    }
  )
  await run('迟到低 revision done 不能公开最终候选', async ({ chat, respond, requests }) => {
    const current = loop(8, 'waiting_input')
    const stale = loop(7, 'terminal', 'completed', { checkpointId: 'stale' })
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            state(current) +
              event('delta', { delta: '迟到成功', checkpointId: 'stale' }) +
              event('done', { status: 'completed', runId: 'run', loop: stale })
          )
        : json({})
    )
    chat.draft = '执行'
    await chat.sendDraft()
    await flush()
    assert.equal(chat.activeAgentRuns[0].loop.revision, 8)
    assert.equal(chat.activeAgentRuns[0].status, 'waiting_host')
    assert.equal(chat.messages.a.at(-1).content, '')
    assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 0)
  })
  await run(
    '服务 generation 改变后迟到流静默丢弃',
    async ({ chat, services, respond, requests }) => {
      let controller
      respond((r) =>
        r.url.endsWith('/chat/stream')
          ? new Response(
              new ReadableStream({
                start(c) {
                  controller = c
                }
              })
            )
          : json({})
      )
      chat.draft = '执行'
      const sending = chat.sendDraft()
      await flush()
      services.applySnapshot(snapshot(2))
      controller.enqueue(
        new TextEncoder().encode(
          state(loop(1, 'terminal', 'completed')) +
            event('delta', { delta: '旧实例回答' }) +
            event('done', {
              status: 'completed',
              runId: 'run',
              loop: loop(1, 'terminal', 'completed')
            })
        )
      )
      controller.close()
      await sending
      await flush()
      assert.equal(chat.activeAgentRuns.length, 0)
      assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 0)
    }
  )
  await run('服务未就绪零请求，恢复只 GET', async ({ chat, services, respond, requests }) => {
    services.applySnapshot(snapshot(2, false))
    await chat.loadAgentRuns('a')
    await chat.resumeAgentRun('run')
    assert.equal(requests.length, 0)
    respond(() => json({ conversationId: 'a', items: [], nextCursor: null }))
    services.applySnapshot(snapshot(3))
    await chat.loadAgentRuns('a')
    assert(requests.length > 0 && requests.every((r) => r.method === 'GET'))
  })
  await run('切会话可独立发送，旧流 finally 不影响新流', async ({ chat, respond }) => {
    const controllers = new Map()
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            new ReadableStream({
              start(c) {
                controllers.set(r.body.conversationId, c)
              }
            })
          )
        : json({})
    )
    chat.draft = '甲'
    const first = chat.sendDraft()
    await flush()
    chat.activeConversationId = 'b'
    assert.equal(chat.isGenerating, false)
    chat.draft = '乙'
    const second = chat.sendDraft()
    await flush()
    assert.equal(chat.isGenerating, true)
    controllers
      .get('a')
      .enqueue(
        new TextEncoder().encode(
          event('delta', { delta: '旧回答' }) + event('done', { status: 'completed' })
        )
      )
    controllers.get('a').close()
    await first
    assert.equal(chat.isGenerating, true, '旧流结束不能清除新会话的生成状态')
    controllers
      .get('b')
      .enqueue(
        new TextEncoder().encode(
          event('delta', { delta: '新回答' }) + event('done', { status: 'completed' })
        )
      )
    controllers.get('b').close()
    await second
    assert.equal(chat.messages.b.at(-1).content, '新回答')
    assert.equal(chat.isGenerating, false)
  })
  for (const [name, malformed] of [
    ['非法阶段', { ...loop(1, 'running'), phase: 'mystery' }],
    ['非法计数类型', { ...loop(1, 'running'), workSteps: 'not-a-number' }],
    ['非法依赖列表', { ...loop(1, 'running'), pendingJobIds: 'broken' }],
    [
      '缺少必填字段',
      Object.fromEntries(Object.entries(loop(1, 'running')).filter(([key]) => key !== 'modelCalls'))
    ],
    [
      '依赖列表超限',
      { ...loop(1, 'running'), pendingJobIds: Array.from({ length: 129 }, (_, i) => `job-${i}`) }
    ]
  ]) {
    assert.equal(normalizeAgentLoop(malformed), null, name)
    for (const origin of ['message', 'done']) {
      await run(`${origin} ${name} 阻断伪成功正文和持久化`, async ({ chat, respond, requests }) => {
        let signal
        respond((r) => {
          if (!r.url.endsWith('/chat/stream')) return json({})
          signal = r.signal
          return new Response(
            (origin === 'message' ? state(malformed) : state(loop(1, 'running'))) +
              event('delta', { delta: '伪成功', checkpointId: 'invalid' }) +
              event('done', {
                status: 'completed',
                runId: 'run',
                ...(origin === 'done' ? { loop: malformed } : {})
              })
          )
        })
        chat.draft = '执行'
        await chat.sendDraft()
        await flush()
        assert.equal(chat.activeAgentRuns[0].status, 'failed')
        assert.equal(chat.hasPendingAgentRun, false)
        assert(!chat.messages.a.some((message) => message.content.includes('伪成功')))
        assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 0)
        assert(chat.runtimeError.includes('无效状态'))
        assert.equal(signal.aborted, true)
      })
    }
  }
  for (const conflict of ['outcome', 'checkpoint']) {
    await run(`同 revision ${conflict} 冲突禁止公开与写入`, async ({ chat, respond, requests }) => {
      const previous = loop(3, 'terminal', conflict === 'outcome' ? 'blocked' : 'completed', {
        checkpointId: 'original'
      })
      const incoming = loop(3, 'terminal', 'completed', {
        checkpointId: conflict === 'outcome' ? 'original' : 'conflict'
      })
      respond((r) =>
        r.url.endsWith('/chat/stream')
          ? new Response(
              state(previous) +
                event('delta', { delta: '冲突成功正文', checkpointId: incoming.checkpointId }) +
                event('done', { status: 'completed', runId: 'run', loop: incoming })
            )
          : json({})
      )
      chat.draft = '执行'
      await chat.sendDraft()
      await flush()
      assert.equal(chat.activeAgentRuns[0].status, 'failed')
      assert.deepEqual(chat.activeAgentRuns[0].loop, previous)
      assert(!chat.messages.a.some((message) => message.content.includes('冲突成功正文')))
      assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 0)
    })
  }
  await run('同 revision 一致终态允许重复且最终只写一次', async ({ chat, respond, requests }) => {
    const final = loop(3, 'terminal', 'completed', { checkpointId: 'consistent' })
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            state(final) +
              state({ ...final }) +
              event('delta', { delta: '一致的最终答案', checkpointId: 'consistent' }) +
              event('done', { status: 'completed', runId: 'run', loop: { ...final } }) +
              event('done', { status: 'completed', runId: 'run', loop: { ...final } })
          )
        : json({})
    )
    chat.draft = '执行'
    await chat.sendDraft()
    await flush()
    assert.equal(chat.activeAgentRuns[0].status, 'completed')
    assert.equal(chat.messages.a.at(-1).content, '一致的最终答案')
    assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 1)
  })
  await run('候选 delta checkpoint 必须匹配一致的终结状态', async ({ chat, respond, requests }) => {
    const final = loop(3, 'terminal', 'completed', { checkpointId: 'confirmed' })
    respond((r) =>
      r.url.endsWith('/chat/stream')
        ? new Response(
            state(final) +
              event('delta', { delta: '错误票据正文', checkpointId: 'other' }) +
              event('done', { status: 'completed', runId: 'run', loop: final })
          )
        : json({})
    )
    chat.draft = '执行'
    await chat.sendDraft()
    await flush()
    assert.equal(chat.activeAgentRuns[0].status, 'failed')
    assert(!chat.messages.a.some((message) => message.content.includes('错误票据正文')))
    assert.equal(requests.filter((r) => r.body?.role === 'assistant').length, 0)
  })
  for (const origin of ['initial', 'resume']) {
    await run(
      `${origin} 真实 AbortSignal 停止后旧 loop 不阻止新任务`,
      async ({ chat, respond, requests }) => {
        const waiting = loop(origin === 'resume' ? 2 : 1, 'waiting_job', null, {
          pendingJobIds: ['job']
        })
        if (origin === 'resume') {
          respond((r) =>
            r.url.endsWith('/chat/stream')
              ? new Response(
                  state(loop(1, 'waiting_input')) +
                    event('done', {
                      status: 'waiting_host',
                      runId: 'run',
                      loop: loop(1, 'waiting_input')
                    })
                )
              : json({})
          )
          chat.draft = '执行'
          await chat.sendDraft()
        }
        let signal
        respond((r) => {
          if (r.url.endsWith('/agent-runs/run'))
            return json({ id: 'run', conversationId: 'a', status: 'running', loop: waiting })
          if (!r.url.endsWith('/chat/stream') && !r.url.endsWith('/resume/stream')) return json({})
          signal = r.signal
          return new Response(
            new ReadableStream({
              start(controller) {
                controller.enqueue(new TextEncoder().encode(state(waiting)))
                signal.addEventListener('abort', () => controller.error(signal.reason), {
                  once: true
                })
              }
            })
          )
        })
        chat.draft = '执行'
        const running = origin === 'initial' ? chat.sendDraft() : chat.resumeAgentRun('run')
        await flush()
        assert.equal(chat.isGenerating, true)
        chat.stopGeneration()
        assert.equal(signal.aborted, true)
        await running
        await flush()
        assert.equal(chat.isGenerating, false)
        assert.equal(chat.activeAgentRuns[0].status, 'cancelled')
        assert.equal(chat.hasPendingAgentRun, false)
        assert.equal(chat.activeAgentRuns[0].cancelRequested, true)
        assert.deepEqual(chat.activeAgentRuns[0].loop, waiting, '本地停止不伪造服务端 loop 版本')
        assert(
          requests.some((r) => r.method === 'GET' && r.url.endsWith('/agent-runs/run')),
          '停止后只读对账取消结果'
        )
        const cancelled = loop(waiting.revision + 1, 'terminal', 'cancelled')
        respond((r) =>
          r.url.endsWith('/agent-runs/run')
            ? json({ id: 'run', conversationId: 'a', status: 'cancelled', loop: cancelled })
            : json({})
        )
        await chat.refreshAgentRun('run')
        assert.equal(chat.activeAgentRuns[0].cancelRequested, false)
        assert.equal(chat.activeAgentRuns[0].loop.outcome, 'cancelled')
        const chatPosts = requests.filter((r) => r.url.endsWith('/chat/stream')).length
        respond((r) =>
          r.url.endsWith('/chat/stream')
            ? new Response(
                event('delta', { delta: '新任务回答' }) + event('done', { status: 'completed' })
              )
            : json({})
        )
        chat.draft = '开始新任务'
        await chat.sendDraft()
        await flush()
        assert.equal(requests.filter((r) => r.url.endsWith('/chat/stream')).length, chatPosts + 1)
        assert.equal(chat.messages.a.at(-1).content, '新任务回答')
      }
    )
  }
  const validLoop = loop(1, 'running')
  for (const key of Object.keys(validLoop)) {
    const incomplete = { ...validLoop }
    delete incomplete[key]
    assert.equal(normalizeAgentLoop(incomplete), null, `缺少必填字段 ${key} 必须拒绝`)
  }
  for (const key of ['workSteps', 'modelCalls', 'waitMs', 'activeMs']) {
    for (const invalid of [-1, 0.5, '1', null, Number.MAX_SAFE_INTEGER + 1])
      assert.equal(normalizeAgentLoop({ ...validLoop, [key]: invalid }), null)
  }
  for (const key of [
    'pendingJobIds',
    'pendingApprovalIds',
    'pendingOperationIds',
    'pendingChangeIds'
  ]) {
    assert.equal(normalizeAgentLoop({ ...validLoop, [key]: [123] }), null)
    assert.equal(normalizeAgentLoop({ ...validLoop, [key]: [''] }), null)
  }
  assert.equal(normalizeAgentLoop({ ...validLoop, code: {} }), null)
  assert.equal(normalizeAgentLoop({ ...validLoop, checkpointId: 123 }), null)
  assert(
    normalizeAgentLoop({
      ...validLoop,
      pendingJobIds: Array.from({ length: 128 }, (_, i) => `job-${i}`)
    })
  )
} finally {
  hook.deregister()
}
console.log(`agent loop tests passed: ${cases} real-store cases`)
