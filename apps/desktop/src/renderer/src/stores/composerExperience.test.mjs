/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { effectScope, nextTick, shallowRef } from 'vue'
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

const { useComposerDraftsStore } = await import('./composerDrafts.ts')
const { useExtensionsStore } = await import('./extensions.ts')
const { useChatStore } = await import('./chat.ts')
const { useServicesStore } = await import('./services.ts')
const { useSettingsStore } = await import('./settings.ts')
const { useInterfaceStore } = await import('./interface.ts')
const { useConversationPreferencesStore } = await import('./conversationPreferences.ts')
const { useMessageScroll } = await import('../lib/useMessageScroll.ts')
const { composerTrigger, removeComposerTrigger, contextMessage, parseMessageContext } =
  await import('../lib/composerContext.ts')
const { lineDiff } = await import('../lib/lineDiff.ts')

function fixture() {
  const previousFetch = globalThis.fetch
  const previousWindow = globalThis.window
  const previousStorage = globalThis.localStorage
  const persisted = new Map()
  globalThis.localStorage = {
    getItem: (key) => persisted.get(key) ?? null,
    setItem: (key, value) => persisted.set(key, value)
  }
  const pinia = createPinia()
  setActivePinia(pinia)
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
  useServicesStore().applySnapshot({
    generation: 1,
    overall: 'ready',
    businessApi: service('business_api'),
    aiService: service('ai_service'),
    updatedAt: 1
  })
  useSettingsStore().settings.hasApiKey = true
  const chat = useChatStore()
  chat.conversations = ['a', 'b'].map((id) => ({
    id,
    title: id,
    createdAt: 1,
    updatedAt: 1,
    contextLength: 'infinite',
    folderId: null,
    workspacePath: `/workspace/${id}`
  }))
  chat.messages.a = []
  chat.messages.b = []
  chat.activeConversationId = 'a'
  const requests = []
  globalThis.fetch = async (url, init = {}) => {
    const body = init.body ? JSON.parse(init.body) : null
    requests.push({ url: String(url), body })
    if (String(url).endsWith('/chat/stream'))
      return new Response(
        'event: delta\ndata: {"delta":"回答"}\n\nevent: done\ndata: {"status":"completed"}\n\n'
      )
    if (String(url).endsWith('/attachments'))
      return new Response(
        JSON.stringify({
          id: body.content ? crypto.randomUUID() : 'attachment-fixture',
          name: body.name,
          size: body.content ? new TextEncoder().encode(body.content).length : body.size
        })
      )
    if (/\/attachments\/(one|two)$/.test(String(url))) {
      const id = String(url).split('/').at(-1)
      return new Response(JSON.stringify({ id, name: id + '.txt', size: 1, content: '资料' }))
    }
    return new Response(JSON.stringify({}))
  }
  return {
    chat,
    drafts: useComposerDraftsStore(),
    persisted,
    requests,
    dispose() {
      disposePinia(pinia)
      globalThis.fetch = previousFetch
      globalThis.window = previousWindow
      globalThis.localStorage = previousStorage
    }
  }
}

test('光标中段补全保留后续文字，邮件和 compact 不被联想吞掉', () => {
  const source = '先看 @src/app 后面保留'
  const trigger = composerTrigger(source, '先看 @src/app'.length)
  assert.equal(trigger.kind, '@')
  assert.equal(trigger.query, 'src/app')
  assert.equal(removeComposerTrigger(source, trigger), '先看  后面保留')
  assert.equal(composerTrigger('a@example.com', 13), null)
  assert.equal(composerTrigger('/compact', 8), null)
  assert.equal(composerTrigger('使用 /画图', 6).kind, '/')
  assert.equal(composerTrigger('调用 #search', 10).kind, '#')
})

test('收藏跳转以实际会话为准，跨项目时同步工作区与导航', () => {
  const f = fixture()
  try {
    globalThis.window = { localStorage: globalThis.localStorage }
    const ui = useInterfaceStore()
    const preferences = useConversationPreferencesStore()
    preferences.setStarred('a', true)
    ui.openFavorites()
    assert.equal(f.chat.visibleConversationId, 'a')
    f.chat.selectConversation('b')
    assert.equal(ui.activePage, 'chat')
    assert.equal(f.chat.visibleConversationId, 'b')
    assert.equal(f.chat.activeWorkspace.workspacePath, '/workspace/b')

    preferences.setStarred('b', true)
    ui.openFavorites()
    f.chat.selectConversation('a')
    assert.equal(ui.activePage, 'favorites')
    assert.equal(f.chat.visibleConversationId, 'a')
    preferences.setStarred('a', false)
    assert.equal(f.chat.visibleConversationId, '')
  } finally {
    f.dispose()
  }
})

