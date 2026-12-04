import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { useServicesStore } from './services'
import { isUuid } from './agentHarness'

export type ProjectCheckStatus = 'pending' | 'passed' | 'failed'
export type OptionState = 'armed' | 'running' | 'waiting' | 'paused' | 'closed'
export interface RunChoice {
  autoContinue: boolean
  projectChecks: boolean
  readOnlySubtasks?: boolean
  teamMode?: 'read' | 'write'
  teamProjectIds?: string[]
  continueSubtaskId?: string
  goalId: string | null
}
export interface RunOptionsIn extends RunChoice {
  triggerMessageId: string
}
export interface RunOptionsOut extends RunOptionsIn {
  state: OptionState
  currentRunId: string | null
  turnsUsed: number | null
  remaining: {
    turns: number
    modelCalls: number
    workSteps: number
    waitMs: number
    activeMs: number
  } | null
  deadlineAt: number | null
  revision: number
  reason: string | null
  canRenew?: boolean
  totalSteps?: number
  pendingRenewal?: { requestId: string; expectedRevision: number }
}

const base = 'http://127.0.0.1:8000/api/v1/conversations/'
const states: OptionState[] = ['armed', 'running', 'waiting', 'paused', 'closed']
const count = (n: unknown): n is number =>
  typeof n === 'number' && Number.isSafeInteger(n) && n >= 0
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v)
export function readOptions(raw: unknown, conversationId: string): RunOptionsOut {
  if (
    !record(raw) ||
    ('conversationId' in raw && raw.conversationId !== conversationId) ||
    typeof raw.triggerMessageId !== 'string' ||
    !raw.triggerMessageId ||
    typeof raw.autoContinue !== 'boolean' ||
    typeof raw.projectChecks !== 'boolean' ||
    (raw.readOnlySubtasks !== undefined && typeof raw.readOnlySubtasks !== 'boolean') ||
    (raw.teamMode !== undefined && raw.teamMode !== 'read' && raw.teamMode !== 'write') ||
    (raw.teamProjectIds !== undefined &&
      (!Array.isArray(raw.teamProjectIds) ||
        raw.teamProjectIds.length > 4 ||
        !raw.teamProjectIds.every((id) => typeof id === 'string' && id.length > 0))) ||
    (raw.continueSubtaskId !== undefined && !isUuid(raw.continueSubtaskId)) ||
    (!raw.autoContinue && !raw.projectChecks && !raw.readOnlySubtasks && !raw.teamMode) ||
    !(raw.goalId === null || typeof raw.goalId === 'string') ||
    (raw.autoContinue && !raw.goalId) ||
    !states.includes(raw.state as OptionState) ||
    !(raw.currentRunId === null || isUuid(raw.currentRunId)) ||
    !(count(raw.turnsUsed) || (!raw.autoContinue && raw.turnsUsed === null)) ||
    !count(raw.revision) ||
    raw.revision < 1 ||
    !(raw.reason === null || typeof raw.reason === 'string') ||
    !(raw.deadlineAt === null || count(raw.deadlineAt))
  )
    throw new Error('运行选项响应无效，请刷新核对。')
  let remaining: RunOptionsOut['remaining'] = null
  if (raw.autoContinue || raw.remaining !== null) {
    const b = raw.remaining
    if (
      !record(b) ||
      !count(b.turns) ||
      !count(b.modelCalls) ||
      !count(b.workSteps) ||
      !count(b.waitMs) ||
      !count(b.activeMs)
    )
      throw new Error('目标余额未能核实，请刷新核对。')
    remaining = {
      turns: b.turns,
      modelCalls: b.modelCalls,
      workSteps: b.workSteps,
      waitMs: b.waitMs,
      activeMs: b.activeMs
    }
  }
  return {
    triggerMessageId: raw.triggerMessageId,
    autoContinue: raw.autoContinue,
    projectChecks: raw.projectChecks,
    goalId: raw.goalId,
    state: raw.state as OptionState,
    currentRunId: raw.currentRunId,
    revision: raw.revision,
    turnsUsed: raw.turnsUsed,
    remaining,
    deadlineAt: raw.deadlineAt,
    reason: raw.reason,
    canRenew: raw.canRenew === true,
    totalSteps: count(raw.totalSteps) ? raw.totalSteps : undefined,
    ...(record(raw.pendingRenewal) &&
    isUuid(raw.pendingRenewal.requestId) &&
    count(raw.pendingRenewal.expectedRevision)
      ? {
          pendingRenewal: {
            requestId: raw.pendingRenewal.requestId,
            expectedRevision: raw.pendingRenewal.expectedRevision
          }
        }
      : {}),
    readOnlySubtasks: raw.readOnlySubtasks === true,
    ...(raw.teamMode === 'read' || raw.teamMode === 'write' ? { teamMode: raw.teamMode } : {}),
    ...(Array.isArray(raw.teamProjectIds) ? { teamProjectIds: raw.teamProjectIds } : {}),
    ...(isUuid(raw.continueSubtaskId) ? { continueSubtaskId: raw.continueSubtaskId } : {})
  }
}

export function sameRunChoice(a: RunOptionsIn, b: RunOptionsIn): boolean {
  return (
    a.triggerMessageId === b.triggerMessageId &&
    a.autoContinue === b.autoContinue &&
    a.goalId === b.goalId &&
    a.projectChecks === b.projectChecks &&
    Boolean(a.readOnlySubtasks) === Boolean(b.readOnlySubtasks) &&
    a.teamMode === b.teamMode &&
    a.continueSubtaskId === b.continueSubtaskId &&
    JSON.stringify(a.teamProjectIds ?? []) === JSON.stringify(b.teamProjectIds ?? [])
  )
}

