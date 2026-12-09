import type { BrowserAPI } from './browserTypes'
import type { VaultAPI } from './vaultTypes'
import type { WindowChromeAPI } from './windowChromeTypes'
import type { TerminalAPI } from './terminalTypes'
import type { OrganizerAPI } from './organizerTypes'

export interface SelectedTextFile {
  path: string
  name: string
  size: number
}

export interface WorkspaceSelection {
  path: string
  name?: string
}

export interface KnowledgeSourceSelection {
  path: string
  name: string
  size: number
  mediaType: string
}

export interface SkillPackageSelection {
  path: string
  name: string
  kind: 'file' | 'directory'
}

export type ServiceId = 'business_api' | 'ai_service'
export type ServiceRestartTarget = 'all' | ServiceId
export type ServicePhase = 'stopped' | 'starting' | 'ready' | 'restarting' | 'failed'
export type ServicesOverall =
  'stopped' | 'starting' | 'ready' | 'recovering' | 'degraded' | 'failed'

export type ServiceFailureCode =
  | 'service_binary_missing'
  | 'service_port_in_use'
  | 'service_spawn_failed'
  | 'service_health_timeout'
  | 'service_health_invalid'
  | 'service_process_exited'
  | 'service_shutdown_timeout'
  | 'service_external_not_managed'

export interface ManagedServiceStatus {
  id: ServiceId
  phase: ServicePhase
  managed: boolean
  port: number
  restartAttempt: number
  startedAt: number | null
  readyAt: number | null
  exitCode: number | null
  errorCode: ServiceFailureCode | null
  message: string | null
}

export interface ServiceSupervisorSnapshot {
  generation: number
  overall: ServicesOverall
  businessApi: ManagedServiceStatus
  aiService: ManagedServiceStatus
  updatedAt: number
}

export interface ServiceActionError {
  code: ServiceFailureCode | 'invalid_service_target'
  message: string
}

export interface ServiceActionOut {
  ok: boolean
  snapshot: ServiceSupervisorSnapshot
  error: ServiceActionError | null
}

export type UpdaterPhase =
  | 'idle'
  | 'checking'
  | 'available'
  | 'not_available'
  | 'downloading'
  | 'downloaded'
  | 'error'
  | 'unsupported'

export interface UikanaUpdateInfo {
  version: string
  releaseName: string | null
  releaseDate: string | null
  releaseNotes: string | null
}

export interface UikanaUpdateProgress {
  percent: number
  bytesPerSecond: number
  transferred: number
  total: number
}

export interface UikanaUpdaterSnapshot {
  phase: UpdaterPhase
  currentVersion: string
  updateInfo: UikanaUpdateInfo | null
  progress: UikanaUpdateProgress | null
  error: string | null
  updatedAt: number
}

export interface UikanaUpdaterActionOut {
  ok: boolean
  snapshot: UikanaUpdaterSnapshot
  error: string | null
}

export interface UikanaAPI {
  /** 内置浏览器的标签、导航和下载，下载的 revealOnly 由主进程判定。 */
  browser: BrowserAPI
  desktop: import('./desktopFeatureTypes').DesktopFeaturesAPI
  terminal: TerminalAPI
  organizer: OrganizerAPI
  vault: VaultAPI
  windowChrome: WindowChromeAPI
  fileContext: {
    selectTextFile: () => Promise<SelectedTextFile | null>
    selectImageFiles: () => Promise<{ name: string; mediaType: string; data: Uint8Array }[]>
    saveMarkdown: (name: string, content: string) => Promise<boolean>
  }
  workspace: {
    selectDirectory: () => Promise<WorkspaceSelection | null>
    revealPath: (path: string) => Promise<boolean>
  }
  knowledge: {
    selectFiles: () => Promise<KnowledgeSourceSelection[]>
  }
  extensions: {
    selectSkillPackage: () => Promise<SkillPackageSelection | null>
  }
  services: {
    getStatus: () => Promise<ServiceSupervisorSnapshot>
    restart: (target: ServiceRestartTarget) => Promise<ServiceActionOut>
    openLogs: (target: ServiceRestartTarget) => Promise<ServiceActionOut>
    onStatusChanged: (listener: (snapshot: ServiceSupervisorSnapshot) => void) => () => void
  }
  updater: {
    getStatus: () => Promise<UikanaUpdaterSnapshot>
    check: () => Promise<UikanaUpdaterActionOut>
    download: () => Promise<UikanaUpdaterActionOut>
    install: () => Promise<UikanaUpdaterActionOut>
    onStatusChanged: (listener: (snapshot: UikanaUpdaterSnapshot) => void) => () => void
  }
}

export interface UikanaElectronInfo {
  process: {
    platform: string
    versions: NodeJS.ProcessVersions
  }
}

declare global {
  interface Window {
    electron: UikanaElectronInfo
    api: UikanaAPI
  }
}