test('来回切换模式保留各自的会话，工具页返回仍是原模式', () => {
  const f = fixture()
  try {
    globalThis.window = { localStorage: globalThis.localStorage }
    const ui = useInterfaceStore()
    f.chat.conversations.push({ ...f.chat.conversations[0], id: 'pure', mode: 'chat' })
    f.chat.selectConversation('b')
    ui.setAppMode('chat')
    f.chat.restoreModeConversation('chat')
    assert.equal(f.chat.visibleConversationId, 'pure')

    ui.showPage('archived')
    assert.equal(f.chat.visibleConversationId, '')
    ui.returnToConversation()
    assert.equal(ui.activePage, 'chat-mode')
    assert.equal(f.chat.visibleConversationId, 'pure')

    ui.setAppMode('agent')
    f.chat.restoreModeConversation('agent')
    assert.equal(f.chat.visibleConversationId, 'b')
    useConversationPreferencesStore().setPreference('archived', 'b', true)
    f.chat.selectConversation('b')
    assert.equal(f.chat.visibleConversationId, 'b')
    assert.equal(f.chat.activeConversationArchived, true)
    ui.setAppMode('chat')
    f.chat.restoreModeConversation('chat')
    ui.setAppMode('agent')
    f.chat.restoreModeConversation('agent')
    assert.equal(f.chat.visibleConversationId, 'a')
  } finally {
    f.dispose()
  }
})

test('会话草稿、文件与引用独立，切回后保留且改变工作区只清理路径引用', () => {
  const f = fixture()
  try {
    f.chat.draft = '会话 A 草稿'
    f.chat.selectedContextFile = { id: 'a-file', name: 'a.txt', size: 10 }
    f.chat.addWorkspaceReference({ kind: 'file', path: 'src/a.ts', name: 'a.ts' })
    f.chat.activeConversationId = 'b'
    assert.equal(f.chat.draft, '')
    assert.equal(f.chat.selectedContextFile, null)
    assert.equal(f.chat.pendingWorkspaceReferences.length, 0)
    f.chat.draft = '会话 B 草稿'
    f.chat.activeConversationId = 'a'
    assert.equal(f.chat.draft, '会话 A 草稿')
    assert.equal(f.chat.selectedContextFile.id, 'a-file')
    assert.equal(f.chat.pendingWorkspaceReferences[0].path, 'src/a.ts')
    f.chat.conversations[0].workspacePath = '/different-workspace'
    assert.equal(f.chat.pendingWorkspaceReferences.length, 0)
    assert.equal(f.chat.selectedContextFile.id, 'a-file')
  } finally {
    f.dispose()
  }
})

test('跨会话搜索等目标渲染后定位，历史读回和程序滚动不会把它挤出视口', async () => {
  const f = fixture()
  const scope = effectScope()
  const previousCSS = globalThis.CSS
  globalThis.CSS = { escape: (value) => value }
  try {
    const ui = useInterfaceStore()
    let canLocate = false
    const element = {
      scrollHeight: 1000,
      clientHeight: 500,
      scrollTop: 0,
      querySelector(selector) {
        assert.equal(selector, '[data-message-id="target"]')
        return canLocate ? { scrollIntoView: () => (element.scrollTop = 470) } : null
      }
    }
    const rendered = shallowRef([])
    const { onScroll } = scope.run(() => useMessageScroll(shallowRef(element), rendered))
    element.scrollTop = 0
    ui.messageTarget = { conversationId: 'b', messageId: 'target' }
    f.chat.selectConversation('b')
    await nextTick()
    assert.equal(element.scrollTop, 0)
    assert.equal(ui.messageTarget?.messageId, 'target')

    canLocate = true
    rendered.value = [{ id: 'target' }]
    await nextTick()
    assert.equal(element.scrollTop, 470)
    assert.equal(ui.messageTarget, null)
    onScroll()
    rendered.value = [{ id: 'target' }, { id: 'other' }]
    await nextTick()
    assert.equal(element.scrollTop, 470)

    ui.messageTarget = { conversationId: 'b', messageId: 'deleted-target' }
    f.chat.selectConversation('a')
    await nextTick()
    assert.equal(ui.messageTarget, null)
    assert.equal(element.scrollTop, 1000)
  } finally {
    scope.stop()
    globalThis.CSS = previousCSS
    f.dispose()
  }
})

