export const workspaceReferenceType = 'application/x-uikana-workspace-reference'

export interface WorkspaceDragReference {
  conversationId: string
  workspacePath: string
  entry: { kind: 'file' | 'directory'; path: string; name: string }
}

export function parseWorkspaceReference(
  raw: string,
  conversationId: string,
  workspacePath: string
): WorkspaceDragReference['entry'] | null {
  try {
    const value = JSON.parse(raw) as Partial<WorkspaceDragReference>
    const entry = value.entry
    if (
      value.conversationId !== conversationId ||
      value.workspacePath !== workspacePath ||
      !workspacePath ||
      !entry
    )
      return null
    if (entry.kind !== 'file' && entry.kind !== 'directory') return null
    if (
      typeof entry.path !== 'string' ||
      !entry.path ||
      entry.path.startsWith('/') ||
      entry.path.includes('\\') ||
      entry.path.split('/').includes('..')
    )
      return null
    if (typeof entry.name !== 'string' || !entry.name) return null
    return { kind: entry.kind, path: entry.path, name: entry.name }
  } catch {
    return null
  }
}
