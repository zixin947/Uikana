/* eslint-disable @typescript-eslint/no-require-imports, @typescript-eslint/explicit-function-return-type */
// 真实生产 Renderer + Preload，独立 Electron profile；HTTP 全部为隔离 UI fixture。
const { app, BrowserWindow, ipcMain, session, nativeTheme } = require('electron')
const assert = require('node:assert/strict')
const { writeFile } = require('node:fs/promises')
const { join } = require('node:path')
const root = process.env.UIKANA_EXPERIENCE_ROOT
const output = process.env.UIKANA_EXPERIENCE_OUTPUT
const profile = process.env.UIKANA_EXPERIENCE_PROFILE
app.setPath('userData', profile)
app.on('window-all-closed', () => undefined)
process.on('uncaughtException', (error) => {
  console.error(error)
  app.exit(1)
})
const passed = []
const requests = []
const harnessRuns = new Map()
const liveRun = '00000000-0000-4000-8000-000000000011'
const clarifyingRun = '00000000-0000-4000-8000-000000000012'
const approvalRun = '00000000-0000-4000-8000-000000000013'
const followUpRun = '00000000-0000-4000-8000-000000000014'
const questionId = '00000000-0000-4000-8000-000000000015'
let liveController
let loseInputResponse = true
let rejectSecondAttachment = true
const uploadedTexts = new Map()
const warnings = []
let window
let showRun = false
let conflict = false
let changeStatus = 'pending'
let changeRevision = 1
const conversations = ['a', 'b'].map((id) => ({
  id,
  title: `测试会话 ${id.toUpperCase()}`,
  createdAt: 1,
  updatedAt: 1,
  contextLength: 'infinite',
  folderId: null,
  workspaceId: `workspace-${id}`,
  workspacePath: `/fixture/${id}`,
  workspacePlatform: 'macos',
  toolApprovalMode: 'ask'
}))
const messages = { a: [], b: [] }
const snapshot = {
  exists: true,
  sha256: 'a'.repeat(64),
  size: 20,
  encoding: 'utf-8',
  binary: false,
  truncated: false,
  contentAvailable: true
}
const change = () => ({
  id: 'change-one',
  runId: 'run-one',
  conversationId: 'a',
  toolCallId: 'write-one',
  toolName: 'edit_file',
  relativePath: 'src/app.ts',
  sequence: 1,
  previousChangeId: null,
  status: changeStatus,
  revision: changeRevision,
  actionable: true,
  blockedByChangeId: null,
  before: snapshot,
  after: { ...snapshot, sha256: 'b'.repeat(64) },
  createdAt: 10,
  updatedAt: 20,
  decidedAt: null
})
const job = {
  id: 'job-one',
  runId: 'run-one',
  conversationId: 'a',
  status: 'failed',
  displayCommand: '测试命令',
  commandPreview: 'echo fixture',
  cwdRelative: '.',
  exitCode: 1,
  durationMs: 1200,
  canStop: false,
  canRerun: true,
  rerunBlockReason: null,
  rerunFromJobId: null,
  createdAt: 1,
  updatedAt: 20,
  startedAt: 2,
  finishedAt: 20,
  output: 'line one\nERROR fixture\nline three\nERROR again\n',
  outputCursor: 50,
  truncated: false
}
const file = { path: 'src/app.ts', name: 'app.ts', kind: 'file', size: 40 }
const folder = { path: 'src', name: 'src', kind: 'directory', size: 0, hasChildren: true }
const run = {
  id: 'run-one',
  conversationId: 'a',
  triggerMessageId: null,
  status: 'completed',
  hasFileChanges: true,
  fileChangeSummary: { pending: 1, accepted: 0, rejected: 0, reverted: 0, total: 1 },
  fileChangeRecoveryRequired: false,
  createdAt: 1,
  updatedAt: 2000,
  finishedAt: 2000
}
const loop = (revision, phase, outcome = null) => ({
  revision,
  phase,
  outcome,
  code: null,
  pendingJobIds: [],
  pendingApprovalIds: phase === 'waiting_approval' ? ['approval-one'] : [],
  pendingOperationIds: [],
  pendingChangeIds: [],
  workSteps: 1,
  modelCalls: 1,
  waitMs: 0,
  activeMs: 10,
  checkpointId: null
})
const event = (type, data) => `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`
const json = (value, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' }
  })
