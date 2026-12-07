import { reactive } from 'vue'
import { defineStore } from 'pinia'
import { useChatStore, type ChatMessage, type Conversation } from './chat'
import { useDesktopFeaturesStore } from './desktopFeatures'
import { useExtensionsStore } from './extensions'

interface ChildTurn {
  messages: ChatMessage[]
  draft: string
  running: boolean
  runId: string
  output: string
  activity: string
  error: string
  feedback: string
  approval: { id: string; subject: string; tool: string } | null
}

const base = 'http://127.0.0.1:8000/api/v1/'
const conversationPath = (id: string): string => 'conversations/' + encodeURIComponent(id)

async function api<T>(
  path: string,
  body?: unknown,
  method = 'GET',
  signal?: AbortSignal
): Promise<T> {
  const response = await fetch(base + path, {
    method,
    signal,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body)
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(error?.detail?.message || error?.message || '子会话操作失败。')
  }
  return response.json() as Promise<T>
}

export const useChildSessionsStore = defineStore('child-sessions', () => {
  const chat = useChatStore()
  const desktop = useDesktopFeaturesStore()
  const children = reactive<Record<string, Conversation[]>>(Object.create(null))
  const turns = reactive<Record<string, ChildTurn>>(Object.create(null))
  const streams = new Map<string, AbortController>()

  function thread(id: string): ChildTurn {
    return (turns[id] ??= {
      messages: [],
      draft: '',
      running: false,
      runId: '',
      output: '',
      activity: '',
      error: '',
      feedback: '',
      approval: null
    })
  }

  async function list(parent: string): Promise<void> {
    children[parent] = await api<Conversation[]>(conversationPath(parent) + '/children')
  }

  async function create(parent: string, title: string, readOnly: boolean): Promise<Conversation> {
    const record = await api<Conversation>(
      conversationPath(parent) + '/children',
      { title, readOnly },
      'POST'
    )
    children[parent] = [record, ...(children[parent] ?? []).filter((item) => item.id !== record.id)]
    return record
  }

  async function load(id: string): Promise<void> {
    const state = thread(id)
    if (state.running) return
    const result = await api<{ messages: ChatMessage[] }>(conversationPath(id) + '/messages')
    if (!state.running) state.messages = result.messages
  }

  async function prepareQuickTask(
    text: string,
    source: Conversation | undefined
  ): Promise<Conversation> {
    const record = await api<Conversation>(
      'conversations',
      {
        title: text.split('\n', 1)[0].slice(0, 48),
        folderId: source?.folderId ?? null,
        activate: false
      },
      'POST'
    )
    if (source?.workspacePath && source.workspacePath !== record.workspacePath) {
      await api(
        conversationPath(record.id) + '/workspace',
        {
          workspacePath: source.workspacePath
        },
        'PUT'
      )
    }
    thread(record.id).draft = text
    return record
  }

  async function send(child: Pick<Conversation, 'id'>): Promise<void> {
    const state = thread(child.id)
    const content = state.draft.trim()
    if (!content || state.running) return
    const ctl = new AbortController()
    streams.set(child.id, ctl)
    Object.assign(state, {
      running: true,
      runId: '',
      output: '',
      error: '',
      activity: '',
      feedback: '',
      approval: null
    })
    const path = conversationPath(child.id) + '/messages'
    try {
      const { messages } = await api<{ messages: ChatMessage[] }>(
        path,
        undefined,
        'GET',
        ctl.signal
      )
      state.messages = messages
      const user = await api<ChatMessage>(path, { role: 'user', content }, 'POST', ctl.signal)
      state.messages = [...state.messages, user]
      if (state.draft.trim() === content) state.draft = ''
      const assistantId = 'msg_' + crypto.randomUUID().replaceAll('-', '')
      const done = await chat.streamAssistantReply(
        {
          conversationId: child.id,
          assistantMessageId: assistantId,
          messages: state.messages.map(({ id, role, content }) => ({ id, role, content }))
        },
        ctl.signal,
        (delta) => {
          state.output += delta
        },
        (data) => {
          if (
            typeof data !== 'object' ||
            data === null ||
            !('conversationId' in data) ||
            data.conversationId !== child.id
          )
            return
          const event = data as Record<string, unknown>
          if (typeof event.runId === 'string') state.runId = event.runId
          if (event.kind === 'tool_call_started') state.activity = String(event.toolName || '')
          if (event.kind === 'tool_call_done') state.activity = ''
          if (event.kind === 'approval_requested' && typeof event.id === 'string') {
            state.approval = {
              id: event.id,
              subject: String(event.subject || event.toolName || '操作确认'),
              tool: String(event.toolName ?? '')
            }
          }
          if (event.kind === 'approval_resolved' && state.approval?.id === event.id)
            state.approval = null
          if (event.kind === 'kernel_extension_installed')
            void useExtensionsStore().refreshGlobalRegistry(false)
        },
        false
      )
      if (done.status === 'completed' || done.status === 'paused') {
        if (state.output.trim()) {
          const assistant = await api<ChatMessage>(
            path,
            { id: assistantId, role: 'assistant', content: state.output },
            'POST'
          )
          state.messages = [...state.messages, assistant]
          state.output = ''
        }
        state.feedback = done.status === 'paused' ? '回合已暂停' : '回合已完成'
        if (done.status === 'completed') desktop.completed(child.id)
      } else state.feedback = '回合已停止'
    } catch (reason) {
      if (!ctl.signal.aborted)
        state.error = reason instanceof Error ? reason.message : '子会话请求失败。'
      else state.feedback = '回合已停止'
    } finally {
      streams.delete(child.id)
      Object.assign(state, { running: false, activity: '', output: '', approval: null })
    }
  }

  async function steer(child: Conversation, text: string): Promise<void> {
    const state = thread(child.id)
    if (!state.running || !state.runId || !child.parentId || !text.trim()) return
    await api(
      conversationPath(child.parentId) + '/children/' + encodeURIComponent(child.id) + '/steer',
      { runId: state.runId, text },
      'POST'
    )
    state.feedback = '已向此回合发送指引'
  }

  async function resolve(id: string, approved: boolean): Promise<void> {
    const state = thread(id)
    const approval = state.approval
    if (!approval || !state.runId) return
    await api(
      'agent-runs/' +
        encodeURIComponent(state.runId) +
        '/approvals/' +
        encodeURIComponent(approval.id),
      { decision: approved ? 'approved' : 'denied', decisionScope: 'once' },
      'POST'
    )
    if (state.approval?.id === approval.id) state.approval = null
  }

  async function stop(id: string): Promise<void> {
    const state = thread(id)
    const stream = streams.get(id)
    if (!stream) return
    if (state.runId) {
      await api(
        'agent-runs/' + encodeURIComponent(state.runId) + '/cancel',
        { conversationId: id },
        'POST'
      )
    }
    stream.abort()
  }

  async function remove(parent: string, id: string): Promise<void> {
    await api(conversationPath(id), undefined, 'DELETE')
    delete turns[id]
    await list(parent)
  }

  return {
    children,
    turns,
    thread,
    list,
    create,
    load,
    prepareQuickTask,
    send,
    steer,
    resolve,
    stop,
    remove
  }
})
