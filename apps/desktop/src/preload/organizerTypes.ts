export type OrganizerKind = 'reminders' | 'calendar'

export interface OrganizerBinding {
  calendarId: string
  label: string
  groupId?: string | null
}

export interface OrganizerState {
  status: 'granted' | 'notDetermined' | 'denied' | 'unsupported'
  targets: { id: string; title: string; source: string }[]
  binding: OrganizerBinding | null
}

export interface OrganizerReport {
  imported: number
  exported: number
  conflicts: number
  pending: number
}

export interface OrganizerAPI {
  status(kind: OrganizerKind): Promise<OrganizerState>
  authorize(kind: OrganizerKind): Promise<OrganizerState>
  bind(kind: OrganizerKind, calendarId: string | null, groupId?: string): Promise<OrganizerState>
  sync(kind: OrganizerKind): Promise<OrganizerReport>
}
