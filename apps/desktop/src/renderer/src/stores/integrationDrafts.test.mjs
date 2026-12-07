import assert from 'node:assert/strict'
import { test } from 'node:test'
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

const { useIntegrationDraftsStore } = await import('./integrationDrafts.ts')
const { integrationPages, visibleIntegrationPages } = await import('../lib/integrationPages.ts')
const { useConversationPreferencesStore } = await import('./conversationPreferences.ts')
test('全部待接入页面有独立身份、分类、表单及空态', () => {
  assert.equal(new Set(integrationPages.map((page) => page.id)).size, integrationPages.length)
  assert.ok(integrationPages.length >= 18)
  // 日程与定时任务已接入 Business API，不再作为页面草稿。
  for (const id of ['calendar', 'automations']) {
    assert.equal(
      integrationPages.some((page) => page.id === id),
      false
    )
  }
  for (const page of integrationPages) {
    assert.ok(page.tabs.length >= 2 && page.title && page.empty && page.description)
    assert.equal(new Set(page.fields.map((field) => field.key)).size, page.fields.length)
  }
})
test('离开待接入页面会清除密钥草稿，并保留非敏感输入', () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useIntegrationDraftsStore()
  store.page('feishu').fields.secret = 'temporary-fixture'
  store.page('feishu').fields.name = '演示连接'
  store.clearSecrets('feishu')
  assert.equal(store.page('feishu').fields.secret, undefined)
  assert.equal(store.page('feishu').fields.name, '演示连接')
  disposePinia(pinia)
})
test('待接入动作仅反馈状态，不能发起网络写入', () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const oldFetch = globalThis.fetch
  globalThis.fetch = () => {
    throw new Error('待接入页面意外请求网络')
  }
  try {
    const store = useIntegrationDraftsStore()
    for (const page of integrationPages) {
      store.explainPending(page.id)
      assert.match(store.page(page.id).feedback, /尚未保存或建立连接/)
    }
  } finally {
    globalThis.fetch = oldFetch
    disposePinia(pinia)
  }
})

test('隐藏功能不进入设置索引，保留继续开发的入口', () => {
  const exposed = new Set(visibleIntegrationPages.map((page) => page.id))
  for (const id of [
    'archived',
    'voice',
    'vision',
    'storage',
    'prompts',
    'connections',
    'feishu',
    'dingtalk',
    'slack',
    'wechat',
    'api',
    'account'
  ])
    assert.equal(exposed.has(id), false, id)
  for (const id of ['proxy', 'channels', 'usage', 'terminal-input'])
    assert.equal(exposed.has(id), true, id)
})

test('项目归档可重新加载，恢复后兼容旧会话归档、收藏和置顶', () => {
  let stored = JSON.stringify({
    pinned: ['one'],
    archived: ['two'],
    starred: [{ id: 'one', at: 10 }]
  })
  const previousWindow = globalThis.window
  globalThis.window = {
    localStorage: {
      getItem: () => stored,
      setItem: (_, value) => {
        stored = value
      }
    }
  }
  const pinia = createPinia()
  const reopenedPinia = createPinia()
  try {
    const before = useConversationPreferencesStore(pinia)
    const one = { id: 'one', folderId: 'project' }
    const two = { id: 'two', folderId: 'project' }
    assert.equal(before.isConversationArchived(one), false)
    assert.equal(before.isConversationArchived(two), true)
    before.setPreference('archivedProjects', 'project', true)
    const reopened = useConversationPreferencesStore(reopenedPinia)
    assert.equal(reopened.isConversationArchived(one), true)
    assert.equal(reopened.isConversationArchived(two), true)
    assert.equal(reopened.isConversationArchived({ id: 'three', folderId: null }), false)
    reopened.setPreference('archivedProjects', 'project', false)
    reopened.setPreference('archivedProjects', 'project', false)
    assert.equal(reopened.isConversationArchived(one), false)
    assert.equal(reopened.isConversationArchived(two), true)
    assert.equal(reopened.has('pinned', 'one'), true)
    assert.equal(reopened.starredAt('one'), 10)
  } finally {
    disposePinia(pinia)
    disposePinia(reopenedPinia)
    if (previousWindow === undefined) delete globalThis.window
    else globalThis.window = previousWindow
  }
})
hook.deregister()