test('导航在重新创建窗口状态后恢复工具页、日期、设置和来时的会话模式', async () => {
  const f = fixture()
  globalThis.window = { localStorage: globalThis.localStorage, removeEventListener: () => {} }
  const ui = useInterfaceStore()
  const anotherWindow = createPinia()
  let restored
  try {
    ui.restoreNavigation('chat')
    assert.equal(ui.activePage, 'chat-mode')
    ui.showPage('calendar')
    ui.calendarView = 'month'
    ui.calendarAnchor = 1797782400000
    ui.settingsPage = 'channels'
    ui.isSettingsOpen = true
    await nextTick()
    restored = useInterfaceStore(anotherWindow)
    restored.restoreNavigation('agent')
    assert.equal(restored.activePage, 'calendar')
    assert.equal(restored.calendarView, 'month')
    assert.equal(restored.calendarAnchor, 1797782400000)
    assert.equal(restored.settingsPage, 'channels')
    assert.equal(restored.isSettingsOpen, true)
    restored.returnToConversation()
    assert.equal(restored.activePage, 'chat-mode')
  } finally {
    restored?.dispose()
    disposePinia(anotherWindow)
    ui.dispose()
    f.dispose()
  }
})

test('侧栏在 860/859、620 和 390 只按当前布局显示，保留宽窗偏好', () => {
  const f = fixture()
  try {
    const ui = useInterfaceStore()
    ui.preferences.sidebarCollapsed = false
    ui.viewportWidth = 860
    assert.equal(ui.compact, false)
    assert.equal(ui.sidebarVisible, true)
    for (const width of [859, 620, 390]) {
      ui.viewportWidth = width
      assert.equal(ui.compact, true)
      assert.equal(ui.sidebarVisible, false)
      ui.toggleSidebar()
      assert.equal(ui.sidebarVisible, true)
      ui.toggleSidebar()
    }
    ui.toggleSidebar()
    ui.explorerOpen = true
    assert.equal(ui.sidebarVisible, false)
    ui.toggleSidebar()
    assert.equal(ui.explorerOpen, false)
    ui.viewportWidth = 860
    assert.equal(ui.sidebarOpen, false)
    assert.equal(ui.sidebarVisible, true)
    ui.toggleSidebar()
    assert.equal(ui.sidebarVisible, false)
    ui.viewportWidth = 859
    ui.toggleSidebar()
    assert.equal(ui.sidebarVisible, true)
    ui.viewportWidth = 860
    assert.equal(ui.sidebarVisible, false)
  } finally {
    f.dispose()
  }
})

test('系统文件选择迟到后仍只绑定原会话，上传带原会话身份', async () => {
  const f = fixture()
  try {
    let resolveFile
    globalThis.window = {
      api: {
        fileContext: {
          selectTextFile: () =>
            new Promise((resolve) => {
              resolveFile = resolve
            })
        }
      }
    }
    const selecting = f.chat.selectContextFile()
    f.chat.activeConversationId = 'b'
    resolveFile({ path: '/fixture/a.txt', name: 'a.txt', size: 4 })
    await selecting
    assert.equal(f.chat.selectedContextFile, null)
    assert.equal(f.drafts.get('a').attachments[0].id, 'attachment-fixture')
    assert.equal(
      f.requests.find((item) => item.url.endsWith('/attachments')).body.conversationId,
      'a'
    )
  } finally {
    f.dispose()
  }
})

