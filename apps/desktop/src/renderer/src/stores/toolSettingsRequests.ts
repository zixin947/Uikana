export interface ToolSettingsRequestOwner {
  id: number
  conversationId: string
  controller: AbortController
}

export function createToolSettingsRequestRegistry(): {
  begin: (conversationId: string) => ToolSettingsRequestOwner | null
  owns: (owner: ToolSettingsRequestOwner) => boolean
  finish: (owner: ToolSettingsRequestOwner) => boolean
  cancelExcept: (conversationId: string) => ToolSettingsRequestOwner[]
  isSaving: (conversationId: string) => boolean
} {
  const owners = new Map<string, ToolSettingsRequestOwner>()
  let sequence = 0

  function begin(conversationId: string): ToolSettingsRequestOwner | null {
    if (owners.has(conversationId)) return null
    const owner = {
      id: ++sequence,
      conversationId,
      controller: new AbortController()
    }
    owners.set(conversationId, owner)
    return owner
  }

  function owns(owner: ToolSettingsRequestOwner): boolean {
    return owners.get(owner.conversationId) === owner
  }

  function finish(owner: ToolSettingsRequestOwner): boolean {
    if (!owns(owner)) return false
    owners.delete(owner.conversationId)
    return true
  }

  function cancelExcept(conversationId: string): ToolSettingsRequestOwner[] {
    const cancelled: ToolSettingsRequestOwner[] = []
    for (const [id, owner] of owners) {
      if (id === conversationId) continue
      owners.delete(id)
      owner.controller.abort()
      cancelled.push(owner)
    }
    return cancelled
  }

  function isSaving(conversationId: string): boolean {
    return owners.has(conversationId)
  }

  return { begin, owns, finish, cancelExcept, isSaving }
}
