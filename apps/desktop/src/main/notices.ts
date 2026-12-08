import type { OpenRequest } from '../preload/desktopFeatureTypes'

export interface DesktopNotice {
  kind: 'automation' | 'reminder'
  title: string
  body: string
  conversationId: string | null
  at: number | null
}

interface NoticeHost {
  // 业务 API 未就绪时返回 null，本轮跳过。
  port(): number | null
  token: string
  show(notice: DesktopNotice): void
  fetch?: typeof fetch
}

const POLL_MS = 10_000

export async function pollNotices(host: NoticeHost): Promise<void> {
  const port = host.port()
  if (port === null) return
  const response = await (host.fetch ?? fetch)(
    `http://127.0.0.1:${port}/internal/v1/desktop/notices`,
    {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + host.token },
      signal: AbortSignal.timeout(8000),
      redirect: 'error'
    }
  )
  if (!response.ok) return
  for (const notice of (await response.json()) as DesktopNotice[]) host.show(notice)
}

// 主进程负责轮询，窗口关闭后仍能收到通知。上一轮结束后才安排下一轮。
export function startNotices(host: NoticeHost): () => void {
  let stopped = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const tick = async (): Promise<void> => {
    await pollNotices(host).catch(() => {})
    if (!stopped) timer = setTimeout(() => void tick(), POLL_MS)
  }
  timer = setTimeout(() => void tick(), POLL_MS)
  return () => {
    stopped = true
    clearTimeout(timer)
  }
}

export function openRequestFor(notice: DesktopNotice): OpenRequest | null {
  if (notice.kind === 'automation' && notice.conversationId)
    return { kind: 'conversation', conversationId: notice.conversationId }
  if (notice.kind === 'reminder' && notice.at !== null) return { kind: 'calendar', at: notice.at }
  return null
}