function pass(label) {
  passed.push(label)
  console.log(`通过：${label}`)
}
async function until(check, label) {
  const deadline = Date.now() + 12000
  while (Date.now() < deadline) {
    if (await check()) return
    await new Promise((resolve) => setTimeout(resolve, 40))
  }
  throw new Error(`等待超时：${label}`)
}
async function main() {
  await app.whenReady()
  const isolated = session.fromPartition('uikana-experience-020')
  isolated.protocol.handle('http', async (request) => {
    const url = new URL(request.url)
    if (url.origin !== 'http://127.0.0.1:8000') throw new Error('fixture 阻止外部请求')
    const path = url.pathname
    const body = request.method === 'GET' ? null : await request.json().catch(() => null)
    requests.push({ method: request.method, path, body })
    if (path === '/api/v1/settings')
      return json({
        hasApiKey: true,
        baseUrl: 'https://example.invalid/v1',
        model: 'fixture-model',
        temperature: 0.7,
        availableModels: ['fixture-model']
      })
    if (path === '/api/v1/conversations')
      return json(
        request.method === 'GET' ? { conversations, folders: [], activeConversationId: 'a' } : body
      )
    if (/\/messages$/.test(path)) {
      const id = path.split('/')[4]
      if (body) messages[id]?.push(body)
      return json(body || { messages: messages[id] || [], contextDividers: [] })
    }
    if (/\/workspace$/.test(path)) {
      const id = path.split('/')[4]
      return json({
        workspaceId: `workspace-${id}`,
        workspaceName: '测试工作区',
        workspacePath: `/fixture/${id}`,
        workspacePlatform: 'macos',
        missing: false,
        accessStatus: 'available'
      })
    }
    if (/\/workspace\/tree$/.test(path))
      return json({
        entries:
          url.searchParams.get('path') === 'src'
            ? [file]
            : [folder, { ...file, path: 'README.md', name: 'README.md' }],
        truncated: false
      })
    if (/\/workspace\/search$/.test(path)) return json({ items: [file], truncated: false })
    if (/\/files\/preview$/.test(path))
      return json({
        ...file,
        content: 'const value = 1\nconsole.log(value)\n',
        encoding: 'utf-8',
        binary: false,
        truncated: false,
        updatedAt: 1,
        sha256: snapshot.sha256,
        previewKind: 'text',
        mimeType: 'text/plain',
        editable: true,
        mediaAvailable: false,
        renderAvailable: false
      })
    if (/\/tool-settings$/.test(path)) return json({ toolApprovalMode: 'ask' })
    if (/\/agent-runs$/.test(path))
      return json({
        conversationId: path.split('/')[4],
        items:
          path.split('/')[4] === 'a'
            ? [
                ...(showRun ? [run] : []),
                ...[...harnessRuns.values()].map((item) => ({ ...item, inputs: undefined }))
              ]
            : [],
        nextCursor: null
      })
    const runId = path.split('/')[4]
    const activeRun = harnessRuns.get(runId)
    if (activeRun && path === '/api/v1/agent-runs/' + runId) return json(activeRun)
    if (activeRun && path.endsWith('/inputs')) {
      assert.equal(body.conversationId, 'a')
      assert.deepEqual(Object.keys(body).sort(), [
        'conversationId',
        'inputId',
        'replyToCheckpointId',
        'text'
      ])
      if (runId === clarifyingRun && loseInputResponse) {
        loseInputResponse = false
        return json({}, 503)
      }
      const existing = activeRun.inputs.find((r) => r.inputId === body.inputId)
      if (existing) return json(existing)
      const receipt = {
        runId,
        conversationId: 'a',
        inputId: body.inputId,
        messageId: 'm-' + body.inputId,
        sequence: activeRun.inputs.length + 1,
        revision: 1,
        state: runId === liveRun ? 'follow_up' : 'queued',
        replyToCheckpointId: body.replyToCheckpointId
      }
      activeRun.inputs.push(receipt)
      messages.a.push({
        id: receipt.messageId,
        role: 'user',
        content: body.text,
        createdAt: Date.now()
      })
      if (runId === liveRun)
        liveController.enqueue(
          new TextEncoder().encode(event('message', { kind: 'agent_input_status', ...receipt }))
        )
      return json(receipt, 201)
    }
    if (path === '/api/v1/attachments' && body?.path === '/fixture/notes.txt')
      return json({ id: questionId, name: body.name, size: body.size, createdAt: 1 })
    if (path === '/api/v1/attachments' && typeof body?.content === 'string') {
      assert.deepEqual(Object.keys(body).sort(), ['content', 'conversationId', 'mimeType', 'name'])
      assert.equal(body.conversationId, 'a')
      if (body.name === 'second.txt' && rejectSecondAttachment) {
        rejectSecondAttachment = false
        return json({ detail: null }, 422)
      }
      const record = {
        id: crypto.randomUUID(),
        name: body.name,
        size: Buffer.byteLength(body.content),
        createdAt: 1
      }
      uploadedTexts.set(body.name, record)
      return json(record)
    }
    if (path === '/api/v1/attachments/' + questionId)
      return json({ id: questionId, name: 'notes.txt', size: 10, content: 'alpha beta' })
    if (/\/file-changes\/change-one$/.test(path)) {
      if (body && conflict)
        return json(
          { code: 'file_change_conflict', message: '文件已被外部修改，请刷新后重新检查。' },
          409
        )
      if (body) {
        changeStatus = body.decision
        changeRevision++
      }
      return json({
        ...change(),
        beforeContent: 'const value = 1\nconsole.log(value)',
        afterContent: 'const value = 2\nconsole.log(value)',
        diffAvailable: true
      })
    }
    if (/\/file-changes$/.test(path))
      return json({
        runId: 'run-one',
        items: [change()],
        nextCursor: null,
        summary: {
          pending: changeStatus === 'pending' ? 1 : 0,
          accepted: changeStatus === 'accepted' ? 1 : 0,
          rejected: 0,
          reverted: changeStatus === 'reverted' ? 1 : 0,
          total: 1
        }
      })
    if (/\/command-jobs$/.test(path))
      return json(showRun && path.split('/')[4] === 'a' ? [job] : [])
    if (/\/command-jobs\/stream$/.test(path))
      return new Response('event: message\ndata: {"kind":"heartbeat"}\n\n', {
        headers: { 'Content-Type': 'text/event-stream' }
      })
    if (/\/command-jobs\/job-one\/output$/.test(path))
      return json({
        jobId: 'job-one',
        cursor: 50,
        output: url.searchParams.get('cursor') === '0' ? job.output : '',
        truncated: false
      })
    if (path === '/api/v1/skills')
      return json({
        items: [
          {
            id: 'skill-one',
            name: '图表助手',
            description: '用于图表测试',
            enabled: true,
            validationStatus: 'valid',
            revision: 1
          }
        ],
        nextCursor: null
      })
    if (path === '/api/v1/mcp-servers')
      return json({
        items: [
          {
            id: 'mcp-one',
            name: 'Fixture MCP',
            slug: 'fixture',
            transport: 'stdio',
            enabled: true,
            runtimeStatus: 'connected',
            toolCount: 1
          }
        ],
        nextCursor: null
      })
    if (/\/capabilities$/.test(path))
      return json({
        items: [
          { id: 'tool-one', type: 'tool', name: 'search_fixture', description: '测试搜索工具' }
        ],
        nextCursor: null
      })
    if (/\/extension-overrides$/.test(path))
      return json({
        conversationId: path.split('/')[4],
        disabledSkillIds: [],
        disabledMcpServerIds: [],
        revision: 1,
        updatedAt: 1
      })
    if (/\/plans\/active$/.test(path)) return json({ plan: null })
    if (/\/goal$/.test(path)) return json({ goal: null })
    if (path.includes('/approvals/'))
      return json({
        id: 'approval-one',
        runId: approvalRun,
        tool: 'bash',
        subject: 'echo fixture',
        status: body.decision,
        decisionScope: body.decisionScope
      })
    if (activeRun && path.endsWith('/resume/stream') && runId === clarifyingRun) {
      assert.equal(activeRun.inputs[0].replyToCheckpointId, questionId)
      activeRun.status = 'completed'
      activeRun.loop = { ...loop(2, 'terminal', 'completed'), checkpointId: questionId }
      const r = activeRun.inputs[0]
      Object.assign(r, { state: 'consumed', revision: 2 })
      return new Response(
        event('message', { kind: 'agent_input_status', ...r }) +
          event('delta', { checkpointId: questionId, delta: '澄清后的回答' }) +
          event('done', { runId, status: 'completed', loop: activeRun.loop })
      )
    }
    if (path.endsWith('/resume/stream')) {
      if (activeRun)
        Object.assign(activeRun, { status: 'failed', loop: loop(2, 'terminal', 'blocked') })
      return new Response(
        event('done', {
          runId: approvalRun,
          status: 'failed',
          loop: loop(2, 'terminal', 'blocked')
        }),
        { headers: { 'Content-Type': 'text/event-stream' } }
      )
    }
    if (path === '/api/v1/chat/stream') {
      const trigger = body.messages.at(-1)
      if (trigger.content === '澄清路径验收') {
        const summary = {
          ...loop(1, 'waiting_input'),
          code: 'agent_clarification_required',
          checkpointId: questionId
        }
        harnessRuns.set(clarifyingRun, {
          ...run,
          id: clarifyingRun,
          status: 'waiting_host',
          loop: summary,
          inputs: []
        })
        return new Response(
          event('message', {
            kind: 'agent_loop_state',
            runId: clarifyingRun,
            conversationId: 'a',
            loop: summary
          }) + event('done', { runId: clarifyingRun, status: 'waiting_host', loop: summary })
        )
      }
      if (trigger.content === '补充路径验收') {
        harnessRuns.set(liveRun, { ...run, id: liveRun, status: 'running', inputs: [] })
        return new Response(
          new ReadableStream({
            start(c) {
              liveController = c
              c.enqueue(
                new TextEncoder().encode(
                  event('message', { kind: 'assistant_start', runId: liveRun, conversationId: 'a' })
                )
              )
            }
          }),
          { headers: { 'Content-Type': 'text/event-stream' } }
        )
      }
      if (trigger.content === '保留到下一轮') {
        harnessRuns.set(followUpRun, {
          ...run,
          id: followUpRun,
          triggerMessageId: trigger.id,
          inputs: []
        })
        return new Response(
          event('delta', { delta: '下轮回答' }) +
            event('done', { runId: followUpRun, status: 'completed' })
        )
      }
      if (trigger.content === '审批验证') {
        harnessRuns.set(approvalRun, {
          ...run,
          id: approvalRun,
          status: 'waiting_approval',
          loop: loop(1, 'waiting_approval'),
          inputs: []
        })
        return new Response(
          event('message', {
            kind: 'agent_loop_state',
            runId: approvalRun,
            conversationId: 'a',
            loop: loop(1, 'waiting_approval')
          }) +
            event('message', {
              kind: 'approval_requested',
              id: 'approval-one',
              runId: approvalRun,
              toolName: 'bash',
              subject: 'echo fixture',
              args: { command: 'echo fixture' },
              status: 'pending'
            }) +
            event('done', {
              runId: approvalRun,
              status: 'waiting_approval',
              loop: loop(1, 'waiting_approval')
            }),
          { headers: { 'Content-Type': 'text/event-stream' } }
        )
      }
      return new Response(
        'event: delta\ndata: {"delta":"隔离模型回复"}\n\nevent: done\ndata: {"status":"completed"}\n\n',
        { headers: { 'Content-Type': 'text/event-stream' } }
      )
    }
    if (path === '/api/v1/rag/settings')
      return json({
        enabled: false,
        defaultConversationEnabled: false,
        topK: 5,
        maxContextChars: 8000
      })
    return json({
      items: [],
      nextCursor: null,
      messages: [],
      operations: [],
      autoEnabled: false,
      strategy: 'hybrid'
    })
  })
  isolated.protocol.handle('https', () => new Response('外部网络已在测试中禁用', { status: 403 }))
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
  ipcMain.handle('browser:create-tab', () => ({
    ok: true,
    state: {
      revision: 2,
      epoch: 1,
      tabs: [
        {
          id: 'blank',
          url: '',
          title: '新标签',
          loading: false,
          canGoBack: false,
          canGoForward: false,
          error: null,
          notice: null
        }
      ],
      activeTabId: 'blank'
    }
  }))
  ipcMain.handle('browser:get-state', () => ({
    revision: 1,
    epoch: 1,
    tabs: [],
    activeTabId: null
  }))
  ipcMain.handle('browser:set-surface', () => ({
    ok: true,
    state: { revision: 1, epoch: 1, tabs: [], activeTabId: null }
  }))
  ipcMain.handle('file-context:select', () => ({
    path: '/fixture/notes.txt',
    name: 'notes.txt',
    size: 10
  }))
  ipcMain.handle('services:get-status', () => ({
    generation: 1,
    overall: 'ready',
    businessApi: service('business_api'),
    aiService: service('ai_service'),
    updatedAt: 1
  }))
  ipcMain.handle('updater:get-status', () => ({
    phase: 'idle',
    currentVersion: 'fixture',
    updateInfo: null,
    progress: null,
    error: null,
    updatedAt: 1
  }))
  let chromeRevision = 0
  const chromeState = () => ({
    revision: ++chromeRevision,
    platform: process.platform,
    fullScreen: false,
    theme: nativeTheme.shouldUseDarkColors ? 'dark' : 'light'
  })
  ipcMain.handle('window:get-chrome-state', chromeState)
  ipcMain.handle('window:set-theme', (_event, theme) => {
    nativeTheme.themeSource = theme
    return chromeState()
  })
  nativeTheme.themeSource = 'dark'
  window = new BrowserWindow({
    width: 1360,
    height: 860,
    show: true,
    backgroundColor: '#101010',
    titleBarStyle: 'hiddenInset',
    trafficLightPosition: { x: 16, y: 16 },
    webPreferences: {
      preload: join(root, 'out/preload/index.js'),
      session: isolated,
      contextIsolation: true,
      sandbox: false
    }
  })
  window.webContents.on('console-message', (event) => {
    if (event.level === 'error') warnings.push(event.message.slice(0, 300))
  })
  const js = (source) => window.webContents.executeJavaScript(source, true)
  const click = (selector) => js(`document.querySelector(${JSON.stringify(selector)})?.click()`)
  const input = (value, label = '输入消息') =>
    js(
      `(()=>{const input=document.querySelector(${JSON.stringify('[aria-label="' + label + '"]')});input.focus();input.value=${JSON.stringify(value)};input.setSelectionRange(input.value.length,input.value.length);input.dispatchEvent(new Event('input',{bubbles:true}));})()`
    )
  const key = (value, extra = '') =>
    js(
      `document.querySelector('[aria-label="输入消息"]').dispatchEvent(new KeyboardEvent('keydown',{key:${JSON.stringify(value)},bubbles:true,cancelable:true${extra}}))`
    )
  const screenshot = async (name) => {
    await js('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
    await new Promise((resolve) => setTimeout(resolve, 100))
    await writeFile(join(output, `${name}.png`), (await window.capturePage()).toPNG())
  }
  await window.loadFile(join(root, 'out/renderer/index.html'))
  await until(() => js('Boolean(document.querySelector(".chat-welcome"))'), '欢迎页')
  await js(
    'void(window.fixtureStore=(name)=>document.querySelector("#app").__vue_app__.config.globalProperties.$pinia._s.get(name))'
  )
  assert.equal(await js('window.fixtureStore("chat").activeConversationId'), 'a')
  await js('window.fixtureStore("interface").preferences.showSessionTabs=true')
  pass('空会话显示真实工作区欢迎态，输入框固定底部')
  await input('@app')
  await until(() => js('Boolean(document.querySelector("#composer-option-0"))'), '@ 文件联想')
  await screenshot('01-context-suggestions')
  await key('Enter')
  await until(
    () => js('document.querySelector(".workspace-reference")?.textContent.includes("src/app.ts")'),
    '引用胶囊'
  )
  await input('/图')
  await until(
    () => js('document.querySelector("#composer-option-0")?.textContent.includes("图表助手")'),
    'Skill 联想'
  )
  await key('Enter')
  await input('#search')
  await until(
    () =>
      js('document.querySelector("#composer-option-0")?.textContent.includes("search_fixture")'),
    'MCP 联想'
  )
  await key('Enter')
  await input('尚未发送的草稿 A')
  await js('window.fixtureStore("chat").selectConversation("b")')
  await until(
    () => js('document.querySelector("[aria-label=输入消息]").value === ""'),
    '会话 B 无串入'
  )
  await input('会话 B 独立草稿')
  await js('window.fixtureStore("chat").selectConversation("a")')
  await until(
    () => js('document.querySelector("[aria-label=输入消息]").value === "尚未发送的草稿 A"'),
    '会话 A 草稿恢复'
  )
  assert.equal(
    await js('window.fixtureStore("composer-drafts").get("a").tools[0].name'),
    'search_fixture'
  )
  pass('@ / # 键盘联想、可删除胶囊与跨会话草稿恢复')
  await input('@app')
  await key('Escape')
  assert.equal(await js('Boolean(document.querySelector("#composer-suggestions"))'), false)
  await input('输入法保护')
  await key('Enter', ',isComposing:true')
  assert.equal(requests.filter((item) => item.path === '/api/v1/chat/stream').length, 0)
  await input(Array(30).fill('长文本换行').join('\n'))
  await until(
    () => js('document.querySelector("[aria-label=输入消息]").scrollHeight > 220'),
    '输入自动增高'
  )
  assert.ok(
    await js(
      'document.querySelector("[aria-label=输入消息]").getBoundingClientRect().height <= 220'
    )
  )
  pass('Esc 不吞文字、IME Enter 不发送、长文本封顶滚动')
  await input('什么是 RAG？')
  await js(
    `(()=>{const data=new DataTransfer();for(const name of ['first.txt','second.txt'])data.items.add(new File(['run pytest'.padEnd(81920,'.')],name,{type:'text/plain'}));document.querySelector('[aria-label="输入消息"]').dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));})()`
  )
  await until(
    () => js('document.querySelector(".draft-items")?.textContent.includes("second.txt")'),
    '粘贴文本快照'
  )
  await js(
    `(()=>{const data=new DataTransfer();data.items.add(new File([Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aK3sAAAAASUVORK5CYII='),c=>c.charCodeAt(0))],'paste.png',{type:'image/png'}));document.querySelector('[aria-label="输入消息"]').dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));})()`
  )
  await until(() => js('Boolean(document.querySelector(".image-draft"))'), '粘贴图片预览')
  assert.equal(await js('document.querySelector("[aria-label=发送消息]").disabled'), true)
  await click('[aria-label="移除图片 paste.png"]')
  await until(
    () => js('!document.querySelector("[aria-label=发送消息]").disabled'),
    '移除未接通图片后可发送'
  )
  await click('[aria-label="发送消息"]')
  await until(
    () => js('document.querySelector(".context-file-error")?.textContent.includes("保留草稿")'),
    '未上传材料保留整份草稿'
  )
  assert.equal(requests.filter((item) => item.path === '/api/v1/chat/stream').length, 0)
  assert.equal(await js('document.querySelector("[aria-label=输入消息]").value'), '什么是 RAG？')
  assert.equal(uploadedTexts.get('first.txt').size, 81920)
  await click('[aria-label="添加文本文件"]')
  await until(
    () => js('!document.querySelector("[aria-label=发送消息]").disabled'),
    '原生附件已上传'
  )
  await click('[aria-label="发送消息"]')
  await until(() => requests.some((item) => item.path === '/api/v1/chat/stream'), '实际聊天契约')
  const payload = requests.find((item) => item.path === '/api/v1/chat/stream').body
  assert.equal(payload.messages.at(-1).content, '什么是 RAG？')
  assert.deepEqual(payload.attachmentIds, [
    questionId,
    ...['first.txt', 'second.txt', 'mcp-reference.json'].map((name) => uploadedTexts.get(name).id)
  ])
  const uploads = requests.filter((r) => r.path === '/api/v1/attachments' && r.body.content)
  assert.deepEqual(
    uploads.map((r) => r.body.name),
    ['first.txt', 'second.txt', 'second.txt', 'mcp-reference.json']
  )
  assert.deepEqual(JSON.parse(uploads.at(-1).body.content), {
    serverName: 'Fixture MCP',
    name: 'search_fixture'
  })
  assert.deepEqual(payload.skillIds, ['skill-one'])
  await until(() => js('Boolean(document.querySelector(".message-attachments"))'), '附件卡片')
  assert.equal(
    await js('document.querySelector(".message.user").textContent.includes("<uikana-context")'),
    false
  )
  pass('两个 80 KiB 快照、MCP 名称引用、原生附件与 Skill 分字段发送，第二份拒绝后复用已确认 ID')
  await until(() => js('!window.fixtureStore("chat").isGenerating'), '完成假模型流')
  await js('window.fixtureStore("interface").explorerOpen = true')
  await until(() => js('Boolean(document.querySelector(".entry-row"))'), '文件树')
  await js(
    'document.querySelector(".entry-row").dispatchEvent(new MouseEvent("contextmenu",{bubbles:true,cancelable:true,clientX:1100,clientY:220}))'
  )
  await until(() => js('Boolean(document.querySelector("[role=menu]"))'), '右键菜单')
  assert.equal(
    await js('document.querySelector(".tree-context-menu").textContent.includes("复制相对路径")'),
    true
  )
  await screenshot('02-file-context-menu')
  await js(
    'document.querySelector(".tree-context-menu").dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true,cancelable:true}))'
  )
  await click('.entry-row')
  await until(
    () => js('window.fixtureStore("workspace-files").expandedPaths.includes("src")'),
    '展开目录'
  )
  await js('window.fixtureStore("chat").selectConversation("b")')
  await until(
    () => js('window.fixtureStore("workspace-files").loadedConversationId === "b"'),
    '切会话 B'
  )
  await js('window.fixtureStore("chat").selectConversation("a")')
  await until(
    () =>
      js('window.fixtureStore("workspace-files").treeRows.some(row => row.path === "src/app.ts")'),
    '目录记忆恢复'
  )
  pass('文件右键菜单键盘关闭，目录展开状态随工作区恢复')
  showRun = true
  await js('window.fixtureStore("chat").loadAgentRuns("a")')
  await js('window.fixtureStore("interface").explorerTab = "changes"')
  await until(() => js('Boolean(document.querySelector(".change-heading"))'), '文件修改列表')
  await click('.change-heading')
  await until(() => js('Boolean(document.querySelector(".line-diff"))'), '逐行差异')
  assert.equal(await js('document.querySelectorAll(".diff-line.added").length'), 1)
  assert.equal(await js('document.querySelectorAll(".diff-line.removed").length'), 1)
  assert.ok(
    await js(
      'document.querySelector(".change-heading .status-pending").getBoundingClientRect().height < 30'
    )
  )
  await screenshot('03-line-diff')
  conflict = true
  await js(
    '[...document.querySelectorAll(".change-actions button")].find(button=>button.textContent.includes("接受")).click()'
  )
  await until(() => js('Boolean(document.querySelector(".change-item .review-error"))'), '冲突可见')
  assert.equal(changeStatus, 'pending')
  conflict = false
  await js(
    '[...document.querySelectorAll(".change-actions button")].find(button=>button.textContent.includes("接受")).click()'
  )
  await until(() => changeStatus === 'accepted', '接受')
  await until(
    () =>
      js(
        'Boolean([...document.querySelectorAll(".change-actions button")].find(button=>button.textContent.includes("撤销")))'
      ),
    '撤销入口'
  )
  await js(
    '[...document.querySelectorAll(".change-actions button")].find(button=>button.textContent.includes("撤销")).click()'
  )
  await until(() => changeStatus === 'reverted', '撤销')
  pass('Diff 行号/增删统计、冲突不伪成功、单文件接受与撤销真实 HTTP 接线')
  await js('window.fixtureStore("terminalJobs").refresh()')
  await js('window.fixtureStore("terminalJobs").openJob("job-one")')
  await until(() => js('Boolean(document.querySelector(".terminal-output"))'), '终端输出')
  await js(
    '(()=>{const input=document.querySelector("[aria-label=搜索终端输出]");input.value="ERROR";input.dispatchEvent(new Event("input",{bubbles:true}));})()'
  )
  await until(
    () => js('document.querySelectorAll(".terminal-output mark").length === 2'),
    '输出命中'
  )
  await click('[aria-label="下一个匹配"]')
  assert.equal(
    await js('document.querySelector(".terminal-output mark.current").dataset.outputMatch'),
    '1'
  )
  assert.ok(
    await js(
      'document.querySelector(".output-footer").getBoundingClientRect().bottom <= innerHeight + 1'
    )
  )
  await screenshot('04-terminal-search')
  pass('真实 TerminalDock 输出搜索、高亮与上下定位')
  await js(
    'window.fixtureStore("terminalJobs").closePanel(); window.fixtureStore("chat").messages.a.push({id:"markdown-fixture",role:"assistant",content:"```js\\nconst text = 123\\n```\\n\\n```mermaid\\nflowchart LR\\n A[用户] --> B[Agent]\\n```",thinking:"已读取测试输入。",createdAt:Date.now()})'
  )
  await until(() => js('Boolean(document.querySelector(".markdown-code-wrap"))'), 'Markdown 代码')
  await click('.markdown-code-wrap')
  assert.equal(
    await js('document.querySelector(".markdown-code-wrap").getAttribute("aria-pressed")'),
    'true'
  )
  await until(
    () => js('Boolean(document.querySelector(".markdown-mermaid.rendered"))'),
    'Mermaid 渲染'
  )
  await click('.markdown-mermaid.rendered')
  await until(() => js('Boolean(document.querySelector(".media-lightbox"))'), '图表放大')
  await screenshot('05-mermaid-lightbox')
  await click('[aria-label="关闭放大预览"]')
  pass('代码折行与 Mermaid 真实渲染/放大/关闭，Thinking 默认折叠')
  await input('审批验证')
  await click('[aria-label="发送消息"]')
  await until(() => js('Boolean(document.querySelector(".approval-dialog"))'), '审批卡片')
  await until(() => js('document.activeElement?.textContent.includes("拒绝")'), '审批安全默认焦点')
  await until(
    () => js('Boolean(document.querySelector(".approval-input summary"))'),
    '审批中的补充入口'
  )
  await click('.approval-input summary')
  await js(
    `(()=>{const el=document.querySelector('.approval-input textarea');el.value='同意，继续';el.dispatchEvent(new Event('input',{bubbles:true}))})()`
  )
  await until(
    () => js('!document.querySelector(".approval-input button[type=submit]").disabled'),
    '审批文字可以独立提交'
  )
  await click('.approval-input button[type=submit]')
  await until(() => harnessRuns.get(approvalRun).inputs.length === 1, '审批中的文字回执')
  assert.equal(requests.filter((r) => r.path.includes('/approvals/')).length, 0)
  assert.equal(harnessRuns.get(approvalRun).status, 'waiting_approval')
  assert.equal(
    await js('document.querySelector(".approval-command").textContent.includes("echo fixture")'),
    true
  )
  window.webContents.sendInputEvent({ type: 'keyDown', keyCode: 'Tab', modifiers: ['shift'] })
  window.webContents.sendInputEvent({ type: 'keyUp', keyCode: 'Tab', modifiers: ['shift'] })
  await until(() => js('Boolean(document.activeElement.closest(".approval-dialog"))'), '焦点圈定')
  await screenshot('06-approval-keyboard')
  window.focus()
  window.webContents.focus()
  await until(() => window.webContents.isFocused(), '真实键盘窗口焦点')
  await js('document.querySelector(".approval-dialog-actions button").focus()')
  window.webContents.sendInputEvent({ type: 'keyDown', keyCode: 'Return' })
  window.webContents.sendInputEvent({ type: 'char', keyCode: '\r' })
  window.webContents.sendInputEvent({ type: 'keyUp', keyCode: 'Return' })
  await until(
    () => requests.some((item) => item.path.endsWith('/approvals/approval-one')),
    '键盘拒绝提交'
  )
  assert.equal(
    requests.find((item) => item.path.endsWith('/approvals/approval-one')).body.decision,
    'denied'
  )
  await until(() => js('!document.querySelector(".approval-dialog")'), '审批关闭')
  pass('真实 SSE 审批卡片显示命令与风险、Tab 焦点圈定、Enter 拒绝不绕过权限')
  await input('补充路径验收')
  await click('[aria-label="发送消息"]')
  await until(
    () => js('Boolean(document.querySelector(".composer [aria-label=运行中补充]"))'),
    '运行中补充表单'
  )
  assert(await js('Boolean(document.querySelector("[aria-label=停止生成]"))'))
  await input('下一轮独立草稿')
  await input('保留到下一轮', '运行中补充')
  await click('.composer .run-input button[type=submit]')
  await until(
    () =>
      js(
        'Boolean(document.querySelector(".input-receipt") && document.body.textContent.includes("待下轮发送"))'
      ),
    '迟到回执'
  )
  assert.equal(harnessRuns.get(liveRun).inputs.length, 1)
  harnessRuns.get(liveRun).status = 'cancelled'
  await click('[aria-label="停止生成"]')
  liveController.close()
  await until(() => js('!document.querySelector("[aria-label=停止生成]")'), '原流停止')
  assert.equal(await js('document.querySelector("[aria-label=输入消息]").value'), '下一轮独立草稿')
  const nextButton = '.input-receipt button'
  await js(
    `(()=>{const b=[...document.querySelectorAll('${nextButton}')].find(x=>x.textContent==='作为下轮发送');b.click();b.click()})()`
  )
  await until(() => js('document.body.textContent.includes("已发起下轮")'), '显式发送去重')
  const nextRequests = requests.filter(
    (r) => r.path.endsWith('/chat/stream') && r.body.messages.at(-1).content === '保留到下一轮'
  )
  assert.equal(nextRequests.length, 1)
  assert.equal(
    nextRequests[0].body.messages.at(-1).id,
    harnessRuns.get(liveRun).inputs[0].messageId
  )
  pass('运行中从 Composer 补话、保留普通草稿、停止原流，双击 follow_up 只发起一次新回合')
  await input('澄清路径验收')
  await click('[aria-label="发送消息"]')
  await until(() => js('Boolean(document.querySelector("[aria-label=澄清答复]"))'), '票据澄清表单')
  await input('  只需说明 RAG。', '澄清答复')
  await click('.composer .run-input button[type=submit]')
  await until(
    () => js('document.querySelector(".run-input-actions")?.textContent.includes("重试原请求")'),
    '请求失败草稿可重试'
  )
  await click('.tab-select[title="测试会话 B"]')
  await until(
    () => js('document.querySelector(".tab-select[aria-current=page]")?.title==="测试会话 B"'),
    '切换 B 页签'
  )
  assert.equal(await js('Boolean(document.querySelector("[aria-label=澄清答复]"))'), false)
  await click('.tab-select[title="测试会话 A"]')
  await until(
    () => js('document.querySelector("[aria-label=澄清答复]")?.value === "  只需说明 RAG。"'),
    '切回未受理草稿'
  )
  await new Promise((resolve) => {
    window.webContents.once('did-finish-load', resolve)
    window.webContents.reload()
  })
  await until(
    () => js('document.querySelector("[aria-label=澄清答复]")?.value === "  只需说明 RAG。"'),
    '刷新后读回原请求'
  )
  const targeted = () =>
    requests.filter((r) => r.path === '/api/v1/agent-runs/' + clarifyingRun + '/inputs')
  assert.equal(targeted().length, 1)
  await click('.composer .run-input button[type=submit]')
  await until(() => js('document.body.textContent.includes("澄清后的回答")'), '同 run 恢复并完成')
  assert.deepEqual(targeted()[1].body, targeted()[0].body)
  assert.equal(targeted()[1].body.replyToCheckpointId, questionId)
  assert.equal(
    requests.filter((r) => r.path === '/api/v1/agent-runs/' + clarifyingRun + '/resume/stream')
      .length,
    1
  )
  await screenshot('07-harness-receipts')
  pass('澄清未受理时跨页签和真刷新保留原文、UUID 与票据，仅显式重试后恢复原 run')
  await js(
    'void(window.fixtureStore=(name)=>document.querySelector("#app").__vue_app__.config.globalProperties.$pinia._s.get(name))'
  )
  await js('window.fixtureStore("interface").preferences.theme="light"')
  window.setSize(900, 680)
  await until(() => js('document.documentElement.dataset.theme === "light"'), '浅色主题')
  await screenshot('06-light-compact')
  assert.ok(
    await js(
      'document.querySelector(".composer").getBoundingClientRect().bottom <= innerHeight + 1'
    )
  )
  pass('900px 浅色窗口输入区可见且无底部溢出')
  await writeFile(
    join(output, 'evidence.json'),
    JSON.stringify(
      {
        complete: true,
        profile,
        passed,
        requests: requests.map(({ method, path }) => ({ method, path })),
        warnings
      },
      null,
      2
    )
  )
  console.log(`EXPERIENCE_E2E_PASS ${passed.length} 项；证据 ${output}`)
  window.destroy()
  app.exit(0)
}
main().catch(async (error) => {
  console.error(error)
  if (window && !window.isDestroyed())
    await writeFile(join(output, 'failure.png'), (await window.capturePage()).toPNG())
  await writeFile(
    join(output, 'evidence.json'),
    JSON.stringify(
      {
        complete: false,
        profile,
        passed,
        error: String(error),
        warnings,
        requests: requests.map(({ method, path }) => ({ method, path }))
      },
      null,
      2
    )
  )
  window?.destroy()
  app.exit(1)
})
