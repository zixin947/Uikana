import { computed, reactive, ref, shallowRef, watch } from 'vue'
import { defineStore } from 'pinia'
// @ts-expect-error 零依赖聚焦测试由 Node 直接加载真实 store，需要显式扩展名。
import { useServicesStore } from './services.ts'
// @ts-expect-error 与直接加载源码的 Node 测试共用同一模块。
import { useComposerDraftsStore } from './composerDrafts.ts'
// @ts-expect-error 与直接加载源码的 Node 测试共用同一模块。
import { useLatestRequest } from '../lib/usePending.ts'

export type SkillValidationStatus = 'valid' | 'invalid'
export type McpTransport = 'stdio' | 'streamable_http'
export type McpRuntimeStatus = 'unknown' | 'starting' | 'connected' | 'degraded' | 'stopped'
export type McpCapabilityType = 'tool' | 'resource' | 'prompt'

export interface SkillValidationErrorOut {
  code?: string
  message?: string
  field?: string | null
}

export interface SkillOut {
  id: string
  revision: number
  name: string
  description: string
  license: string | null
  compatibility: string | null
  metadata: Record<string, string>
  allowedTools: string[]
  enabled: boolean
  version: string | null
  contentSha256: string
  validationStatus: SkillValidationStatus
  validationErrors: SkillValidationErrorOut[]
  resourceCount: number
  totalBytes: number
  createdAt: number
  updatedAt: number
}

export interface SkillResourceMetadata {
  relativePath: string
  mediaType: string | null
  size: number
  binary: boolean
}

export interface SkillResourceContentOut extends SkillResourceMetadata {
  content: string | null
}

export interface SkillDetailOut extends SkillOut {
  instructions: string
  resources?: SkillResourceMetadata[]
}

export interface SkillCreateIn {
  name: string
  description: string
  instructions: string
  license: string | null
  compatibility: string | null
  metadata: Record<string, string>
  allowedTools: string[]
  enabled: boolean
}

export interface SkillImportLocalIn {
  path: string
  enabled: boolean
}

export type SkillUpdateFields = Partial<SkillCreateIn>
export type SkillUpdateIn = SkillUpdateFields & { expectedRevision: number }

export interface McpSecretValueIn {
  name: string
  value: string
}

export interface McpStdioConfigIn {
  command: string
  args: string[]
  env: Record<string, string>
  secretEnvNames: string[]
  networkAccess: boolean
}

export interface McpHttpConfigIn {
  url: string
  headers: Record<string, string>
  secretHeaderNames: string[]
}

export interface McpServerCreateIn {
  name: string
  slug: string
  transport: McpTransport
  enabled: boolean
  stdio: McpStdioConfigIn | null
  http: McpHttpConfigIn | null
  secretValues: McpSecretValueIn[]
}

export type McpServerUpdateIn = Partial<McpServerCreateIn> & {
  clearSecretNames?: string[]
}

export type McpEditField =
  | 'name'
  | 'slug'
  | 'transport'
  | 'enabled'
  | 'command'
  | 'args'
  | 'env'
  | 'secretNames'
  | 'networkAccess'
  | 'url'
  | 'headers'
  | 'secretValues'
  | 'clearSecretNames'

export interface McpUpdatePayloadResult {
  payload: McpServerUpdateIn | null
  error: string
}

export interface McpStdioConfigOut {
  command: string
  args: string[]
  env: Record<string, string>
  secretEnvNames: string[]
  networkAccess: boolean
}

export interface McpHttpConfigOut {
  url: string
  headers: Record<string, string>
  secretHeaderNames: string[]
}

export interface McpSecretStateOut {
  name: string
  configured: boolean
}

export interface McpServerOut {
  id: string
  name: string
  slug: string
  transport: McpTransport
  enabled: boolean
  stdio: McpStdioConfigOut | null
  http: McpHttpConfigOut | null
  secretStates: McpSecretStateOut[]
  configRevision: number
  configSha256: string
  runtimeStatus: McpRuntimeStatus
  negotiatedProtocolVersion: string | null
  toolCount: number
  resourceCount: number
  promptCount: number
  lastErrorCode: string | null
  lastCheckedAt: number | null
  createdAt: number
  updatedAt: number
}

export type McpServerDetailOut = McpServerOut

export interface McpProbeOut {
  serverId?: string
  runtimeStatus?: McpRuntimeStatus
  negotiatedProtocolVersion?: string | null
  toolCount?: number
  resourceCount?: number
  promptCount?: number
  errorCode?: string | null
  message?: string | null
}

export interface McpRuntimeContextIn {
  workspaceId: string | null
}

export interface ConversationExtensionOverridesOut {
  conversationId: string
  disabledSkillIds: string[]
  disabledMcpServerIds: string[]
  revision: number
  updatedAt: number
}

export interface ConversationExtensionOverridesIn {
  disabledSkillIds: string[]
  disabledMcpServerIds: string[]
  expectedRevision: number
}

export interface McpCapabilityItem {
  id: string
  name: string
  description: string
  type: McpCapabilityType
  inputSchema: Record<string, unknown> | null
}

export interface ExtensionActivity {
  id: string
  conversationId: string
  runId: string
  kind: 'skill' | 'mcp_tool' | 'mcp_approval' | 'mcp_degraded' | 'extension_install'
  name: string
  status: 'running' | 'completed' | 'failed' | 'degraded'
  detail: string
  retryable: boolean
  updatedAt: number
}

interface CapabilityPage {
  serverId: string
  workspaceId: string | null
  type: McpCapabilityType
  items: McpCapabilityItem[]
  nextCursor: string | null
  readAt: number
  loading: boolean
  error: string
  failedCursor: string | null
}

type Registry = 'skill' | 'mcp'

interface PageOut<T> {
  items: T[]
  nextCursor: string | null
}

interface ExtensionContextToken {
  generation: number
  readyCycle: number
  serviceGeneration: number
}

interface OverrideContextToken extends ExtensionContextToken {
  conversationId: string
}

interface OperationOwner extends ExtensionContextToken {
  id: number
  key: string
  controller: AbortController
}

interface ApiErrorBody {
  code?: string
  message?: string
  detail?: unknown
}

class ExtensionApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(message: string, status: number, code: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'

export function createSkillIdsRequest(skillIds: string[]): { skillIds: string[] } {
  return { skillIds: [...new Set(skillIds.filter(Boolean))] }
}

export function createMcpUpdatePayload(
  candidate: McpServerCreateIn,
  dirtyFields: McpEditField[],
  clearSecretNames: string[] = []
): McpUpdatePayloadResult {
  const dirty = new Set(dirtyFields)
  const payload: McpServerUpdateIn = {}
  if (dirty.has('name')) payload.name = candidate.name
  if (dirty.has('slug')) payload.slug = candidate.slug
  if (dirty.has('transport')) payload.transport = candidate.transport
  if (dirty.has('enabled')) payload.enabled = candidate.enabled

  const stdioDirty = ['command', 'args', 'env', 'secretNames', 'networkAccess'].some((field) =>
    dirty.has(field as McpEditField)
  )
  const httpDirty = ['url', 'headers', 'secretNames'].some((field) =>
    dirty.has(field as McpEditField)
  )
  const runtimeDirty = dirty.has('transport') || stdioDirty || httpDirty

  if (runtimeDirty && candidate.transport === 'stdio') {
    if (!dirty.has('command') || !dirty.has('args') || !dirty.has('env')) {
      return {
        payload: null,
        error: '修改 stdio 运行配置时，请完整重新填写 Executable、Args 和环境变量。'
      }
    }
    if (!candidate.stdio?.command.trim()) {
      return { payload: null, error: 'Executable 不能为空。' }
    }
    payload.stdio = candidate.stdio
    if (dirty.has('transport')) payload.http = null
  }

  if (runtimeDirty && candidate.transport === 'streamable_http') {
    if (!dirty.has('url') || !dirty.has('headers')) {
      return {
        payload: null,
        error: '修改 Streamable HTTP 配置时，请完整重新填写 URL 和 Headers。'
      }
    }
    if (!candidate.http?.url.trim()) {
      return { payload: null, error: 'Streamable HTTP URL 不能为空。' }
    }
    payload.http = candidate.http
    if (dirty.has('transport')) payload.stdio = null
  }

  if (dirty.has('secretValues') && candidate.secretValues.length) {
    payload.secretValues = candidate.secretValues
  }
  if (dirty.has('clearSecretNames')) {
    payload.clearSecretNames = clearSecretNames
  }
  if (!Object.keys(payload).length) {
    return { payload: null, error: '没有需要保存的更改。' }
  }
  return { payload, error: '' }
}

export const useExtensionsStore = defineStore('extensions', () => {
  const servicesStore = useServicesStore()
  const drafts = useComposerDraftsStore()
  const panelTab = ref<'skills' | 'mcp' | 'builtin'>('skills')
  const registryRead = useLatestRequest()
  const skillRead = useLatestRequest()
  const serverRead = useLatestRequest()
  const resourcesRead = useLatestRequest()
  const previewRead = useLatestRequest()
  const skillRegistryError = ref('')
  const mcpRegistryError = ref('')
  const skillResourceError = ref('')
  let failedResourceCursor: string | null = null
  const previewError = ref('')
  const previewPath = ref('')
  const skillPageError = ref('')
  const mcpPageError = ref('')
  const skillConflictId = ref('')
  const mcpConflictId = ref('')
  const staleSkills = shallowRef<SkillOut[] | null>(null)
  const staleServers = shallowRef<McpServerOut[] | null>(null)
  let refreshQueued = false
  const skills = ref<SkillOut[]>([])
  const skillNextCursor = ref<string | null>(null)
  const selectedSkillId = ref('')
  const selectedSkillDetail = ref<SkillDetailOut | null>(null)
  const selectedSkillResources = ref<SkillResourceMetadata[]>([])
  const skillResourceNextCursor = ref<string | null>(null)
  const selectedSkillResource = ref<SkillResourceContentOut | null>(null)
  const mcpServers = ref<McpServerOut[]>([])
  const mcpNextCursor = ref<string | null>(null)
  const selectedMcpServerId = ref('')
  const selectedMcpServerDetail = ref<McpServerDetailOut | null>(null)
  const visibleSkills = computed(() => staleSkills.value ?? skills.value)
  const visibleMcpServers = computed(() => staleServers.value ?? mcpServers.value)
  const capabilityTtlMs = 60_000
  const capabilityPages = reactive(new Map<string, CapabilityPage>())
  const capabilityRequests = new Map<string, { controller: AbortController; task: Promise<void> }>()
  const lastCapabilityWorkspace = ref<string | null>(null)
  // 旧调用方只读取最近请求的工作区，界面按明确的工作区查找。
  const mcpCapabilities = computed(() => {
    const result: Record<string, Record<McpCapabilityType, McpCapabilityItem[]>> = Object.create(
      null
    )
    for (const page of capabilityPages.values()) {
      if (page.workspaceId !== lastCapabilityWorkspace.value) continue
      const group = (result[page.serverId] ??= { tool: [], resource: [], prompt: [] })
      group[page.type] = page.items
    }
    return result
  })
  const activitiesByConversation = ref<Record<string, ExtensionActivity[]>>({})
  const isLoading = ref(false)
  const isLoadingSkillDetail = ref(false)
  const isLoadingMcpDetail = ref(false)
  const isLoadingMoreSkills = ref(false)
  const isLoadingMoreMcp = ref(false)
  const isLoadingSkillResources = ref(false)
  const isLoadingSkillResource = ref(false)
  const pendingActionKeys = ref<string[]>([])
  const activeConversationId = ref('')
  const disabledSkillIds = ref<string[]>([])
  const disabledMcpServerIds = ref<string[]>([])
  const overridesRevision = ref(1)
  const overridesKnown = ref(false)
  const isLoadingOverrides = ref(false)
  const isSavingOverrides = ref(false)
  const overridesError = ref('')
  const loadError = ref('')
  const skillError = ref('')
  const mcpError = ref('')
  const integrationUnavailable = ref(false)
  const globalRegistryLoaded = ref(false)

  let generation = 0
  let overrideGeneration = 0
  const registryRevision = { skill: 0, mcp: 0 }
  let operationId = 0
  const reads = new Map<AbortController, { target: Registry; id?: string }>()
  const operationOwners = new Map<string, OperationOwner>()
  const eventKeys = new Set<string>()
  let overrideReadController: AbortController | null = null
  let overrideWriteOwner: OperationOwner | null = null
  let serviceOwnerKey = ''
  let serviceOwnerReady = false
  let serviceSyncPromise: Promise<void> | null = null

  const enabledSkills = computed(() =>
    skills.value.filter((skill) => skill.enabled && skill.validationStatus === 'valid')
  )
  const enabledSkillCount = computed(() => skills.value.filter((skill) => skill.enabled).length)
  const enabledMcpCount = computed(() => mcpServers.value.filter((server) => server.enabled).length)

  watch(
    () =>
      [
        servicesStore.businessReady,
        servicesStore.readyCycle,
        servicesStore.snapshot?.generation ?? 0
      ] as const,
    ([ready, readyCycle, serviceGeneration]) => {
      void syncServiceState(ready, readyCycle, serviceGeneration)
    },
    { immediate: true }
  )

  async function syncServiceState(
    ready: boolean,
    readyCycle: number,
    serviceGeneration: number
  ): Promise<void> {
    const ownerKey = `${serviceGeneration}:${readyCycle}:${ready ? 'ready' : 'unavailable'}`
    if (ownerKey === serviceOwnerKey) {
      if (serviceSyncPromise) await serviceSyncPromise
      return
    }

    serviceOwnerKey = ownerKey
    serviceOwnerReady = ready
    if (!ready) {
      invalidateForServiceLoss()
      return
    }

    invalidateContext()
    resetRegistryState()
    clearErrors()
    const conversationId = activeConversationId.value
    const promise = Promise.all([
      activateGlobalRegistry(true),
      conversationId ? activateConversationOverrides(conversationId, true, true) : Promise.resolve()
    ]).then(() => undefined)
    serviceSyncPromise = promise
    try {
      await promise
    } finally {
      if (serviceSyncPromise === promise) serviceSyncPromise = null
    }
  }

  function invalidateForServiceLoss(): void {
    invalidateContext()
    beginOverrideContext(activeConversationId.value)
    resetRegistryState()
    disabledSkillIds.value = []
    disabledMcpServerIds.value = []
    overridesRevision.value = 1
    overridesKnown.value = false
    loadError.value = servicesStore.businessUnavailableMessage
    overridesError.value = servicesStore.businessUnavailableMessage
    integrationUnavailable.value = true
  }

  function resetRegistryState(): void {
    selectedSkillId.value = ''
    selectedSkillDetail.value = null
    selectedSkillResources.value = []
    skillResourceNextCursor.value = null
    selectedSkillResource.value = null
    selectedMcpServerId.value = ''
    selectedMcpServerDetail.value = null
    skills.value = []
    mcpServers.value = []
    skillNextCursor.value = null
    mcpNextCursor.value = null
    staleSkills.value = null
    staleServers.value = null
    clearMcpCapabilities()
    globalRegistryLoaded.value = false
  }

  async function activateGlobalRegistry(force = false): Promise<void> {
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      loadError.value = servicesStore.businessUnavailableMessage
      return
    }
    if (!force && (globalRegistryLoaded.value || isLoading.value)) return
    await refreshGlobalRegistry()
  }

  async function refreshGlobalRegistry(manual = true, only?: Registry): Promise<void> {
    const token = currentToken()
    if (!token) {
      integrationUnavailable.value = true
      loadError.value = servicesStore.businessUnavailableMessage
      return
    }
    if (!manual && isLoading.value) {
      refreshQueued = true
      return
    }
    const signal = registryRead.begin()
    isLoading.value = true
    const targets: Registry[] = only ? [only] : ['skill', 'mcp']
    await Promise.all(
      targets.map(async (target) => {
        const revision = ++registryRevision[target]
        const isCurrent = (): boolean =>
          !signal.aborted && ownsToken(token) && registryRevision[target] === revision
        try {
          if (target === 'skill') {
            await loadSkills(token, isCurrent, signal)
          } else {
            await loadMcpServers(token, isCurrent, signal)
          }
        } catch (error) {
          if (!isCurrent()) return
          const message = getExtensionErrorMessage(error, '读取失败，请重试。')
          // 旧行仅供查看，不参与聊天选择、分页或写操作。
          if (target === 'skill') {
            staleSkills.value ??= skills.value
            skills.value = []
            skillRegistryError.value = 'Skills：' + message
          } else {
            staleServers.value ??= mcpServers.value
            mcpServers.value = []
            mcpRegistryError.value = 'MCP：' + message
          }
          if (isIntegrationUnavailable(error)) integrationUnavailable.value = true
        }
      })
    )
    if (signal.aborted || !ownsToken(token)) return
    loadError.value = skillRegistryError.value || mcpRegistryError.value
    globalRegistryLoaded.value = !loadError.value
    if (!loadError.value) integrationUnavailable.value = false
    isLoading.value = false
    if (refreshQueued) {
      refreshQueued = false
      await refreshGlobalRegistry(false)
    }
  }

  async function activateConversationOverrides(
    conversationId: string | null,
    businessReady = servicesStore.canLoadBusinessData,
    force = false
  ): Promise<void> {
    const normalized = conversationId?.trim() ?? ''
    if (
      !force &&
      normalized === activeConversationId.value &&
      (overridesKnown.value || isLoadingOverrides.value)
    ) {
      return
    }
    const token = beginOverrideContext(normalized)
    activeConversationId.value = normalized
    disabledSkillIds.value = []
    disabledMcpServerIds.value = []
    overridesRevision.value = 1
    overridesKnown.value = false
    overridesError.value = ''
    if (!normalized || !businessReady) {
      if (!businessReady) overridesError.value = servicesStore.businessUnavailableMessage
      return
    }
    isLoadingOverrides.value = true
    const controller = new AbortController()
    overrideReadController = controller
    try {
      const data = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(normalized)}/extension-overrides`,
        { signal: controller.signal }
      )
      if (!ownsOverrideToken(token)) return
      const normalizedOverrides = normalizeOverrides(data, normalized)
      if (normalizedOverrides.conversationId !== normalized)
        throw new Error('会话扩展设置归属不符，请重试。')
      disabledSkillIds.value = normalizedOverrides.disabledSkillIds
      disabledMcpServerIds.value = normalizedOverrides.disabledMcpServerIds
      overridesRevision.value = normalizedOverrides.revision
      overridesKnown.value = true
    } catch (error) {
      if (ownsOverrideToken(token) && !isAbortError(error)) {
        overridesError.value = getExtensionErrorMessage(error, '读取会话扩展设置失败。')
      }
    } finally {
      if (overrideReadController === controller) overrideReadController = null
      if (ownsOverrideToken(token)) isLoadingOverrides.value = false
    }
  }

  async function registryPage<T extends { id: string }>(
    token: ExtensionContextToken,
    path: string,
    normalize: (value: unknown) => T,
    count: number,
    selection: () => string,
    isCurrent: () => boolean,
    signal?: AbortSignal,
    cursor?: string
  ): Promise<PageOut<T> | null> {
    const seen = new Set<string>()
    const items = new Map<string, T>()
    // 刷新时先在内存重建已展开的页，找到选中项后再一次替换。
    do {
      const query = new URLSearchParams({ limit: '50' })
      if (cursor) {
        if (seen.has(cursor)) throw new Error('分页游标重复，请刷新列表。')
        seen.add(cursor)
        query.set('cursor', cursor)
      }
      const page = await readJson<PageOut<unknown>>(path + '?' + query, token, signal)
      if (!page || !isCurrent()) return null
      for (const entry of page.items) {
        const item = normalize(entry)
        items.set(item.id, item)
      }
      cursor = page.nextCursor || undefined
    } while (cursor && (items.size < count || (selection() && !items.has(selection()))))
    return { items: [...items.values()], nextCursor: cursor ?? null }
  }

  async function loadSkills(
    token: ExtensionContextToken,
    isCurrent: () => boolean,
    signal: AbortSignal
  ): Promise<void> {
    const page = await registryPage(
      token,
      '/api/v1/skills',
      normalizeSkill,
      visibleSkills.value.length,
      () => selectedSkillId.value,
      isCurrent,
      signal
    )
    if (!page || !isCurrent()) return
    skills.value = page.items
    skillNextCursor.value = page.nextCursor
    staleSkills.value = null
    skillRegistryError.value = ''
    skillPageError.value = ''
    const id = selectedSkillId.value
    if (!id) return
    const item = page.items.find((skill) => skill.id === id)
    if (!item) await selectSkill('')
    else if (
      selectedSkillDetail.value?.revision !== item.revision ||
      selectedSkillDetail.value.contentSha256 !== item.contentSha256
    )
      await selectSkill(id)
    else selectedSkillDetail.value = { ...selectedSkillDetail.value, ...item }
  }

  async function loadMcpServers(
    token: ExtensionContextToken,
    isCurrent: () => boolean,
    signal: AbortSignal
  ): Promise<void> {
    const page = await registryPage(
      token,
      '/api/v1/mcp-servers',
      normalizeMcpServer,
      visibleMcpServers.value.length,
      () => selectedMcpServerId.value,
      isCurrent,
      signal
    )
    if (!page || !isCurrent()) return
    const before = new Map(visibleMcpServers.value.map((server) => [server.id, server]))
    for (const server of page.items) {
      const previous = before.get(server.id)
      if (
        previous?.configRevision !== server.configRevision ||
        previous.configSha256 !== server.configSha256 ||
        previous.lastCheckedAt !== server.lastCheckedAt
      )
        clearMcpCapabilities(server.id)
      before.delete(server.id)
    }
    for (const id of before.keys()) clearMcpCapabilities(id)
    mcpServers.value = page.items
    mcpNextCursor.value = page.nextCursor
    staleServers.value = null
    mcpRegistryError.value = ''
    mcpPageError.value = ''
    if (!selectedMcpServerId.value) return
    serverRead.cancel()
    isLoadingMcpDetail.value = false
    selectedMcpServerDetail.value =
      page.items.find((server) => server.id === selectedMcpServerId.value) ?? null
    if (!selectedMcpServerDetail.value) selectedMcpServerId.value = ''
  }

  async function loadMoreSkills(): Promise<void> {
    const token = currentToken()
    const cursor = skillNextCursor.value
    if (
      !token ||
      !cursor ||
      isLoading.value ||
      isLoadingMoreSkills.value ||
      skillRegistryError.value
    )
      return
    const revision = registryRevision.skill
    const current = (): boolean => ownsToken(token) && registryRevision.skill === revision
    isLoadingMoreSkills.value = true
    skillPageError.value = ''
    try {
      const page = await registryPage(
        token,
        '/api/v1/skills',
        normalizeSkill,
        0,
        () => '',
        current,
        undefined,
        cursor
      )
      if (!page || !current()) return
      skills.value = mergeById(skills.value, page.items)
      skillNextCursor.value = page.nextCursor
    } catch (error) {
      if (current())
        skillPageError.value = getExtensionErrorMessage(error, '继续读取 Skills 失败。')
    } finally {
      if (ownsToken(token)) isLoadingMoreSkills.value = false
    }
  }

  async function loadMoreMcpServers(): Promise<void> {
    const token = currentToken()
    const cursor = mcpNextCursor.value
    if (!token || !cursor || isLoading.value || isLoadingMoreMcp.value || mcpRegistryError.value)
      return
    const revision = registryRevision.mcp
    const current = (): boolean => ownsToken(token) && registryRevision.mcp === revision
    isLoadingMoreMcp.value = true
    mcpPageError.value = ''
    try {
      const page = await registryPage(
        token,
        '/api/v1/mcp-servers',
        normalizeMcpServer,
        0,
        () => '',
        current,
        undefined,
        cursor
      )
      if (!page || !current()) return
      mcpServers.value = mergeById(mcpServers.value, page.items)
      mcpNextCursor.value = page.nextCursor
    } catch (error) {
      if (current()) mcpPageError.value = getExtensionErrorMessage(error, '继续读取 MCP 服务失败。')
    } finally {
      if (ownsToken(token)) isLoadingMoreMcp.value = false
    }
  }

  async function selectSkill(skillId: string): Promise<SkillDetailOut | null> {
    const signal = skillRead.begin()
    const changed = selectedSkillId.value !== skillId
    selectedSkillId.value = skillId
    skillError.value = ''
    isLoadingSkillDetail.value = false
    if (changed || !skillId) {
      selectedSkillDetail.value = null
      selectedSkillResources.value = []
      skillResourceNextCursor.value = null
    }
    resourcesRead.cancel()
    previewRead.cancel()
    isLoadingSkillResources.value = false
    isLoadingSkillResource.value = false
    skillResourceError.value = ''
    previewError.value = ''
    previewPath.value = ''
    selectedSkillResource.value = null
    const token = currentToken()
    if (!skillId || !token) return null
    const current = (): boolean =>
      !signal.aborted && ownsToken(token) && selectedSkillId.value === skillId
    isLoadingSkillDetail.value = true
    const resources = loadSkillResources(skillId, token)
    try {
      const data = await readJson<unknown>(
        `/api/v1/skills/${encodeURIComponent(skillId)}`,
        token,
        signal,
        skillId
      )
      if (!data || !current()) return null
      const detail = normalizeSkillDetail(data)
      if (detail.id !== skillId || !detail.revision)
        throw new Error('Skill 详情与目标不符，请重试。')
      const listed = skills.value.find((item) => item.id === skillId)
      if (listed && listed.revision > detail.revision) throw new Error('Skill 已更新，请重读详情。')
      selectedSkillDetail.value = detail
      if (listed && detail.revision > listed.revision) upsertSkill(detail)
      return detail
    } catch (error) {
      if (current()) skillError.value = getExtensionErrorMessage(error, '读取 Skill 详情失败。')
      return null
    } finally {
      if (current()) isLoadingSkillDetail.value = false
      await resources
    }
  }

  async function selectMcpServer(serverId: string): Promise<McpServerOut | null> {
    const signal = serverRead.begin()
    if (selectedMcpServerId.value !== serverId || !serverId) selectedMcpServerDetail.value = null
    selectedMcpServerId.value = serverId
    isLoadingMcpDetail.value = false
    mcpError.value = ''
    const token = currentToken()
    if (!serverId || !token) return null
    const current = (): boolean =>
      !signal.aborted && ownsToken(token) && selectedMcpServerId.value === serverId
    isLoadingMcpDetail.value = true
    try {
      const data = await readJson<unknown>(
        `/api/v1/mcp-servers/${encodeURIComponent(serverId)}`,
        token,
        signal,
        serverId
      )
      if (!data || !current()) return null
      const detail = normalizeMcpServer(data)
      if (detail.id !== serverId || !detail.configRevision)
        throw new Error('MCP 详情与目标不符，请重试。')
      const listed = mcpServers.value.find((server) => server.id === serverId)
      if (listed && listed.configRevision > detail.configRevision)
        throw new Error('MCP 配置已更新，请重读详情。')
      if (listed?.configRevision !== detail.configRevision) clearMcpCapabilities(serverId)
      selectedMcpServerDetail.value = detail
      if (listed) upsertMcpServer(detail)
      return detail
    } catch (error) {
      if (current()) mcpError.value = getExtensionErrorMessage(error, '读取 MCP 服务详情失败。')
      return null
    } finally {
      if (current()) isLoadingMcpDetail.value = false
    }
  }

  async function createSkill(payload: SkillCreateIn): Promise<SkillOut | null> {
    const created = await runWrite<unknown>(
      'skill:create',
      async (signal) =>
        requestJson(`/api/v1/skills`, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(payload),
          signal
        }),
      'skill'
    )
    if (!created) return null
    const normalized = normalizeSkill(created)
    upsertSkill(normalized)
    await selectSkill(normalized.id)
    return normalized
  }

  async function importLocalSkill(payload: SkillImportLocalIn): Promise<SkillOut | null> {
    const imported = await runWrite<unknown>(
      'skill:import-local',
      async (signal) =>
        requestJson(`/api/v1/skills/import-local`, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(payload),
          signal
        }),
      'skill'
    )
    if (!imported) return null
    const normalized = normalizeSkill(imported)
    upsertSkill(normalized)
    await selectSkill(normalized.id)
    return normalized
  }

  async function updateSkill(
    skillId: string,
    payload: SkillUpdateFields,
    expectedRevision?: number
  ): Promise<SkillDetailOut | null> {
    const current =
      selectedSkillDetail.value?.id === skillId
        ? selectedSkillDetail.value
        : skills.value.find((skill) => skill.id === skillId)
    const revision = expectedRevision ?? current?.revision
    if (
      !revision ||
      !current ||
      (expectedRevision !== undefined && current.revision !== expectedRevision)
    ) {
      skillConflictId.value = skillId
      skillError.value = '缺少 Skill 最新版本，请重新加载后再保存。'
      return null
    }
    const requestPayload: SkillUpdateIn = { ...payload, expectedRevision: revision }
    const updated = await runWrite<unknown>(
      `skill:update:${skillId}`,
      (signal) =>
        requestJson(`/api/v1/skills/${encodeURIComponent(skillId)}`, {
          method: 'PATCH',
          headers: jsonHeaders(),
          body: JSON.stringify(requestPayload),
          signal
        }),
      'skill'
    )
    if (!updated) return null
    const detail = normalizeSkillDetail(updated)
    if (detail.id !== skillId || detail.revision < revision) {
      skillError.value = 'Skill 保存回执与目标或版本不符，请重新读取。'
      return null
    }
    if (skillConflictId.value === skillId) skillConflictId.value = ''
    upsertSkill(detail)
    if (selectedSkillId.value === skillId) selectedSkillDetail.value = detail
    return detail
  }

  async function setSkillEnabled(skill: SkillOut, enabled: boolean): Promise<boolean> {
    if (enabled && skill.validationStatus === 'invalid') {
      skillError.value = '无效 Skill 不能启用，请先修复并重新验证。'
      return false
    }
    return Boolean(await updateSkill(skill.id, { enabled }, skill.revision))
  }

  async function validateSkill(skillId: string): Promise<boolean> {
    const result = await runWrite<unknown>(
      `skill:validate:${skillId}`,
      (signal) =>
        requestJson(`/api/v1/skills/${encodeURIComponent(skillId)}/validate`, {
          method: 'POST',
          signal
        }),
      'skill'
    )
    if (!result) return false
    if (selectedSkillId.value === skillId) return Boolean(await selectSkill(skillId))
    await refreshGlobalRegistry(true, 'skill')
    return !skillRegistryError.value
  }

  async function loadSkillResources(
    skillId: string,
    token: ExtensionContextToken | null = currentToken(),
    cursor: string | null = null,
    append = false
  ): Promise<void> {
    if (!token || !ownsToken(token) || selectedSkillId.value !== skillId) return
    const signal = resourcesRead.begin()
    const current = (): boolean =>
      !signal.aborted && ownsToken(token) && selectedSkillId.value === skillId
    isLoadingSkillResources.value = true
    skillResourceError.value = ''
    try {
      const query = new URLSearchParams({ limit: '50' })
      if (cursor) query.set('cursor', cursor)
      const page = await readJson<PageOut<unknown>>(
        `/api/v1/skills/${encodeURIComponent(skillId)}/resources?${query}`,
        token,
        signal,
        skillId
      )
      if (!page || !current()) return
      const incoming = Array.isArray(page.items) ? page.items.map(normalizeSkillResource) : []
      selectedSkillResources.value = append
        ? mergeByRelativePath(selectedSkillResources.value, incoming)
        : incoming
      skillResourceNextCursor.value = nullableString(page.nextCursor)
    } catch (error) {
      if (current()) {
        failedResourceCursor = cursor
        skillResourceError.value = getExtensionErrorMessage(error, '读取 Skill 资源失败。')
      }
    } finally {
      if (current()) isLoadingSkillResources.value = false
    }
  }

  async function retrySkillResources(): Promise<void> {
    if (!selectedSkillId.value || !skillResourceError.value || isLoadingSkillResources.value) return
    await loadSkillResources(
      selectedSkillId.value,
      currentToken(),
      failedResourceCursor,
      Boolean(failedResourceCursor)
    )
  }

  async function loadMoreSkillResources(): Promise<void> {
    if (!selectedSkillId.value || !skillResourceNextCursor.value || isLoadingSkillResources.value)
      return
    await loadSkillResources(
      selectedSkillId.value,
      currentToken(),
      skillResourceNextCursor.value,
      true
    )
  }

  async function readSkillResource(relativePath: string): Promise<void> {
    const skillId = selectedSkillId.value
    const token = currentToken()
    if (!skillId || !token) return
    const signal = previewRead.begin()
    previewPath.value = relativePath
    const current = (): boolean =>
      !signal.aborted &&
      ownsToken(token) &&
      selectedSkillId.value === skillId &&
      previewPath.value === relativePath
    isLoadingSkillResource.value = true
    selectedSkillResource.value = null
    previewError.value = ''
    try {
      const resource = await readJson<unknown>(
        `/api/v1/skills/${encodeURIComponent(skillId)}/resources/${encodeURIComponent(relativePath)}`,
        token,
        signal,
        skillId
      )
      if (!resource || !current()) return
      const preview = normalizeSkillResourceContent(resource)
      if (preview.relativePath !== relativePath) throw new Error('资源路径已变化，请重试。')
      selectedSkillResource.value = preview
    } catch (error) {
      if (current())
        previewError.value = getExtensionErrorMessage(error, '读取 Skill 资源内容失败。')
    } finally {
      if (current()) isLoadingSkillResource.value = false
    }
  }

  async function deleteSkill(skillId: string): Promise<boolean> {
    const result = await runWrite<boolean>(
      `skill:delete:${skillId}`,
      async (signal) => {
        await requestJson(`/api/v1/skills/${encodeURIComponent(skillId)}`, {
          method: 'DELETE',
          signal
        })
        return true
      },
      'skill'
    )
    if (!result) return false
    skills.value = skills.value.filter((skill) => skill.id !== skillId)
    if (selectedSkillId.value === skillId) await selectSkill('')
    for (const draft of Object.values(drafts.drafts)) {
      if (draft.skillIds.includes(skillId))
        draft.skillIds = draft.skillIds.filter((id) => id !== skillId)
    }
    return true
  }

  async function createMcpServer(payload: McpServerCreateIn): Promise<McpServerOut | null> {
    const created = await runWrite<unknown>(
      'mcp:create',
      (signal) =>
        requestJson(`/api/v1/mcp-servers`, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(payload),
          signal
        }),
      'mcp'
    )
    if (!created) return null
    const normalized = normalizeMcpServer(created)
    upsertMcpServer(normalized)
    await selectMcpServer(normalized.id)
    return normalized
  }

  async function updateMcpServer(
    serverId: string,
    payload: McpServerUpdateIn,
    base?: Pick<McpServerOut, 'id' | 'configRevision' | 'configSha256'>
  ): Promise<McpServerOut | null> {
    const updated = await runWrite<unknown>(
      `mcp:update:${serverId}`,
      async (signal) => {
        const path = `/api/v1/mcp-servers/${encodeURIComponent(serverId)}`
        // MCP 更新没有条件写入字段，提交前核对原配置，禁止自动重放。
        if (base) {
          const current = normalizeMcpServer(await requestJson(path, { signal }))
          if (
            signal.aborted ||
            current.id !== serverId ||
            base.id !== serverId ||
            !base.configRevision ||
            base.configRevision !== current.configRevision ||
            base.configSha256 !== current.configSha256
          ) {
            throw new ExtensionApiError('MCP 配置已变化。', 409, 'mcp_revision_conflict')
          }
        }
        return requestJson(path, {
          method: 'PATCH',
          headers: jsonHeaders(),
          body: JSON.stringify(payload),
          signal
        })
      },
      'mcp'
    )
    if (!updated) return null
    const normalized = normalizeMcpServer(updated)
    if (normalized.id !== serverId || (base && normalized.configRevision < base.configRevision)) {
      mcpError.value = '服务保存回执与目标或版本不符，请重新读取。'
      return null
    }
    if (mcpConflictId.value === serverId) mcpConflictId.value = ''
    upsertMcpServer(normalized)
    clearMcpCapabilities(serverId)
    return normalized
  }

  async function setMcpServerEnabled(server: McpServerOut, enabled: boolean): Promise<boolean> {
    return Boolean(await updateMcpServer(server.id, { enabled }, server))
  }

  async function testMcpServer(
    serverId: string,
    runtimeWorkspaceId: string | null = null
  ): Promise<McpProbeOut | null> {
    const probe = await runWrite<McpProbeOut>(
      `mcp:test:${serverId}`,
      (signal) =>
        requestJson(`/api/v1/mcp-servers/${encodeURIComponent(serverId)}/test`, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ workspaceId: runtimeWorkspaceId } satisfies McpRuntimeContextIn),
          signal
        }),
      'mcp'
    )
    return applyMcpProbe(serverId, probe)
  }

  async function restartMcpServer(
    serverId: string,
    runtimeWorkspaceId: string | null = null
  ): Promise<McpProbeOut | null> {
    const probe = await runWrite<McpProbeOut>(
      `mcp:restart:${serverId}`,
      (signal) =>
        requestJson(`/api/v1/mcp-servers/${encodeURIComponent(serverId)}/restart`, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ workspaceId: runtimeWorkspaceId } satisfies McpRuntimeContextIn),
          signal
        }),
      'mcp'
    )
    return applyMcpProbe(serverId, probe)
  }

  async function deleteMcpServer(serverId: string): Promise<boolean> {
    const result = await runWrite<boolean>(
      `mcp:delete:${serverId}`,
      async (signal) => {
        await requestJson(`/api/v1/mcp-servers/${encodeURIComponent(serverId)}`, {
          method: 'DELETE',
          signal
        })
        return true
      },
      'mcp'
    )
    if (!result) return false
    mcpServers.value = mcpServers.value.filter((server) => server.id !== serverId)
    clearMcpCapabilities(serverId)
    if (selectedMcpServerId.value === serverId) await selectMcpServer('')
    return true
  }

  function capabilityKey(
    serverId: string,
    type: McpCapabilityType,
    workspaceId: string | null
  ): string {
    return JSON.stringify([workspaceId, serverId, type])
  }

  function capabilityPage(
    serverId: string,
    type: McpCapabilityType,
    workspaceId: string | null
  ): CapabilityPage | undefined {
    return capabilityPages.get(capabilityKey(serverId, type, workspaceId))
  }

  function loadMcpCapabilities(
    serverId: string,
    type: McpCapabilityType,
    workspaceId: string | null = null,
    mode: 'initial' | 'more' | 'retry' | 'refresh' = 'initial'
  ): Promise<void> {
    const token = currentToken()
    if (!token) return Promise.resolve()
    const key = capabilityKey(serverId, type, workspaceId)
    if (lastCapabilityWorkspace.value !== workspaceId) {
      for (const [otherKey, page] of capabilityPages) {
        if (
          page.workspaceId !== workspaceId &&
          !page.loading &&
          page.readAt &&
          Date.now() - page.readAt >= capabilityTtlMs
        )
          capabilityPages.delete(otherKey)
      }
      lastCapabilityWorkspace.value = workspaceId
    }
    const active = capabilityRequests.get(key)
    if (active) return active.task
    const previous = capabilityPages.get(key)
    if (
      mode === 'initial' &&
      previous &&
      (previous.error || Date.now() - previous.readAt < capabilityTtlMs)
    )
      return Promise.resolve()
    const cursor =
      mode === 'more' ? previous?.nextCursor : mode === 'retry' ? previous?.failedCursor : null
    if (mode === 'more' && (!cursor || previous?.error)) return Promise.resolve()
    const page =
      previous ??
      reactive<CapabilityPage>({
        serverId,
        type,
        workspaceId,
        items: [],
        nextCursor: null,
        readAt: 0,
        error: '',
        loading: false,
        failedCursor: null
      })
    page.loading = true
    page.error = ''
    capabilityPages.set(key, page)
    const controller = new AbortController()
    const current = (): boolean =>
      ownsToken(token) && !controller.signal.aborted && capabilityPages.get(key) === page
    const query = new URLSearchParams({ limit: '100', type })
    if (workspaceId) query.set('workspaceId', workspaceId)
    if (cursor) query.set('cursor', cursor)
    const task = readJson<PageOut<unknown>>(
      `/api/v1/mcp-servers/${encodeURIComponent(serverId)}/capabilities?${query}`,
      token,
      controller.signal,
      serverId
    )
      .then((data) => {
        if (!data || !current()) return
        if (data.items.some((item) => isRecord(item) && item.type && item.type !== type))
          throw new Error('服务返回的能力类别不符，请重试。')
        const incoming = data.items.map((entry, i) =>
          normalizeCapability(entry, type, i + (cursor ? page.items.length : 0))
        )
        page.items = cursor ? mergeById(page.items, incoming) : incoming
        page.nextCursor = nullableString(data.nextCursor)
        page.failedCursor = null
        page.readAt = Date.now()
      })
      .catch((error) => {
        if (!current()) return
        page.failedCursor = cursor ?? null
        page.error = getExtensionErrorMessage(error, '读取 MCP 能力失败。')
      })
      .finally(() => {
        if (capabilityRequests.get(key)?.controller !== controller) return
        capabilityRequests.delete(key)
        if (current()) page.loading = false
      })
    capabilityRequests.set(key, { controller, task })
    return task
  }

  function loadMoreMcpCapabilities(
    serverId: string,
    type: McpCapabilityType,
    workspaceId: string | null = null
  ): Promise<void> {
    return loadMcpCapabilities(serverId, type, workspaceId, 'more')
  }

  function canUseOverrides(conversationId: string): boolean {
    return Boolean(
      conversationId &&
      conversationId === activeConversationId.value &&
      overridesKnown.value &&
      !isLoadingOverrides.value &&
      !isSavingOverrides.value
    )
  }

  function toggleConversationSkill(conversationId: string, skillId: string): void {
    const draft = drafts.get(conversationId)
    if (draft.skillIds.includes(skillId)) {
      draft.skillIds = draft.skillIds.filter((id) => id !== skillId)
      return
    }
    if (
      !canUseOverrides(conversationId) ||
      isSkillDisabled(skillId) ||
      !enabledSkills.value.some((skill) => skill.id === skillId)
    )
      return
    draft.skillIds.push(skillId)
  }

  function isSkillDisabled(skillId: string): boolean {
    return disabledSkillIds.value.includes(skillId)
  }

  function isMcpServerDisabled(serverId: string): boolean {
    return disabledMcpServerIds.value.includes(serverId)
  }

  async function toggleSkillDisabled(skillId: string): Promise<boolean> {
    if (isLoadingOverrides.value || isSavingOverrides.value || !overridesKnown.value) return false
    const next = disabledSkillIds.value.includes(skillId)
      ? disabledSkillIds.value.filter((id) => id !== skillId)
      : [...disabledSkillIds.value, skillId]
    return saveConversationOverrides(next, disabledMcpServerIds.value)
  }

  async function toggleMcpServerDisabled(serverId: string): Promise<boolean> {
    if (isLoadingOverrides.value || isSavingOverrides.value || !overridesKnown.value) return false
    const next = disabledMcpServerIds.value.includes(serverId)
      ? disabledMcpServerIds.value.filter((id) => id !== serverId)
      : [...disabledMcpServerIds.value, serverId]
    return saveConversationOverrides(disabledSkillIds.value, next)
  }

  async function saveConversationOverrides(
    nextSkillIds: string[],
    nextMcpIds: string[]
  ): Promise<boolean> {
    const conversationId = activeConversationId.value
    const token = currentOverrideToken()
    if (!conversationId || !token || !overridesKnown.value) return false
    if (!servicesStore.canLoadBusinessData) {
      overridesError.value = servicesStore.businessUnavailableMessage
      return false
    }
    if (overrideWriteOwner) return false
    const owner: OperationOwner = {
      generation: token.generation,
      readyCycle: token.readyCycle,
      serviceGeneration: token.serviceGeneration,
      id: ++operationId,
      key: `conversation:extension-overrides:${conversationId}`,
      controller: new AbortController()
    }
    overrideWriteOwner = owner
    isSavingOverrides.value = true
    overridesError.value = ''
    try {
      const result = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/extension-overrides`,
        {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({
            disabledSkillIds: nextSkillIds,
            disabledMcpServerIds: nextMcpIds,
            expectedRevision: overridesRevision.value
          } satisfies ConversationExtensionOverridesIn),
          signal: owner.controller.signal
        }
      )
      if (!ownsOverrideOperation(owner, token)) return false
      const normalized = normalizeOverrides(result, conversationId)
      if (normalized.conversationId !== conversationId)
        throw new Error('会话扩展设置归属不符，请重新读取。')
      disabledSkillIds.value = normalized.disabledSkillIds
      disabledMcpServerIds.value = normalized.disabledMcpServerIds
      overridesRevision.value = normalized.revision
      overridesKnown.value = true
      return true
    } catch (error) {
      if (ownsOverrideOperation(owner, token) && !isAbortError(error)) {
        overridesError.value = getExtensionErrorMessage(error, '保存会话扩展设置失败。')
        if (
          error instanceof ExtensionApiError &&
          error.code === 'extension_overrides_revision_conflict'
        ) {
          const nextGeneration = overrideGeneration + 1
          await activateConversationOverrides(conversationId, true, true)
          if (
            overrideGeneration === nextGeneration &&
            activeConversationId.value === conversationId &&
            overridesKnown.value
          ) {
            overridesError.value = '会话扩展设置已更新，请确认最新状态后重试。'
          }
        }
      }
      return false
    } finally {
      if (overrideWriteOwner?.id === owner.id) {
        overrideWriteOwner = null
        isSavingOverrides.value = false
      }
    }
  }

  function selectedSkillIds(conversationId: string): string[] {
    if (!canUseOverrides(conversationId)) return []
    const availableIds = new Set(enabledSkills.value.map((skill) => skill.id))
    return (drafts.drafts[conversationId]?.skillIds ?? []).filter(
      (id) => availableIds.has(id) && !disabledSkillIds.value.includes(id)
    )
  }

  // 切换会话后当前面板的禁用集合属于另一个会话，按发起者重读，不切换面板。
  async function readDisabledSkills(
    conversationId: string,
    signal: AbortSignal
  ): Promise<string[]> {
    const data = await requestJson<unknown>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/extension-overrides`,
      { signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]) }
    )
    if (
      !isRecord(data) ||
      data.conversationId !== conversationId ||
      !Array.isArray(data.disabledSkillIds) ||
      !data.disabledSkillIds.every((id) => typeof id === 'string')
    )
      throw new Error('无法确认原会话的 Skill 权限，请核对后重试。')
    return data.disabledSkillIds
  }

  function consumeSseEvent(data: unknown, conversationId: string): boolean {
    if (!isRecord(data)) return false
    const kind = stringValue(data.kind)
    const runId = stringValue(data.runId)
    if (
      kind === 'extension_install_started' ||
      kind === 'extension_install_succeeded' ||
      kind === 'extension_install_failed'
    ) {
      const extensionType = stringValue(data.extensionType)
      const toolCallId = stringValue(data.toolCallId) || extensionType || 'unknown'
      if (!runId || !toolCallId) return true
      const eventKey = `${runId}:${toolCallId}:${kind}`
      if (eventKeys.has(eventKey)) return true
      eventKeys.add(eventKey)
      const normalizedSkill = isRecord(data.skill) ? normalizeSkill(data.skill) : null
      const normalizedServer = isRecord(data.mcpServer) ? normalizeMcpServer(data.mcpServer) : null
      if (normalizedSkill?.id) upsertSkill(normalizedSkill)
      if (normalizedServer?.id) upsertMcpServer(normalizedServer)
      const isMcp = extensionType === 'mcp' || Boolean(normalizedServer)
      const name = normalizedSkill?.name || normalizedServer?.name || (isMcp ? 'MCP 服务' : 'Skill')
      const failed = kind === 'extension_install_failed'
      const completed = kind === 'extension_install_succeeded'
      upsertActivity(conversationId, {
        id: `${runId}:extension-install:${toolCallId}`,
        conversationId,
        runId,
        kind: 'extension_install',
        name: sanitizeExtensionText(name, isMcp ? 'MCP 服务' : 'Skill'),
        status: failed ? 'failed' : completed ? 'completed' : 'running',
        detail:
          stringValue(data.message) ||
          (failed
            ? '扩展注册失败，请检查配置后重试。'
            : completed
              ? isMcp
                ? 'MCP 服务已注册为停用状态，请确认配置后手动启用。'
                : 'Skill 已安装到全局扩展库。'
              : isMcp
                ? '正在校验并注册 MCP 服务。'
                : '正在校验并导入 Skill。'),
        retryable: data.retryable === true,
        updatedAt: Date.now()
      })
      return true
    }
    if (kind === 'skill_activated' || kind === 'skill_failed') {
      const skillId = stringValue(data.skillId)
      if (!runId || !skillId) return true
      const eventKey = `${runId}:${skillId}:${kind}`
      if (eventKeys.has(eventKey)) return true
      eventKeys.add(eventKey)
      upsertActivity(conversationId, {
        id: `${runId}:skill:${skillId}`,
        conversationId,
        runId,
        kind: 'skill',
        name: sanitizeExtensionText(data.name, 'Skill'),
        status: kind === 'skill_activated' ? 'completed' : 'failed',
        detail:
          kind === 'skill_activated' ? 'Skill 已为本轮启用。' : 'Skill 加载失败，本轮已继续执行。',
        retryable: false,
        updatedAt: Date.now()
      })
      return true
    }
    if (kind === 'mcp_server_degraded') {
      const serverId = stringValue(data.serverId)
      if (!runId || !serverId) return true
      const eventKey = `${runId}:${serverId}:${kind}`
      if (eventKeys.has(eventKey)) return true
      eventKeys.add(eventKey)
      const errorCode = nullableString(data.code)
      const currentServer = mcpServers.value.find((server) => server.id === serverId)
      if (currentServer) {
        upsertMcpServer({
          ...currentServer,
          runtimeStatus: 'degraded',
          lastErrorCode: errorCode,
          lastCheckedAt: Date.now()
        })
      }
      upsertActivity(conversationId, {
        id: `${runId}:mcp:${serverId}:degraded`,
        conversationId,
        runId,
        kind: 'mcp_degraded',
        name: sanitizeExtensionText(data.serverName, 'MCP 服务'),
        status: 'degraded',
        detail: 'MCP 服务暂不可用，其他工具仍可继续。',
        retryable: data.retryable === true,
        updatedAt: Date.now()
      })
      return true
    }
    if ((kind === 'tool_call_started' || kind === 'tool_call_done') && data.provider === 'mcp') {
      const toolCallId = stringValue(data.toolCallId)
      if (!runId || !toolCallId) return true
      const eventKey = `${runId}:${toolCallId}:${kind}`
      if (eventKeys.has(eventKey)) return true
      eventKeys.add(eventKey)
      const failed = kind === 'tool_call_done' && Boolean(data.errorCode)
      upsertActivity(conversationId, {
        id: `${runId}:mcp-tool:${toolCallId}`,
        conversationId,
        runId,
        kind: 'mcp_tool',
        name: sanitizeExtensionText(data.mcpOriginalToolName ?? data.toolName, 'MCP 工具'),
        status: kind === 'tool_call_started' ? 'running' : failed ? 'failed' : 'completed',
        detail: `${sanitizeExtensionText(data.mcpServerName, 'MCP 服务')} · ${kind === 'tool_call_started' ? '执行中' : failed ? '执行失败' : '已完成'}`,
        retryable: false,
        updatedAt: Date.now()
      })
      return true
    }
    if (
      (kind === 'approval_requested' || kind === 'approval_resolved') &&
      data.provider === 'mcp'
    ) {
      const approvalId = stringValue(data.approvalId ?? data.id)
      if (!runId || !approvalId) return false
      const eventKey = `${runId}:${approvalId}:${kind}`
      if (eventKeys.has(eventKey)) return false
      eventKeys.add(eventKey)
      const denied =
        kind === 'approval_resolved' && String(data.status ?? data.decision) === 'denied'
      upsertActivity(conversationId, {
        id: `${runId}:mcp-approval:${approvalId}`,
        conversationId,
        runId,
        kind: 'mcp_approval',
        name: sanitizeExtensionText(data.mcpOriginalToolName ?? data.toolName, 'MCP 工具'),
        status: kind === 'approval_requested' ? 'running' : denied ? 'failed' : 'completed',
        detail:
          kind === 'approval_requested'
            ? `${sanitizeExtensionText(data.mcpServerName, 'MCP 服务')} · 等待审批`
            : denied
              ? '审批已拒绝'
              : '审批已通过',
        retryable: false,
        updatedAt: Date.now()
      })
      return false
    }
    return false
  }

  function resolveMcpApprovalActivity(
    conversationId: string,
    runId: string,
    approvalId: string,
    approved: boolean
  ): void {
    const current = activitiesByConversation.value[conversationId]?.find(
      (item) => item.id === `${runId}:mcp-approval:${approvalId}`
    )
    if (!current) return
    upsertActivity(conversationId, {
      ...current,
      status: approved ? 'completed' : 'failed',
      detail: approved ? '审批已通过' : '审批已拒绝',
      updatedAt: Date.now()
    })
  }

  function clearConversationActivities(conversationId: string): void {
    const next = { ...activitiesByConversation.value }
    delete next[conversationId]
    activitiesByConversation.value = next
  }

  function invalidateContext(): void {
    generation += 1
    registryRead.cancel()
    skillRead.cancel()
    serverRead.cancel()
    resourcesRead.cancel()
    previewRead.cancel()
    reads.forEach((_, controller) => controller.abort())
    reads.clear()
    clearMcpCapabilities()
    refreshQueued = false
    operationOwners.forEach((owner) => owner.controller.abort())
    operationOwners.clear()
    pendingActionKeys.value = []
    isLoading.value = false
    isLoadingSkillDetail.value = false
    isLoadingMcpDetail.value = false
    isLoadingMoreSkills.value = false
    isLoadingMoreMcp.value = false
    isLoadingSkillResources.value = false
    isLoadingSkillResource.value = false
  }

  async function runWrite<T>(
    key: string,
    request: (signal: AbortSignal, token: ExtensionContextToken) => Promise<T>,
    target: 'skill' | 'mcp'
  ): Promise<T | null> {
    const token = currentToken()
    if (!token) {
      setTargetError(target, '当前扩展上下文不可用，请稍后重试。')
      return null
    }
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      setTargetError(target, servicesStore.businessUnavailableMessage)
      return null
    }
    const id = key.split(':').slice(2).join(':')
    if (operationOwners.has(key) || (id && isMutating(target, id))) return null
    invalidateReads(target, id)
    const owner = beginOperation(key, token)
    const selection = target === 'skill' ? selectedSkillId : selectedMcpServerId
    const selectedAtStart = selection.value
    setTargetError(target, '')
    try {
      const result = await request(owner.controller.signal, token)
      if (!ownsOperation(owner) || !ownsToken(token)) return null
      integrationUnavailable.value = false
      return result
    } catch (error) {
      if (ownsOperation(owner) && ownsToken(token) && !isAbortError(error)) {
        if (
          error instanceof ExtensionApiError &&
          [
            'skill_revision_conflict',
            'skill_not_found',
            'mcp_revision_conflict',
            'mcp_server_not_found'
          ].includes(error.code)
        ) {
          if (target === 'skill') skillConflictId.value = id
          else mcpConflictId.value = id
        }
        if (selection.value === selectedAtStart) {
          setTargetError(
            target,
            getExtensionErrorMessage(error, '扩展操作失败，未完成的写入不会自动重试。')
          )
        }
        integrationUnavailable.value = isIntegrationUnavailable(error)
        if (target === 'mcp' && integrationUnavailable.value && id) {
          const server = mcpServers.value.find((item) => item.id === id)
          if (server)
            upsertMcpServer({
              ...server,
              runtimeStatus: 'unknown',
              lastErrorCode: null,
              lastCheckedAt: Date.now()
            })
          clearMcpCapabilities(id)
        }
      }
      return null
    } finally {
      if (ownsOperation(owner) && ownsToken(token)) invalidateReads(target, id)
      finishOperation(owner)
    }
  }

  function beginOperation(key: string, token: ExtensionContextToken): OperationOwner {
    const owner = { ...token, id: ++operationId, key, controller: new AbortController() }
    operationOwners.set(key, owner)
    pendingActionKeys.value = [...pendingActionKeys.value, key]
    return owner
  }

  function ownsOperation(owner: OperationOwner): boolean {
    return operationOwners.get(owner.key)?.id === owner.id
  }

  function finishOperation(owner: OperationOwner): void {
    if (!ownsOperation(owner)) return
    operationOwners.delete(owner.key)
    pendingActionKeys.value = pendingActionKeys.value.filter((key) => key !== owner.key)
  }

  function currentToken(): ExtensionContextToken | null {
    if (!servicesStore.canLoadBusinessData || !serviceOwnerReady) return null
    return {
      generation,
      readyCycle: servicesStore.readyCycle,
      serviceGeneration: servicesStore.snapshot?.generation ?? 0
    }
  }

  function ownsToken(token: ExtensionContextToken): boolean {
    return (
      serviceOwnerReady &&
      servicesStore.canLoadBusinessData &&
      token.generation === generation &&
      token.readyCycle === servicesStore.readyCycle &&
      token.serviceGeneration === (servicesStore.snapshot?.generation ?? 0)
    )
  }

  function beginOverrideContext(conversationId: string): OverrideContextToken {
    overrideGeneration += 1
    overrideReadController?.abort()
    overrideReadController = null
    overrideWriteOwner?.controller.abort()
    overrideWriteOwner = null
    isLoadingOverrides.value = false
    isSavingOverrides.value = false
    return {
      generation: overrideGeneration,
      readyCycle: servicesStore.readyCycle,
      serviceGeneration: servicesStore.snapshot?.generation ?? 0,
      conversationId
    }
  }

  function currentOverrideToken(): OverrideContextToken | null {
    const conversationId = activeConversationId.value
    return conversationId && servicesStore.canLoadBusinessData && serviceOwnerReady
      ? {
          generation: overrideGeneration,
          readyCycle: servicesStore.readyCycle,
          serviceGeneration: servicesStore.snapshot?.generation ?? 0,
          conversationId
        }
      : null
  }

  function ownsOverrideToken(token: OverrideContextToken): boolean {
    return (
      serviceOwnerReady &&
      servicesStore.canLoadBusinessData &&
      token.generation === overrideGeneration &&
      token.readyCycle === servicesStore.readyCycle &&
      token.serviceGeneration === (servicesStore.snapshot?.generation ?? 0) &&
      token.conversationId === activeConversationId.value
    )
  }

  function ownsOverrideOperation(owner: OperationOwner, token: OverrideContextToken): boolean {
    return overrideWriteOwner?.id === owner.id && ownsOverrideToken(token)
  }

  function isMutating(target: Registry, id: string): boolean {
    return pendingActionKeys.value.some(
      (key) => key.startsWith(target + ':') && key.split(':').slice(2).join(':') === id
    )
  }

  async function readJson<T>(
    path: string,
    token: ExtensionContextToken,
    owner?: AbortSignal,
    id?: string
  ): Promise<T | null> {
    if (!ownsToken(token) || owner?.aborted) return null
    const target = path.startsWith('/api/v1/skills') ? 'skill' : 'mcp'
    const controller = new AbortController()
    reads.set(controller, { target, id })
    const signal = owner ? AbortSignal.any([owner, controller.signal]) : controller.signal
    try {
      const data = await requestJson<T>(path, { signal })
      return ownsToken(token) && !signal.aborted ? data : null
    } catch (error) {
      if (isAbortError(error) || !ownsToken(token) || signal.aborted) return null
      throw error
    } finally {
      reads.delete(controller)
    }
  }

  function invalidateReads(target: Registry, id: string): void {
    registryRevision[target]++
    reads.forEach((read, controller) => {
      if (read.target === target && (!read.id || read.id === id)) controller.abort()
    })
  }

  function clearErrors(): void {
    loadError.value = ''
    skillError.value = ''
    mcpError.value = ''
    skillRegistryError.value = ''
    mcpRegistryError.value = ''
    skillPageError.value = ''
    mcpPageError.value = ''
    skillConflictId.value = ''
    mcpConflictId.value = ''
    integrationUnavailable.value = false
  }

  function setTargetError(target: 'skill' | 'mcp', message: string): void {
    if (target === 'skill') skillError.value = message
    else mcpError.value = message
  }

  function upsertSkill(skill: SkillOut): void {
    skills.value = mergeById(skills.value, [skill])
  }

  function upsertMcpServer(server: McpServerOut): void {
    mcpServers.value = mergeById(mcpServers.value, [server])
    if (selectedMcpServerId.value === server.id) selectedMcpServerDetail.value = server
  }

  function clearMcpCapabilities(serverId?: string): void {
    for (const [key, page] of capabilityPages) {
      if (serverId && page.serverId !== serverId) continue
      capabilityRequests.get(key)?.controller.abort()
      capabilityRequests.delete(key)
      capabilityPages.delete(key)
    }
  }

  function applyMcpProbe(serverId: string, probe: McpProbeOut | null): McpProbeOut | null {
    if (!probe) return null
    const current = mcpServers.value.find((server) => server.id === serverId)
    if (!current || probe.serverId !== serverId) {
      mcpError.value = '服务运行回执与目标不符，请重新读取。'
      return null
    }
    clearMcpCapabilities(serverId)
    const updated: McpServerOut = {
      ...current,
      runtimeStatus: normalizeRuntimeStatus(probe.runtimeStatus ?? current.runtimeStatus),
      negotiatedProtocolVersion:
        probe.negotiatedProtocolVersion === undefined
          ? current.negotiatedProtocolVersion
          : probe.negotiatedProtocolVersion,
      toolCount: probe.toolCount ?? current.toolCount,
      resourceCount: probe.resourceCount ?? current.resourceCount,
      promptCount: probe.promptCount ?? current.promptCount,
      lastErrorCode:
        probe.errorCode === undefined ? current.lastErrorCode : nullableString(probe.errorCode),
      lastCheckedAt: Date.now()
    }
    upsertMcpServer(updated)
    return probe
  }

  function upsertActivity(conversationId: string, activity: ExtensionActivity): void {
    const current = activitiesByConversation.value[conversationId] ?? []
    activitiesByConversation.value = {
      ...activitiesByConversation.value,
      [conversationId]: [activity, ...current.filter((item) => item.id !== activity.id)].slice(
        0,
        40
      )
    }
  }

  return {
    skills,
    skillNextCursor,
    selectedSkillId,
    selectedSkillDetail,
    selectedSkillResources,
    skillResourceNextCursor,
    selectedSkillResource,
    mcpServers,
    mcpNextCursor,
    selectedMcpServerId,
    selectedMcpServerDetail,
    mcpCapabilities,
    capabilityPage,
    panelTab,
    visibleSkills,
    visibleMcpServers,
    skillRegistryError,
    mcpRegistryError,
    skillPageError,
    mcpPageError,
    skillResourceError,
    previewError,
    previewPath,
    skillConflictId,
    mcpConflictId,
    canUseOverrides,
    isMutating,
    retrySkillResources,
    activeConversationId,
    disabledSkillIds,
    disabledMcpServerIds,
    overridesRevision,
    overridesKnown,
    isLoadingOverrides,
    isSavingOverrides,
    overridesError,
    activitiesByConversation,
    enabledSkills,
    enabledSkillCount,
    enabledMcpCount,
    isLoading,
    isLoadingSkillDetail,
    isLoadingMcpDetail,
    isLoadingMoreSkills,
    isLoadingMoreMcp,
    isLoadingSkillResources,
    isLoadingSkillResource,
    pendingActionKeys,
    loadError,
    skillError,
    mcpError,
    integrationUnavailable,
    globalRegistryLoaded,
    syncServiceState,
    activateGlobalRegistry,
    refreshGlobalRegistry,
    activateConversationOverrides,
    loadMoreSkills,
    loadMoreMcpServers,
    selectSkill,
    selectMcpServer,
    createSkill,
    importLocalSkill,
    updateSkill,
    setSkillEnabled,
    validateSkill,
    loadMoreSkillResources,
    readSkillResource,
    deleteSkill,
    createMcpServer,
    updateMcpServer,
    setMcpServerEnabled,
    testMcpServer,
    restartMcpServer,
    deleteMcpServer,
    loadMcpCapabilities,
    loadMoreMcpCapabilities,
    isSkillDisabled,
    isMcpServerDisabled,
    toggleSkillDisabled,
    toggleMcpServerDisabled,
    saveConversationOverrides,
    toggleConversationSkill,
    selectedSkillIds,
    readDisabledSkills,
    consumeSseEvent,
    resolveMcpApprovalActivity,
    clearConversationActivities,
    invalidateContext
  }
})

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  useServicesStore().assertBusinessReady()
  let response: Response
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, init)
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new ExtensionApiError('本地服务连接失败。', 0, 'network_error')
  }
  if (!response.ok) {
    const body = await readErrorBody(response)
    const detail = isRecord(body.detail) ? body.detail : {}
    throw new ExtensionApiError(
      stringValue(body.message ?? detail.message),
      response.status,
      stringValue(body.code ?? detail.code)
    )
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

async function readErrorBody(response: Response): Promise<ApiErrorBody> {
  try {
    return (await response.json()) as ApiErrorBody
  } catch {
    return {}
  }
}

function getExtensionErrorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ExtensionApiError))
    return error instanceof Error ? error.message || fallback : fallback
  if (error.status === 0 || error.status === 502 || error.status === 503)
    return '集成未就绪，请等待服务恢复后手动重试。'
  const messages: Record<string, string> = {
    skill_invalid: 'Skill 校验失败，请修复说明或资源后重试。',
    skill_name_conflict: '全局注册表已有同名 Skill，请修改名称。',
    skill_revision_conflict: 'Skill 已被其他操作更新，请重新加载或另存为新 Skill。',
    skill_package_too_large: 'Skill 包超过大小限制，请减少资源后重试。',
    skill_not_found: 'Skill 不存在或已删除，请刷新列表。',
    skill_resource_not_found: 'Skill 资源不存在或已删除，请重新加载详情。',
    invalid_skill_limit: 'Skill 分页参数无效，请刷新列表。',
    invalid_skill_cursor: 'Skill 分页状态已失效，请重新加载列表。',
    workspace_not_found: '当前工作区不存在，请重新选择工作区。',
    mcp_config_invalid: 'MCP 配置无效，请检查 transport 与必填字段。',
    mcp_transport_unsupported: '当前仅支持 stdio 与 Streamable HTTP。',
    mcp_target_forbidden: 'MCP 目标被安全策略拒绝，请检查工作区与网络边界。',
    mcp_server_not_found: 'MCP 服务不存在或已删除，请刷新列表。',
    mcp_server_disabled: 'MCP 服务尚未启用，无法执行此操作。',
    mcp_revision_conflict: 'MCP 配置已更新，请重新加载后再编辑。',
    mcp_schema_changed: 'MCP 工具结构已变化，需要重新审批。',
    mcp_secret_missing: 'MCP 缺少必需密钥，请重新填写后保存。',
    mcp_protocol_error: 'MCP 协议交互失败，请检查服务配置后重试。',
    mcp_runtime_starting: 'MCP Runtime 正在启动，请稍后手动重试。',
    mcp_runtime_unavailable: 'MCP Runtime 暂不可用，其他工具仍可继续。',
    mcp_timeout: 'MCP 服务响应超时，请检查服务状态后重试。',
    mcp_result_too_large: 'MCP 返回内容超过安全限制，已停止本次操作。'
  }
  if (messages[error.code]) return messages[error.code]
  if (error.status === 404 && !error.code) return '集成未就绪，请等待服务接通后手动重试。'
  return fallback
}

function isIntegrationUnavailable(error: unknown): boolean {
  return (
    error instanceof ExtensionApiError &&
    (error.status === 0 ||
      error.status === 502 ||
      error.status === 503 ||
      (error.status === 404 && !error.code))
  )
}

function normalizeOverrides(
  value: unknown,
  conversationId: string
): ConversationExtensionOverridesOut {
  const source = isRecord(value) ? value : {}
  return {
    conversationId: stringValue(source.conversationId) || conversationId,
    disabledSkillIds: stringArray(source.disabledSkillIds),
    disabledMcpServerIds: stringArray(source.disabledMcpServerIds),
    revision: Math.max(1, numberValue(source.revision)),
    updatedAt: numberValue(source.updatedAt)
  }
}

function normalizeSkill(value: unknown): SkillOut {
  const source = isRecord(value) ? value : {}
  return {
    id: stringValue(source.id),
    revision: numberValue(source.revision),
    name: stringValue(source.name) || '未命名 Skill',
    description: stringValue(source.description),
    license: nullableString(source.license),
    compatibility: nullableString(source.compatibility),
    metadata: stringRecord(source.metadata),
    allowedTools: stringArray(source.allowedTools),
    enabled: source.enabled === true,
    version: nullableString(source.version),
    contentSha256: stringValue(source.contentSha256),
    validationStatus: source.validationStatus === 'invalid' ? 'invalid' : 'valid',
    validationErrors: Array.isArray(source.validationErrors)
      ? source.validationErrors.filter(isRecord).map((item) => ({
          code: nullableString(item.code) ?? undefined,
          message: nullableString(item.message) ?? undefined,
          field: nullableString(item.field)
        }))
      : [],
    resourceCount: numberValue(source.resourceCount),
    totalBytes: numberValue(source.totalBytes),
    createdAt: numberValue(source.createdAt),
    updatedAt: numberValue(source.updatedAt)
  }
}

function normalizeSkillDetail(value: unknown): SkillDetailOut {
  const source = isRecord(value) ? value : {}
  return {
    ...normalizeSkill(source),
    instructions: stringValue(source.instructions),
    resources: Array.isArray(source.resources) ? source.resources.map(normalizeSkillResource) : []
  }
}

function normalizeSkillResource(value: unknown): SkillResourceMetadata {
  const source = isRecord(value) ? value : {}
  return {
    relativePath: safeRelativePath(source.relativePath),
    mediaType: nullableString(source.mediaType),
    size: numberValue(source.size),
    binary: source.binary === true
  }
}

function normalizeSkillResourceContent(value: unknown): SkillResourceContentOut {
  const source = isRecord(value) ? value : {}
  return {
    ...normalizeSkillResource(source),
    content: source.binary === true ? null : nullableContent(source.content)
  }
}

function normalizeMcpServer(value: unknown): McpServerOut {
  const source = isRecord(value) ? value : {}
  return {
    id: stringValue(source.id),
    name: stringValue(source.name) || '未命名 MCP',
    slug: stringValue(source.slug),
    transport: source.transport === 'streamable_http' ? 'streamable_http' : 'stdio',
    enabled: source.enabled === true,
    stdio: isRecord(source.stdio)
      ? {
          command: stringValue(source.stdio.command),
          args: stringArray(source.stdio.args),
          env: stringRecord(source.stdio.env),
          secretEnvNames: stringArray(source.stdio.secretEnvNames),
          networkAccess: source.stdio.networkAccess === true
        }
      : null,
    http: isRecord(source.http)
      ? {
          url: stringValue(source.http.url),
          headers: stringRecord(source.http.headers),
          secretHeaderNames: stringArray(source.http.secretHeaderNames)
        }
      : null,
    secretStates: Array.isArray(source.secretStates)
      ? source.secretStates
          .filter(isRecord)
          .map((item) => ({ name: stringValue(item.name), configured: item.configured === true }))
      : [],
    configRevision: numberValue(source.configRevision),
    configSha256: stringValue(source.configSha256),
    runtimeStatus: normalizeRuntimeStatus(source.runtimeStatus),
    negotiatedProtocolVersion: nullableString(source.negotiatedProtocolVersion),
    toolCount: numberValue(source.toolCount),
    resourceCount: numberValue(source.resourceCount),
    promptCount: numberValue(source.promptCount),
    lastErrorCode: nullableString(source.lastErrorCode),
    lastCheckedAt: nullableNumber(source.lastCheckedAt),
    createdAt: numberValue(source.createdAt),
    updatedAt: numberValue(source.updatedAt)
  }
}

function normalizeCapability(
  value: unknown,
  type: McpCapabilityType,
  index: number
): McpCapabilityItem {
  const source = isRecord(value) ? value : {}
  const schema = isRecord(source.inputSchema)
    ? source.inputSchema
    : isRecord(source.schema)
      ? source.schema
      : null
  return {
    id: stringValue(source.id) || `${type}-${index}`,
    name: sanitizeExtensionText(source.name ?? source.title, `${type} ${index + 1}`),
    description: stringValue(source.description),
    type,
    inputSchema: schema
  }
}

function normalizeRuntimeStatus(value: unknown): McpRuntimeStatus {
  return ['unknown', 'starting', 'connected', 'degraded', 'stopped'].includes(String(value))
    ? (value as McpRuntimeStatus)
    : 'unknown'
}

function mergeById<T extends { id: string }>(current: T[], incoming: T[]): T[] {
  const map = new Map(current.map((item) => [item.id, item]))
  incoming.forEach((item) => map.set(item.id, item))
  return [...map.values()]
}

function mergeByRelativePath(
  current: SkillResourceMetadata[],
  incoming: SkillResourceMetadata[]
): SkillResourceMetadata[] {
  const map = new Map(current.map((item) => [item.relativePath, item]))
  incoming.forEach((item) => map.set(item.relativePath, item))
  return [...map.values()]
}

function safeRelativePath(value: unknown): string {
  const path = stringValue(value).replace(/\\/g, '/')
  if (!path || path.startsWith('/') || /^[a-zA-Z]:\//.test(path) || path.split('/').includes('..'))
    return '受保护资源'
  return path
}

export function sanitizeExtensionText(value: unknown, fallback: string): string {
  const label = stringValue(value)
    .replace(/[\r\n\t]/g, ' ')
    .replace(/https?:\/\/[^\s]+/gi, '[受保护地址]')
    .replace(/(?:[a-zA-Z]:\\|\\\\)[^\s]+/g, '[受保护路径]')
    .replace(/\/(?:Users|Volumes|home|private|etc|var|tmp|opt)(?:\/[^\s]*)?/g, '[受保护路径]')
    .replace(/(?:api[_-]?key|authorization|secret|token)\s*[:=]\s*[^\s]+/gi, '[敏感信息]')
    .trim()
  return label.slice(0, 120) || fallback
}

function stringRecord(value: unknown): Record<string, string> {
  if (!isRecord(value)) return {}
  return Object.fromEntries(
    Object.entries(value).filter((entry): entry is [string, string] => typeof entry[1] === 'string')
  )
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function stringValue(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function nullableString(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

function nullableContent(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function nullableNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function numberValue(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function jsonHeaders(): HeadersInit {
  return { 'Content-Type': 'application/json' }
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
