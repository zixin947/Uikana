/* eslint-disable @typescript-eslint/explicit-function-return-type */
import {
  ChatStreamError,
  contextBudgetErrorMessage,
  formatChatStreamError,
  isContextBudgetError
} from './chatErrors.ts'

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

assert(
  formatChatStreamError(
    'ai_service_error',
    '第三方模型拒绝了当前请求。',
    'AI 编排服务返回异常。'
  ) === '第三方模型拒绝了当前请求。（错误码：ai_service_error）',
  '服务端安全原因应优先于泛化翻译，并保留错误码'
)

assert(
  formatChatStreamError('network_error', '', '本地服务暂不可用，请稍后重试。') ===
    '本地服务暂不可用，请稍后重试。（错误码：network_error）',
  '缺少服务端原因时应使用中文错误码翻译'
)

assert(
  formatChatStreamError('', '', '', '模型调用失败') === '模型调用失败',
  '缺少错误码和消息时应使用安全兜底文案'
)

assert(
  formatChatStreamError('context_protected_budget_exceeded', 'private diagnostic', '') ===
    contextBudgetErrorMessage,
  '预算拒绝必须使用固定中文恢复文案'
)
assert(
  isContextBudgetError(new ChatStreamError('context_protected_budget_exceeded', 'private')) &&
    !isContextBudgetError(new Error('context_protected_budget_exceeded')),
  '只识别结构化错误码，不根据任意文本推断预算错误'
)
