// @ts-expect-error 零依赖 Node 测试直接加载此模块，需要显式扩展名。
import { agentLoopErrorMessage } from './agentLoop.ts'

export const contextBudgetErrorCode = 'context_protected_budget_exceeded'
export const contextBudgetErrorMessage =
  '关键上下文超过模型容量，请减少附件或输入，或选择更大上下文模型后重试。'

export class ChatStreamError extends Error {
  readonly code: string

  constructor(code: string, message: string) {
    super(code === contextBudgetErrorCode ? contextBudgetErrorMessage : message)
    this.code = code
  }
}

export function isContextBudgetError(error: unknown): boolean {
  return error instanceof ChatStreamError && error.code === contextBudgetErrorCode
}

export function formatChatStreamError(
  code: string,
  remoteMessage: string,
  translatedMessage: string,
  fallback = '模型调用失败'
): string {
  const normalizedCode = code.trim()
  if (normalizedCode === contextBudgetErrorCode) return contextBudgetErrorMessage
  const loopMessage = agentLoopErrorMessage(normalizedCode)
  if (loopMessage) return loopMessage
  const message = remoteMessage.trim() || translatedMessage.trim() || fallback

  return normalizedCode ? `${message}（错误码：${normalizedCode}）` : message
}