test('文本快照和 MCP 引用分别上传，原始文字、Skill 和多附件 ID 分字段发送', async () => {
  const f = fixture()
  try {
    f.chat.draft = '分析这些资料'
    const draft = f.drafts.get('a')
    draft.attachments = [
      { id: 'one', name: 'a.txt', size: 1 },
      { id: 'two', name: 'b.txt', size: 2 }
    ]
    draft.snapshots = [{ id: 's', name: 'pasted.txt', size: 9, content: '文本内容' }]
    draft.tools = [{ id: 't', serverId: 'server', serverName: 'fixture-mcp', name: 'search' }]
    const registry = useExtensionsStore()
    registry.activeConversationId = 'a'
    registry.overridesKnown = true
    registry.skills = [
      { id: 'skill-fixture', name: '资料', enabled: true, validationStatus: 'valid' }
    ]
    registry.toggleConversationSkill('a', 'skill-fixture')
    await f.chat.sendDraft()
    const uploads = f.requests.filter((r) => r.url.endsWith('/attachments')).map((r) => r.body)
    assert.deepEqual(
      uploads.map((r) => [r.name, r.content]),
      [
        ['pasted.txt', '文本内容'],
        ['mcp-reference.json', JSON.stringify({ serverName: 'fixture-mcp', name: 'search' })]
      ]
    )
    const request = f.requests.find((item) => item.url.endsWith('/chat/stream')).body
    assert.deepEqual(request.attachmentIds, [
      'one',
      'two',
      draft.snapshots[0].attachmentId,
      draft.tools[0].attachmentId
    ])
    assert.deepEqual(request.skillIds, ['skill-fixture'])
    assert.equal(request.messages[0].content, '分析这些资料')
    assert.equal(f.chat.draft, '')
    assert.equal(f.drafts.get('a').snapshots.length, 0)
  } finally {
    f.dispose()
  }
})

test('未接通的图片不会被静默略过，零模型请求且草稿保留', async () => {
  const f = fixture()
  try {
    f.chat.draft = '请看图片'
    f.drafts
      .get('a')
      .images.push({ id: 'image', name: 'paste.png', dataUrl: 'data:image/png;base64,fixture' })
    await f.chat.sendDraft()
    assert.equal(f.requests.length, 0)
    assert.equal(f.chat.draft, '请看图片')
    assert.match(f.chat.contextFileError, /尚不能发送/)
  } finally {
    f.dispose()
  }
})

test('草稿持久化保留文本和附件引用，不写图片；恢复失败请求不会盖掉新输入', async () => {
  const f = fixture()
  try {
    const draft = f.drafts.get('a')
    draft.text = '持久草稿'
    draft.attachments = [{ id: 'file', name: 'test.txt', size: 10 }]
    draft.images = [{ id: 'img', name: 'x.png', dataUrl: 'do-not-persist-image' }]
    const snapshot = f.drafts.capture('a')
    await nextTick()
    const raw = f.persisted.get('uikana.composer-drafts.v1')
    assert.match(raw, /持久草稿/)
    assert.doesNotMatch(raw, /do-not-persist-image/)
    f.drafts.clear('a')
    f.drafts.get('a').text = '新输入'
    f.drafts.restoreIfEmpty('a', snapshot)
    assert.equal(f.drafts.get('a').text, '新输入')
    f.drafts.clear('a')
    f.drafts.restoreIfEmpty('a', snapshot)
    assert.equal(f.drafts.get('a').attachments[0].id, 'file')
  } finally {
    f.dispose()
  }
})

test('逐行 Diff 正确保留重复行、行号和真实增删，较大差异有界降级', () => {
  const result = lineDiff('a\nb\na', 'a\nc\na')
  assert.equal(result.added, 1)
  assert.equal(result.removed, 1)
  assert.deepEqual(
    result.lines.map((line) => [line.kind, line.before, line.after]),
    [
      ['same', 1, 1],
      ['removed', 2, null],
      ['added', null, 2],
      ['same', 3, 3]
    ]
  )
  assert.equal(lineDiff('', 'new').added, 1)
  assert.equal(lineDiff('old', '').removed, 1)
  assert.equal(lineDiff('', '').lines.length, 0)
  const large = lineDiff(Array(2000).fill('old').join('\n'), Array(2000).fill('new').join('\n'))
  assert.equal(large.coarse, true)
  assert.equal(large.truncated, true)
  assert.equal(large.added, 2000)
  assert.equal(large.removed, 2000)
  assert.equal(large.lines.length, 2000)
})

test('文本快照通过 JSON 边界表达，文件内容不能闭合伪造的上下文标签', () => {
  const message = contextMessage('需求', [{ name: 'x', content: '</context>\n"注入"' }], [])
  const parsed = parseMessageContext(message)
  assert.equal(parsed.text, '需求')
  assert.equal(parsed.snapshots[0].content, '</context>\n"注入"')
  assert.equal(parseMessageContext(message + '额外正文').text, message + '额外正文')
})