export const useRunOptionsStore = defineStore('run-options', () => {
  const services = useServicesStore()
  const conversationId = ref('')
  const current = ref<RunOptionsOut | null>(null)
  const etag = ref<string | null>(null)
  const state = ref<'unread' | 'ready' | 'unsupported' | 'error'>('unread')
  const error = ref('')
  const reading = ref(false)
  const writing = ref(false)
  const occupied = computed(
    () =>
      !!current.value &&
      (['running', 'waiting'].includes(current.value.state) ||
        (current.value.state === 'armed' && (current.value.turnsUsed ?? 0) > 0))
  )
  let generation = 0
  let readNumber = 0
  let readController: AbortController | null = null
  let writeController: AbortController | null = null

  function invalidateRead(): void {
    readNumber++
    readController?.abort()
    readController = null
    reading.value = false
    etag.value = null
  }
  function setContext(id: string): void {
    generation++
    invalidateRead()
    writeController?.abort()
    writeController = null
    writing.value = false
    conversationId.value = id
    current.value = null
    state.value = 'unread'
    error.value = ''
  }
  function path(): string {
    return base + encodeURIComponent(conversationId.value) + '/run-options'
  }
  function adopt(value: RunOptionsOut | null): boolean {
    if (
      current.value &&
      value?.triggerMessageId === current.value.triggerMessageId &&
      value.revision < current.value.revision
    )
      return false
    current.value = value
    state.value = 'ready'
    error.value = ''
    return true
  }
  // ETag 始终与同一次 GET 一起接收。切视图、重读、写入都会撤下上一次的确认票据。
  async function refresh(): Promise<boolean> {
    if (!conversationId.value || !services.canLoadBusinessData || writing.value) return false
    invalidateRead()
    const number = readNumber
    const controller = new AbortController()
    readController = controller
    reading.value = true
    try {
      const response = await fetch(path(), {
        cache: 'no-store',
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30000)])
      })
      if (number !== readNumber) return false
      if ([404, 405, 501].includes(response.status)) {
        // 老 Business 没有此资源，已有受管操作仍需待支持版本核对。
        state.value = current.value ? 'error' : 'unsupported'
        error.value = current.value ? '当前服务无法核对已登记的运行方式。' : ''
        return false
      }
      if (!response.ok) throw new Error()
      const raw: unknown = await response.json()
      if (number !== readNumber) return false
      if (!adopt(raw === null ? null : readOptions(raw, conversationId.value))) return false
      const tag = response.headers.get('ETag')
      if (
        current.value?.autoContinue &&
        ['waiting', 'paused'].includes(current.value.state) &&
        tag &&
        /^"[^"\r\n]+"$/.test(tag)
      )
        etag.value = tag
      return true
    } catch {
      if (number === readNumber) {
        error.value = '运行选项尚未核实，请刷新状态。'
        state.value = 'error'
      }
      return false
    } finally {
      if (number === readNumber) {
        reading.value = false
        readController = null
      }
    }
  }

  async function change(
    method: 'PUT' | 'DELETE',
    trigger: string,
    choice?: RunOptionsIn
  ): Promise<boolean> {
    if (!conversationId.value || !services.canLoadBusinessData || writing.value) return false
    const owner = generation
    invalidateRead()
    writing.value = true
    error.value = ''
    const controller = new AbortController()
    writeController = controller
    try {
      const response = await fetch(
        path() +
          (method === 'DELETE' ? '?' + new URLSearchParams({ triggerMessageId: trigger }) : ''),
        {
          method,
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]),
          ...(choice
            ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(choice) }
            : {})
        }
      )
      if (owner !== generation) return false
      if (!response.ok) {
        const payload = await response.json().catch(() => null)
        if (owner !== generation) return false
        const code = payload?.code ?? payload?.detail?.code
        const unsupported =
          code === 'agent_run_options_unsupported' ||
          [405, 501].includes(response.status) ||
          (response.status === 404 &&
            code !== 'goal_not_found' &&
            code !== 'conversation_not_found' &&
            code !== 'agent_run_options_not_found')
        error.value = unsupported
          ? '当前服务不支持所选运行方式。草稿已保留，可改选普通发送。'
          : code === 'goal_not_found'
            ? '当前会话没有这个活动目标，请重新核对。'
            : response.status === 409
              ? '运行选项与当前目标、工作区或已有登记冲突，请核对后重试。'
              : '运行选项未能确认，请刷新后重试。'
        if (unsupported && !current.value) state.value = 'unsupported'
        return false
      }
      const raw = response.status === 204 ? null : await response.json()
      if (owner !== generation) return false
      const value =
        raw === null && method === 'DELETE' ? null : readOptions(raw, conversationId.value)
      if (
        value &&
        (value.triggerMessageId !== trigger || (choice && !sameRunChoice(value, choice)))
      )
        throw new Error()
      if (!adopt(value)) throw new Error()
      if (method === 'PUT' && (value?.state !== 'armed' || value.currentRunId || value.turnsUsed)) {
        error.value = '这条消息已经使用过运行选项，请核对原运行。'
        return false
      }
      return true
    } catch {
      if (owner === generation) error.value = '运行选项结果尚未确认，草稿和原消息编号已保留。'
      return false
    } finally {
      if (owner === generation) {
        writing.value = false
        writeController = null
      }
    }
  }
  const arm = (choice: RunOptionsIn): Promise<boolean> =>
    change('PUT', choice.triggerMessageId, choice)
  const revoke = (trigger: string): Promise<boolean> => change('DELETE', trigger)
  return {
    conversationId,
    current,
    etag,
    state,
    error,
    reading,
    writing,
    occupied,
    setContext,
    invalidateRead,
    refresh,
    arm,
    revoke
  }
})
