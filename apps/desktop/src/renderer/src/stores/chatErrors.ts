export function formatChatStreamError(
  code: string,
  remoteMessage: string,
  translatedMessage: string,
  fallback = '模型调用失败'
): string {
  const normalizedCode = code.trim()
  const message = remoteMessage.trim() || translatedMessage.trim() || fallback

  return normalizedCode ? `${message}（错误码：${normalizedCode}）` : message
}