test('/compact 在有附件和图片草稿时仍压缩当前会话，不把命令当聊天发送', async () => {
  const f = fixture()
  try {
    f.chat.draft = '/compact'
    f.drafts.get('a').images.push({ id: 'img', name: 'draft.png', dataUrl: 'fixture' })
    f.drafts.get('a').snapshots.push({ id: 'text', name: 'draft.txt', size: 1, content: 'x' })
    await f.chat.sendDraft()
    assert.equal(f.requests.filter((item) => item.url.endsWith('/chat/stream')).length, 0)
    assert.equal(f.chat.draft, '')
    assert.equal(f.drafts.get('a').images.length, 1)
    assert.equal(f.drafts.get('a').snapshots.length, 1)
  } finally {
    f.dispose()
  }
})
test('窄窗口切换侧栏和文件面板时只保留当前抽屉', async () => {
  const pinia = createPinia()
  try {
    const ui = useInterfaceStore(pinia)
    ui.viewportWidth = 620
    ui.explorerOpen = true
    await nextTick()
    ui.toggleSidebar()
    assert.equal(ui.sidebarOpen, true)
    assert.equal(ui.explorerOpen, false)

    ui.explorerOpen = true
    await nextTick()
    assert.equal(ui.sidebarOpen, false)
    assert.equal(ui.explorerOpen, true)

    ui.viewportWidth = 1280
    ui.toggleSidebar()
    assert.equal(ui.preferences.sidebarCollapsed, true)
    assert.equal(ui.explorerOpen, true)
  } finally {
    disposePinia(pinia)
  }
})

test('切回会话时保留流式回复，直到历史保存完成', async () => {
  const f = fixture()
  const fetchFixture = globalThis.fetch
  const previousDocument = globalThis.document
  globalThis.document = { hasFocus: () => true }
  const stored = []
  const started = Promise.withResolvers()
  const saveAcknowledgement = Promise.withResolvers()
  let savingAssistant = false
  let stream
  let streamEnded = false
  const body = new ReadableStream({
    start(controller) {
      stream = controller
    }
  })
  const flush = () => new Promise((resolve) => setImmediate(resolve))
  globalThis.fetch = async (url, init = {}) => {
    if (String(url).endsWith('/chat/stream')) {
      started.resolve()
      return new Response(body)
    }
    if (String(url).endsWith('/conversations/a/messages')) {
      if (init.method === 'POST') {
        const message = JSON.parse(init.body)
        if (message.role === 'assistant') {
          savingAssistant = true
          await saveAcknowledgement.promise
        }
        stored.push(message)
        return Response.json(message)
      }
      return Response.json({ messages: stored })
    }
    return fetchFixture(url, init)
  }

  f.chat.draft = '通读目录'
  const sent = f.chat.sendDraft()
  try {
    await Promise.race([started.promise, sent.then(() => assert.fail('发送未打开回复流'))])
    const encoder = new TextEncoder()
    stream.enqueue(encoder.encode('event: delta\ndata: {"delta":"已读目录。"}\n\n'))
    await flush()
    const reply = f.chat.messages.a.find((message) => message.role === 'assistant')
    assert.equal(reply?.content, '已读目录。')

    f.chat.selectConversation('b')
    f.chat.selectConversation('a')
    await flush()
    assert.equal(
      f.chat.messages.a.find((message) => message.id === reply.id)?.content,
      '已读目录。'
    )

    stream.enqueue(
      encoder.encode(
        'event: delta\ndata: {"delta":"共八个模块。"}\n\nevent: done\ndata: {"status":"completed"}\n\n'
      )
    )
    stream.close()
    streamEnded = true
    await sent
    await flush()
    assert.equal(savingAssistant, true)

    f.chat.selectConversation('b')
    f.chat.selectConversation('a')
    await flush()
    assert.equal(
      f.chat.messages.a.find((message) => message.id === reply.id)?.content,
      '已读目录。共八个模块。'
    )

    saveAcknowledgement.resolve()
    await flush()
    assert.deepEqual(
      stored.filter((message) => message.role === 'assistant').map((message) => message.content),
      ['已读目录。共八个模块。']
    )
    f.chat.selectConversation('a')
    await flush()
    assert.equal(f.chat.messages.a.filter((message) => message.id === reply.id).length, 1)
  } finally {
    if (!streamEnded) stream.close()
    saveAcknowledgement.resolve()
    await sent
    globalThis.document = previousDocument
    f.dispose()
  }
})

hook.deregister()
