// 选中文字引用与会话引用：随消息一起发给 Agent。
// 发送时放在正文前：引用的会话为 <referenced_conversation />，业务服务据此附上该会话的可见历史；
// 文件片段为 <quoted_file>，聊天记录片段为 <quoted_context>。显示时再从正文前剥离成卡片。

export type QuoteSource = 'file' | 'message'

export interface QuotedSelection {
  id: string
  text: string
  source: QuoteSource
  // 文件引用为工作区相对路径，聊天引用为“你的消息”或“Agent 回复”。
  label: string
}

export interface ConversationReference {
  id: string
  title: string
}

export const maxQuoteChars = 20000
export const maxQuotes = 10
export const maxConversationReferences = 5

const referencePattern =
  /^<referenced_conversation id="([A-Za-z0-9_-]{1,100})" title="([^"]*)" \/>\n\n/

const blockPattern =
  /^<quoted_(file|context) (?:path|label)="([^"]*)"(?: source="message")?>\n([\s\S]*?)\n<\/quoted_\1>\n\n/

function escapeAttribute(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function decodeAttribute(value: string): string {
  return value
    .replace(/&quot;/g, '"')
    .replace(/&gt;/g, '>')
    .replace(/&lt;/g, '<')
    .replace(/&amp;/g, '&')
}

// 片段里的结束标签会提前截断引用块，替换成全角括号。
function safeText(text: string): string {
  return text.replace(/<\/?quoted_(file|context)/g, (tag) => tag.replace('<', '＜'))
}

export function quoteBlock(quote: Pick<QuotedSelection, 'text' | 'source' | 'label'>): string {
  const label = escapeAttribute(quote.label)
  const text = safeText(quote.text)
  return quote.source === 'file'
    ? `<quoted_file path="${label}">\n${text}\n</quoted_file>\n\n`
    : `<quoted_context label="${label}" source="message">\n${text}\n</quoted_context>\n\n`
}

export function withQuotes(
  text: string,
  quotes: QuotedSelection[],
  conversations: ConversationReference[] = []
): string {
  return (
    conversations
      .filter((item) => /^[A-Za-z0-9_-]{1,100}$/.test(item.id))
      .slice(0, maxConversationReferences)
      .map(
        (item) =>
          `<referenced_conversation id="${item.id}" title="${escapeAttribute(item.title)}" />\n\n`
      )
      .join('') +
    quotes.map(quoteBlock).join('') +
    text
  )
}

export function parseQuotes(content: string): {
  conversations: ConversationReference[]
  quotes: Pick<QuotedSelection, 'text' | 'source' | 'label'>[]
  text: string
} {
  const conversations: ConversationReference[] = []
  const quotes: Pick<QuotedSelection, 'text' | 'source' | 'label'>[] = []
  let rest = content
  for (let index = 0; index < maxConversationReferences; index += 1) {
    const match = referencePattern.exec(rest)
    if (!match) break
    conversations.push({ id: match[1], title: decodeAttribute(match[2]) })
    rest = rest.slice(match[0].length)
  }
  for (let index = 0; index < maxQuotes; index += 1) {
    const match = blockPattern.exec(rest)
    if (!match) break
    quotes.push({
      source: match[1] === 'file' ? 'file' : 'message',
      label: decodeAttribute(match[2]),
      text: match[3]
    })
    rest = rest.slice(match[0].length)
  }
  return { conversations, quotes, text: rest }
}

export function quoteExcerpt(text: string, limit = 80): string {
  const line = text.replace(/\s+/g, ' ').trim()
  return line.length > limit ? `${line.slice(0, limit - 1)}…` : line
}

export function quoteSourceLabel(quote: Pick<QuotedSelection, 'source' | 'label'>): string {
  if (quote.source === 'message') return quote.label
  return quote.label.split('/').pop() || quote.label
}
