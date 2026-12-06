export interface VaultCandidate {
  candidateId: string
  displayName: string
  isObsidianVault: boolean
}

export interface VaultSettings {
  vaultId: string
  displayName: string
  inboxPath: string
  enabled: boolean
  allowAgentWrites: boolean
}

export interface VaultSummary extends VaultSettings {
  isObsidianVault: boolean
}

export interface VaultAccess {
  token: string
  expiresAt: number
}

export interface VaultAPI {
  discover: () => Promise<VaultCandidate[]>
  selectCandidate: (candidateId: string) => Promise<VaultSummary>
  selectDirectory: () => Promise<VaultSummary | null>
  getAccess: () => Promise<VaultAccess>
}
