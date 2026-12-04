import type { AgentRun } from './chat'

export type RunInputState = 'queued' | 'consumed' | 'follow_up' | 'unconfirmed'

export interface RunInputIn {
  conversationId: string
  inputId: string
  text: string
  replyToCheckpointId: string | null
}

export interface RunInputReceiptOut {
  conversationId: string
  runId: string
  inputId: string
  messageId: string
  sequence: number
  revision: number
  state: RunInputState
  replyToCheckpointId: string | null
}

export interface RunInputDraft {
  runId: string
  replyToCheckpointId: string | null
  text: string
  // 首次 POST 前固定。未知结果只允许重试原请求。
  inputId: string | null
}

export const inputStateLabels: Record<RunInputState, string> = {
  queued: '已排队',
  consumed: '已进入本轮上下文',
  follow_up: '待下轮发送',
  unconfirmed: '需核对'
}

export function isUuid(value: unknown): value is string {
  return typeof value === 'string' && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(value)
}

export function validRunInputText(text: string): boolean {
  return (
    Boolean(text.trim()) &&
    text.isWellFormed() &&
    /\P{White_Space}/u.test(text) &&
    text.length <= 8192 &&
    [...text].length <= 4096 &&
    new TextEncoder().encode(text).length <= 16384
  )
}

export function clarificationTicket(run: AgentRun): string | null {
  return run.status === 'waiting_host' &&
    run.loop?.phase === 'waiting_input' &&
    run.loop.code === 'agent_clarification_required' &&
    isUuid(run.loop.checkpointId)
    ? run.loop.checkpointId
    : null
}

export function acceptsRunInput(run: AgentRun): boolean {
  return (
    isUuid(run.id) &&
    (run.inputEnabled === true || Array.isArray(run.inputs) || Boolean(clarificationTicket(run))) &&
    ['running', 'waiting_host', 'waiting_approval', 'waiting_confirmation'].includes(run.status)
  )
}

export function parseInputReceipt(
  source: unknown,
  conversationId: string,
  runId: string
): RunInputReceiptOut | null {
  if (!source || typeof source !== 'object') return null
  const r = source as Record<string, unknown>
  if (
    !conversationId ||
    r.conversationId !== conversationId ||
    r.runId !== runId ||
    !isUuid(runId) ||
    !isUuid(r.inputId) ||
    typeof r.messageId !== 'string' ||
    !r.messageId ||
    !Number.isSafeInteger(r.sequence) ||
    Number(r.sequence) < 1 ||
    !Number.isSafeInteger(r.revision) ||
    Number(r.revision) < 1 ||
    typeof r.state !== 'string' ||
    !Object.hasOwn(inputStateLabels, r.state) ||
    !(r.replyToCheckpointId === null || isUuid(r.replyToCheckpointId))
  )
    return null
  return {
    conversationId,
    runId,
    inputId: r.inputId,
    messageId: r.messageId,
    sequence: Number(r.sequence),
    revision: Number(r.revision),
    state: r.state as RunInputState,
    replyToCheckpointId: r.replyToCheckpointId
  }
}

// 回执有自己的 revision。相同 loop 版本或较早到达的详情不影响输入的进度。
export function mergeInputReceipt(
  receipts: RunInputReceiptOut[],
  next: RunInputReceiptOut
): RunInputReceiptOut[] {
  const previous = receipts.find((item) => item.inputId === next.inputId)
  if (previous) {
    if (
      previous.messageId !== next.messageId ||
      previous.sequence !== next.sequence ||
      previous.replyToCheckpointId !== next.replyToCheckpointId ||
      previous.revision >= next.revision ||
      (previous.state !== 'queued' && next.state === 'queued') ||
      (['consumed', 'follow_up'].includes(previous.state) && previous.state !== next.state)
    )
      return receipts
    return receipts.map((item) => (item === previous ? next : item))
  }
  if (
    receipts.length >= 32 ||
    receipts.some((item) => item.sequence === next.sequence || item.messageId === next.messageId)
  )
    return receipts
  return [...receipts, next].sort((a, b) => a.sequence - b.sequence)
}

export function canResumeClarification(run: AgentRun): boolean {
  const ticket = clarificationTicket(run)
  return Boolean(
    ticket &&
    run.inputs?.some(
      (receipt) =>
        receipt.replyToCheckpointId === ticket && ['queued', 'consumed'].includes(receipt.state)
    )
  )
}
