/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { createPinia, disposePinia, setActivePinia } from 'pinia'

// 沿用现有 TypeScript 编译器加载真实 store，测试不引入新的运行依赖。
const hook = registerHooks({
  resolve(specifier, context, nextResolve) {
    try {
      return nextResolve(specifier, context)
    } catch (error) {
      if (specifier.startsWith('.') && !/\.[a-z]+$/i.test(specifier)) {
        return nextResolve(`${specifier}.ts`, context)
      }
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
const { contextBudgetErrorMessage } = await import('./chatErrors.ts')

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' }
  })
}

function readySnapshot() {
  const service = (id) => ({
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
    generation: 1,
    overall: 'ready',
    businessApi: service('business_api'),
    aiService: service('ai_service'),
    updatedAt: 1
  }
}

function message(id, role, content) {
  return { id, role, content, createdAt: 1 }
}

async function flush() {
  for (let index = 0; index < 50; index += 1) await Promise.resolve()
}

let cases = 0
try {
  for (const transport of ['http', 'sse', 'success']) {
    for (const action of ['send', 'retry', 'edit']) {
      const pinia = createPinia()
      setActivePinia(pinia)
      useServicesStore().applySnapshot(readySnapshot())
      useSettingsStore().settings.hasApiKey = true
      const chat = useChatStore()
      chat.conversations = [
        {
          id: 'conv',
          title: '已命名',
          createdAt: 1,
          updatedAt: 1,
          contextLength: 'infinite',
          folderId: null
        }
      ]
      chat.activeConversationId = 'conv'
      chat.messages.conv = [
        message('user', 'user', '保留原始输入'),
        message('assistant', 'assistant', '保留原始回答')
      ]
      const history = JSON.stringify(chat.messages.conv)
      const requests = []
      globalThis.fetch = async (input, init = {}) => {
        requests.push({ url: String(input), method: init.method ?? 'GET', body: init.body })
        if (String(input).endsWith('/attachments/attachment'))
          return json({ id: 'attachment', name: '说明.txt', size: 10, content: '说明' })
        if (String(input).endsWith('/chat/stream')) {
          if (transport === 'success') {
            return new Response(
              'event: delta\ndata: {"delta":"真实回答"}\n\nevent: done\ndata: {"status":"completed"}\n\n'
            )
          }
          const error = { code: 'context_protected_budget_exceeded', message: 'private diagnostic' }
          return transport === 'http'
            ? json({ detail: error }, 409)
            : new Response(
                `event: error\ndata: ${JSON.stringify(error)}\n\nevent: done\ndata: {"status":"completed"}\n\n`,
                {
                  headers: { 'Content-Type': 'text/event-stream' }
                }
              )
        }
        return json({})
      }
      if (action === 'send') {
        chat.draft = '保留本轮输入'
        chat.selectedContextFile = { id: 'attachment', name: '说明.txt', size: 10 }
        await chat.sendDraft()
        assert.equal(chat.draft, transport === 'success' ? '' : '保留本轮输入')
        assert.equal(
          chat.selectedContextFile?.id,
          transport === 'success' ? undefined : 'attachment'
        )
        assert.equal(chat.messages.conv.length, transport === 'success' ? 4 : 3)
        assert.equal(chat.messages.conv.at(-1).role, transport === 'success' ? 'assistant' : 'user')
        assert.equal(JSON.stringify(chat.messages.conv.slice(0, 2)), history)
      } else if (action === 'retry') {
        await chat.retryLastAssistantMessage()
        if (transport !== 'success') assert.equal(JSON.stringify(chat.messages.conv), history)
      } else {
        await chat.resendEditedUserMessage('user', '修改后的输入')
        if (transport !== 'success') assert.equal(JSON.stringify(chat.messages.conv), history)
        assert.equal(chat.draft, transport === 'success' ? '' : '修改后的输入')
      }
      await flush()
      assert.equal(requests.filter((request) => request.url.endsWith('/chat/stream')).length, 1)
      if (transport !== 'success') {
        assert.equal(
          requests.filter(
            (request) => request.method === 'PATCH' || request.url.includes('truncate')
          ).length,
          0
        )
        assert.equal(
          requests.filter(
            (request) => request.body && JSON.parse(request.body).role === 'assistant'
          ).length,
          0
        )
        assert.equal(chat.runtimeError, contextBudgetErrorMessage)
      } else {
        assert.equal(chat.messages.conv.at(-1).content, '真实回答')
        assert.equal(chat.messages.conv.length, action === 'send' ? 4 : 2)
        if (action === 'edit') assert.equal(chat.messages.conv[0].content, '修改后的输入')
        const assistantWrite = requests.findIndex(
          (request) => request.body && JSON.parse(request.body).role === 'assistant'
        )
        assert(assistantWrite >= 0)
        if (action !== 'send') {
          const truncate = requests.findIndex((request) => request.url.includes('truncate'))
          assert(truncate >= 0 && truncate < assistantWrite)
        }
      }
      assert.equal(chat.isGenerating, false)
      disposePinia(pinia)
      cases += 1
    }
  }
  for (const transport of ['http', 'sse']) {
    const pinia = createPinia()
    setActivePinia(pinia)
    useServicesStore().applySnapshot(readySnapshot())
    useSettingsStore().settings.hasApiKey = true
    const chat = useChatStore()
    chat.conversations = [
      { id: 'conv', title: '已命名', createdAt: 1, updatedAt: 1, contextLength: 'infinite' }
    ]
    chat.activeConversationId = 'conv'
    chat.messages.conv = [
      message('original-user', 'user', '原有历史输入'),
      message('original-assistant', 'assistant', '原有历史回答')
    ]
    const history = JSON.stringify(chat.messages.conv)
    const requests = []
    const payloads = []
    globalThis.fetch = async (input, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : undefined
      requests.push({ url: String(input), method: init.method ?? 'GET', body })
      if (String(input).endsWith('/attachments/large-attachment'))
        return json({ id: 'large-attachment', name: '大附件.txt', size: 10000000, content: '资料' })
      if (!String(input).endsWith('/chat/stream')) return json({})
      payloads.push(body)
      if (payloads.length === 1) {
        const error = { code: 'context_protected_budget_exceeded' }
        return transport === 'http'
          ? json({ detail: error }, 409)
          : new Response(`event: error\ndata: ${JSON.stringify(error)}\n\n`)
      }
      return new Response(
        'event: delta\ndata: {"delta":"缩短后成功"}\n\nevent: done\ndata: {"status":"completed"}\n\n'
      )
    }
    chat.draft = '首次超大输入'.repeat(1000)
    chat.selectedContextFile = { id: 'large-attachment', name: '大附件.txt', size: 10000000 }
    await chat.sendDraft()
    await flush()
    assert.equal(payloads.length, 1)
    assert.equal(requests.filter((request) => request.body?.role === 'user').length, 1)
    const pendingId = chat.messages.conv.at(-1).id
    chat.removeContextFile()
    chat.setDraft('缩短后的输入')
    await chat.sendDraft()
    await flush()
    assert.equal(payloads.length, 2, '只有用户显式重试才发起第二次聊天请求')
    assert.equal(payloads[1].messages.length, 3)
    assert.deepEqual(payloads[1].messages.at(-1), {
      id: pendingId,
      role: 'user',
      content: '缩短后的输入'
    })
    assert(!JSON.stringify(payloads[1]).includes('首次超大输入'))
    assert(!JSON.stringify(payloads[1]).includes('large-attachment'))
    assert.equal(JSON.stringify(chat.messages.conv.slice(0, 2)), history)
    assert.equal(chat.messages.conv.length, 4)
    assert.equal(chat.messages.conv[2].id, pendingId)
    assert.deepEqual(chat.messages.conv[2].attachments, [])
    const replacement = requests.find((request) => request.method === 'PATCH')
    assert.equal(replacement.body.content, '缩短后的输入')
    assert.deepEqual(replacement.body.attachments, [])
    assert.equal(requests.filter((request) => request.body?.role === 'user').length, 1)
    disposePinia(pinia)
    cases += 1
  }
} finally {
  hook.deregister()
}

console.log(`chat budget recovery tests passed: ${cases} real-store cases`)
