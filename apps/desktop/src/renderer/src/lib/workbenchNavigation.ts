const conversationPages = ['chat', 'chat-mode', 'favorites'] as const
const pages = [
  ...conversationPages,
  'browser',
  'archived',
  'vault',
  'calendar',
  'todos',
  'child-sessions',
  'project-teams',
  'automations',
  'terminal-input'
] as const

export type ConversationPage = (typeof conversationPages)[number]

export interface WorkbenchNavigation {
  page: string
  conversationPage: ConversationPage
  mode: 'agent' | 'chat'
  settingsPage: string
  isSettingsOpen: boolean
  calendarView: 'week' | 'month'
  calendarAnchor: number | null
}

export function isConversationPage(page: string): page is ConversationPage {
  return conversationPages.some((candidate) => candidate === page)
}

export function parseWorkbenchNavigation(raw: string | null): WorkbenchNavigation | null {
  try {
    const data: Partial<WorkbenchNavigation> | null = JSON.parse(raw ?? 'null')
    if (!data?.page || !pages.some((page) => page === data.page)) return null
    const mode = data.mode === 'chat' ? 'chat' : 'agent'
    const anchor = data.calendarAnchor
    return {
      page: data.page,
      mode,
      conversationPage:
        data.conversationPage && isConversationPage(data.conversationPage)
          ? data.conversationPage
          : mode === 'chat'
            ? 'chat-mode'
            : 'chat',
      settingsPage: typeof data.settingsPage === 'string' ? data.settingsPage : 'model',
      isSettingsOpen: data.isSettingsOpen === true,
      calendarView: data.calendarView === 'month' ? 'month' : 'week',
      calendarAnchor:
        typeof anchor === 'number' && Number.isFinite(new Date(anchor).getTime()) ? anchor : null
    }
  } catch {
    return null
  }
}
