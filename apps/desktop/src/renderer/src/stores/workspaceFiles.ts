import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { useServicesStore } from './services'
import { useChatStore } from './chat'

export type WorkspaceEntryKind = 'file' | 'directory'
export type WorkspaceSearchKind = WorkspaceEntryKind | 'all'

export interface WorkspaceEntry {
  path: string
  name: string
  kind: WorkspaceEntryKind
  size: number
  updatedAt?: number
  hidden?: boolean
  hasChildren?: boolean
}

export interface WorkspaceTreeRow extends WorkspaceEntry {
  depth: number
  expanded: boolean
  loading: boolean
}

export interface WorkspaceFilePreview {
  path: string
  name: string
  kind: WorkspaceEntryKind
  size: number
  encoding?: string | null
  content?: string | null
  binary: boolean
  truncated: boolean
  updatedAt: number
  sha256?: string | null
}

interface WorkspaceTreeOut {
  root?: unknown
  entries?: unknown[]
  truncated?: boolean
}

interface WorkspaceSearchOut {
  items?: unknown[]
  truncated?: boolean
}

interface ApiErrorPayload {
  code?: string
  message?: string
  detail?: unknown
}

interface RequestContext {
  generation: number
  conversationId: string
  workspaceId: string | null
  requestId: number
  scope: string
  controller: AbortController
}

interface WorkspaceContextToken {
  generation: number
  conversationId: string
  workspaceId: string | null
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'

export const useWorkspaceFilesStore = defineStore('workspace-files', () => {
  const chatStore = useChatStore()
  const loadedConversationId = ref('')
  const entriesByDirectory = ref<Record<string, WorkspaceEntry[]>>({})
  const expandedPaths = ref<string[]>([])
  const loadingPaths = ref<string[]>([])
  const truncatedPaths = ref<string[]>([])
  const includeHidden = ref(false)
  const selectedEntry = ref<WorkspaceEntry | null>(null)
  const preview = ref<WorkspaceFilePreview | null>(null)
  const previewDraft = ref('')
  const isPreviewLoading = ref(false)
  const treeError = ref('')
  const previewError = ref('')
  const mutationError = ref('')
  const searchQuery = ref('')
  const searchKind = ref<WorkspaceSearchKind>('all')
  const searchResults = ref<WorkspaceEntry[]>([])
  const isSearching = ref(false)
  const searchError = ref('')
  const searchTruncated = ref(false)
  const pendingOperation = ref('')
  let contextGeneration = 0
  let requestSequence = 0
  const latestRequestIds = new Map<string, number>()
  const activeControllers = new Set<AbortController>()
  const controllersByScope = new Map<string, AbortController>()

  const activeConversationId = computed(() => chatStore.activeConversationId)
  const isTreeLoading = computed(() => loadingPaths.value.includes(''))
  const isPreviewEditable = computed(() => isEditableTextPreview(preview.value))
  const isPreviewDirty = computed(
    () => isPreviewEditable.value && previewDraft.value !== (preview.value?.content ?? '')
  )
  const treeRows = computed<WorkspaceTreeRow[]>(() => {
    const rows: WorkspaceTreeRow[] = []

    const appendDirectory = (directoryPath: string, depth: number): void => {
      for (const entry of entriesByDirectory.value[directoryPath] ?? []) {
        const expanded = expandedPaths.value.includes(entry.path)
        rows.push({
          ...entry,
          depth,
          expanded,
          loading: loadingPaths.value.includes(entry.path)
        })

        if (entry.kind === 'directory' && expanded) {
          appendDirectory(entry.path, depth + 1)
        }
      }
    }

    appendDirectory('', 0)
    return rows
  })

  function activateConversation(conversationId: string, force = false): void {
    if (!force && loadedConversationId.value === conversationId) {
      return
    }

    contextGeneration += 1
    for (const controller of activeControllers) {
      controller.abort()
    }
    activeControllers.clear()
    controllersByScope.clear()
    latestRequestIds.clear()
    loadedConversationId.value = conversationId
    entriesByDirectory.value = {}
    expandedPaths.value = []
    loadingPaths.value = []
    truncatedPaths.value = []
    selectedEntry.value = null
    preview.value = null
    previewDraft.value = ''
    treeError.value = ''
    previewError.value = ''
    mutationError.value = ''
    searchQuery.value = ''
    searchResults.value = []
    searchError.value = ''
    searchTruncated.value = false
    isPreviewLoading.value = false
    isSearching.value = false
    pendingOperation.value = ''
  }

  async function loadTree(
    path = '',
    force = false,
    contextToken?: WorkspaceContextToken
  ): Promise<void> {
    if (contextToken && !isContextTokenActive(contextToken)) return
    const conversationId = contextToken?.conversationId ?? requireConversationId()
    const normalizedPath = normalizeRelativePath(path)

    if (path && !normalizedPath) {
      treeError.value = '无法读取无效的工作区路径。'
      return
    }

    if (!force && entriesByDirectory.value[normalizedPath]) {
      return
    }

    const request = createRequestContext(conversationId, `tree:${normalizedPath}`)
    setPathLoading(normalizedPath, true)
    treeError.value = ''

    try {
      const query = new URLSearchParams({
        path: normalizedPath,
        depth: '1',
        includeHidden: String(includeHidden.value)
      })
      const data = await requestJson<WorkspaceTreeOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/tree?${query.toString()}`,
        { signal: request.controller.signal },
        '读取工作区文件失败'
      )
      if (!isRequestCurrent(request)) return
      entriesByDirectory.value[normalizedPath] = normalizeEntries(data.entries)
      setTruncated(normalizedPath, data.truncated === true)
    } catch (error) {
      if (!isRequestCurrent(request) || isAbortError(error)) return
      treeError.value = getReadableError(error, '读取工作区文件失败')
    } finally {
      releaseRequest(request)
      if (isRequestCurrent(request)) setPathLoading(normalizedPath, false)
    }
  }

  async function toggleDirectory(entry: WorkspaceEntry): Promise<void> {
    if (entry.kind !== 'directory') {
      return
    }

    if (expandedPaths.value.includes(entry.path)) {
      expandedPaths.value = expandedPaths.value.filter((path) => path !== entry.path)
      return
    }

    expandedPaths.value = [...expandedPaths.value, entry.path]
    await loadTree(entry.path)
  }

  async function refreshTree(): Promise<void> {
    const paths = ['', ...expandedPaths.value]
    entriesByDirectory.value = {}
    truncatedPaths.value = []
    await Promise.all(paths.map((path) => loadTree(path, true)))
  }

  async function setIncludeHidden(value: boolean): Promise<void> {
    if (includeHidden.value === value) {
      return
    }

    const generation = contextGeneration
    includeHidden.value = value
    await refreshTree()
    if (generation === contextGeneration && searchQuery.value.trim()) {
      await searchWorkspace()
    }
  }

  async function searchWorkspace(): Promise<void> {
    const conversationId = requireConversationId()
    const queryText = searchQuery.value.trim()

    if (!queryText) {
      invalidateScope('search')
      isSearching.value = false
      searchResults.value = []
      searchError.value = ''
      searchTruncated.value = false
      return
    }

    const request = createRequestContext(conversationId, 'search')
    isSearching.value = true
    searchError.value = ''

    try {
      const query = new URLSearchParams({
        q: queryText,
        kind: searchKind.value,
        limit: '100'
      })
      const data = await requestJson<WorkspaceSearchOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/search?${query.toString()}`,
        { signal: request.controller.signal },
        '搜索工作区失败'
      )
      if (!isRequestCurrent(request)) return
      searchResults.value = normalizeEntries(data.items)
      searchTruncated.value = data.truncated === true
    } catch (error) {
      if (!isRequestCurrent(request) || isAbortError(error)) return
      searchResults.value = []
      searchError.value = getReadableError(error, '搜索工作区失败')
    } finally {
      releaseRequest(request)
      if (isRequestCurrent(request)) isSearching.value = false
    }
  }

  async function selectWorkspaceEntry(entry: WorkspaceEntry): Promise<void> {
    selectedEntry.value = entry
    mutationError.value = ''

    if (entry.kind === 'directory') {
      invalidateScope('preview')
      isPreviewLoading.value = false
      preview.value = null
      previewDraft.value = ''
      previewError.value = ''
      await toggleDirectory(entry)
      return
    }

    await loadPreview(entry.path)
  }

  async function loadPreview(path: string, contextToken?: WorkspaceContextToken): Promise<void> {
    if (contextToken && !isContextTokenActive(contextToken)) return
    const conversationId = contextToken?.conversationId ?? requireConversationId()
    const normalizedPath = requireRelativePath(path)
    const request = createRequestContext(conversationId, 'preview')
    isPreviewLoading.value = true
    previewError.value = ''

    try {
      const query = new URLSearchParams({ path: normalizedPath })
      const data = await requestJson<WorkspaceFilePreview>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/files/preview?${query.toString()}`,
        { signal: request.controller.signal },
        '预览文件失败'
      )
      if (!isRequestCurrent(request)) return
      const normalizedPreview = normalizePreview(data)
      normalizedPreview.sha256 = await computePreviewSha256(normalizedPreview)
      if (!isRequestCurrent(request)) return
      preview.value = normalizedPreview
      previewDraft.value = preview.value.content ?? ''
    } catch (error) {
      if (!isRequestCurrent(request) || isAbortError(error)) return
      preview.value = null
      previewDraft.value = ''
      previewError.value = getReadableError(error, '预览文件失败')
    } finally {
      releaseRequest(request)
      if (isRequestCurrent(request)) isPreviewLoading.value = false
    }
  }

  async function createEntry(
    parentPath: string,
    name: string,
    kind: WorkspaceEntryKind
  ): Promise<boolean> {
    const contextToken = captureContextToken()
    const conversationId = contextToken.conversationId
    const path = joinRelativePath(parentPath, name)

    if (!path || pendingOperation.value) {
      mutationError.value = path ? '' : '名称不能为空，且不能包含路径分隔符。'
      return false
    }

    const request = createRequestContext(conversationId, 'mutation')
    pendingOperation.value = `create:${path}`
    mutationError.value = ''

    try {
      const data = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/files`,
        {
          method: 'POST',
          headers: jsonHeaders(),
          signal: request.controller.signal,
          body: JSON.stringify({ path, kind, ...(kind === 'file' ? { content: '' } : {}) })
        },
        '新建工作区项目失败'
      )
      if (!isRequestCurrent(request)) return false
      if (!(await refreshDirectories([normalizeParentPath(path)], contextToken))) return false
      if (!isRequestCurrent(request) || !isContextTokenActive(contextToken)) return false
      const entry = normalizeMutationEntry(data)
      if (entry) {
        if (!isContextTokenActive(contextToken)) return false
        selectedEntry.value = entry
        if (entry.kind === 'file') {
          if (!isContextTokenActive(contextToken)) return false
          await loadPreview(entry.path, contextToken)
          if (!isContextTokenActive(contextToken)) return false
        }
      }
      return true
    } catch (error) {
      if (!isRequestCurrent(request) || isAbortError(error)) return false
      mutationError.value = getReadableError(error, '新建工作区项目失败')
      return false
    } finally {
      releaseRequest(request)
      if (isRequestCurrent(request)) pendingOperation.value = ''
    }
  }

  async function renameEntry(entry: WorkspaceEntry, name: string): Promise<boolean> {
    const contextToken = captureContextToken()
    const newPath = joinRelativePath(normalizeParentPath(entry.path), name)

    if (!newPath || newPath === entry.path || pendingOperation.value) {
      mutationError.value = newPath ? '' : '名称不能为空，且不能包含路径分隔符。'
      return false
    }

    const updated = await updateEntry(entry.path, { newPath }, '重命名失败', contextToken)
    if (!updated || !isContextTokenActive(contextToken)) {
      return false
    }

    if (
      !(await refreshDirectories(
        [normalizeParentPath(entry.path), normalizeParentPath(updated.path)],
        contextToken
      )) ||
      !isContextTokenActive(contextToken)
    ) {
      return false
    }
    if (!isContextTokenActive(contextToken)) return false
    selectedEntry.value = updated
    if (updated.kind === 'file') {
      if (!isContextTokenActive(contextToken)) return false
      await loadPreview(updated.path, contextToken)
      if (!isContextTokenActive(contextToken)) return false
    }
    return true
  }

  async function savePreview(): Promise<boolean> {
    const contextToken = captureContextToken()
    if (!preview.value || !isPreviewEditable.value || !isPreviewDirty.value) {
      return false
    }

    if (!preview.value.sha256) {
      mutationError.value = '无法确认文件当前版本，已阻止保存。请刷新预览后重试。'
      return false
    }

    const updated = await updateEntry(
      preview.value.path,
      {
        content: previewDraft.value,
        expectedSha256: preview.value.sha256
      },
      '保存文件失败',
      contextToken
    )

    if (!updated || !isContextTokenActive(contextToken)) {
      return false
    }

    if (!(await refreshDirectories([normalizeParentPath(updated.path)], contextToken))) return false
    if (!isContextTokenActive(contextToken)) return false
    await loadPreview(updated.path, contextToken)
    if (!isContextTokenActive(contextToken)) return false
    return true
  }

  async function deleteEntry(entry: WorkspaceEntry): Promise<boolean> {
    const contextToken = captureContextToken()
    const conversationId = contextToken.conversationId

    if (pendingOperation.value) {
      return false
    }

    const request = createRequestContext(conversationId, 'mutation')
    pendingOperation.value = `delete:${entry.path}`
    mutationError.value = ''

    try {
      const query = new URLSearchParams({ path: requireRelativePath(entry.path), confirm: 'true' })
      await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/files?${query.toString()}`,
        { method: 'DELETE', signal: request.controller.signal },
        '删除工作区项目失败'
      )
      if (!isRequestCurrent(request)) return false
      selectedEntry.value = null
      preview.value = null
      previewDraft.value = ''
      expandedPaths.value = expandedPaths.value.filter(
        (path) => path !== entry.path && !path.startsWith(`${entry.path}/`)
      )
      if (!(await refreshDirectories([normalizeParentPath(entry.path)], contextToken))) return false
      if (!isRequestCurrent(request) || !isContextTokenActive(contextToken)) return false
      return true
    } catch (error) {
      if (!isRequestCurrent(request) || isAbortError(error)) return false
      mutationError.value = getReadableError(error, '删除工作区项目失败')
      return false
    } finally {
      releaseRequest(request)
      if (isRequestCurrent(request)) pendingOperation.value = ''
    }
  }

  function clearSelection(): void {
    invalidateScope('preview')
    isPreviewLoading.value = false
    selectedEntry.value = null
    preview.value = null
    previewDraft.value = ''
    previewError.value = ''
    mutationError.value = ''
  }

  async function updateEntry(
    path: string,
    payload: { newPath?: string; content?: string; expectedSha256?: string },
    fallback: string,
    contextToken = captureContextToken()
  ): Promise<WorkspaceEntry | null> {
    if (!isContextTokenActive(contextToken)) return null
    const conversationId = contextToken.conversationId

    if (pendingOperation.value) {
      return null
    }

    const request = createRequestContext(conversationId, 'mutation')
    pendingOperation.value = `update:${path}`
    mutationError.value = ''

    try {
      const data = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/files`,
        {
          method: 'PATCH',
          headers: jsonHeaders(),
          signal: request.controller.signal,
          body: JSON.stringify({ path: requireRelativePath(path), ...payload })
        },
        fallback
      )
      if (!isRequestCurrent(request) || !isContextTokenActive(contextToken)) return null
      return (
        normalizeMutationEntry(data) ?? {
          ...(selectedEntry.value ?? {
            path,
            name: path.split('/').at(-1) || path,
            kind: 'file' as const,
            size: 0
          }),
          path: payload.newPath ?? path,
          name: (payload.newPath ?? path).split('/').at(-1) || path
        }
      )
    } catch (error) {
      if (!isRequestCurrent(request) || isAbortError(error)) return null
      mutationError.value = getReadableError(error, fallback)
      return null
    } finally {
      releaseRequest(request)
      if (isRequestCurrent(request)) pendingOperation.value = ''
    }
  }

  async function refreshDirectories(
    paths: string[],
    contextToken?: WorkspaceContextToken
  ): Promise<boolean> {
    if (contextToken && !isContextTokenActive(contextToken)) return false
    await Promise.all([...new Set(paths)].map((path) => loadTree(path, true, contextToken)))
    return contextToken ? isContextTokenActive(contextToken) : true
  }

  function captureContextToken(): WorkspaceContextToken {
    const conversationId = requireConversationId()
    return {
      generation: contextGeneration,
      conversationId,
      workspaceId: chatStore.activeWorkspace.workspaceId ?? null
    }
  }

  function isContextTokenActive(token: WorkspaceContextToken): boolean {
    return (
      token.generation === contextGeneration &&
      token.conversationId === loadedConversationId.value &&
      token.conversationId === activeConversationId.value &&
      token.workspaceId === (chatStore.activeWorkspace.workspaceId ?? null)
    )
  }

  function createRequestContext(conversationId: string, scope: string): RequestContext {
    invalidateScope(scope)
    const controller = new AbortController()
    const requestId = ++requestSequence
    const context: RequestContext = {
      generation: contextGeneration,
      conversationId,
      workspaceId: chatStore.activeWorkspace.workspaceId ?? null,
      requestId,
      scope,
      controller
    }
    latestRequestIds.set(scope, requestId)
    activeControllers.add(controller)
    controllersByScope.set(scope, controller)
    return context
  }

  function isRequestCurrent(request: RequestContext): boolean {
    return (
      request.generation === contextGeneration &&
      request.conversationId === loadedConversationId.value &&
      request.conversationId === activeConversationId.value &&
      request.workspaceId === (chatStore.activeWorkspace.workspaceId ?? null) &&
      latestRequestIds.get(request.scope) === request.requestId
    )
  }

  function releaseRequest(request: RequestContext): void {
    activeControllers.delete(request.controller)
    if (controllersByScope.get(request.scope) === request.controller) {
      controllersByScope.delete(request.scope)
    }
  }

  function invalidateScope(scope: string): void {
    const controller = controllersByScope.get(scope)
    if (controller) {
      controller.abort()
      activeControllers.delete(controller)
      controllersByScope.delete(scope)
    }
    latestRequestIds.set(scope, ++requestSequence)
  }

  function requireConversationId(): string {
    const conversationId = activeConversationId.value
    if (!conversationId) {
      throw new Error('当前没有可用会话。')
    }
    if (loadedConversationId.value !== conversationId) {
      activateConversation(conversationId)
    }
    return conversationId
  }

  function setPathLoading(path: string, loading: boolean): void {
    loadingPaths.value = loading
      ? [...new Set([...loadingPaths.value, path])]
      : loadingPaths.value.filter((item) => item !== path)
  }

  function setTruncated(path: string, truncated: boolean): void {
    truncatedPaths.value = truncated
      ? [...new Set([...truncatedPaths.value, path])]
      : truncatedPaths.value.filter((item) => item !== path)
  }

  return {
    loadedConversationId,
    entriesByDirectory,
    expandedPaths,
    truncatedPaths,
    includeHidden,
    selectedEntry,
    preview,
    previewDraft,
    isPreviewLoading,
    isPreviewEditable,
    isPreviewDirty,
    isTreeLoading,
    treeRows,
    treeError,
    previewError,
    mutationError,
    searchQuery,
    searchKind,
    searchResults,
    isSearching,
    searchError,
    searchTruncated,
    pendingOperation,
    activateConversation,
    loadTree,
    toggleDirectory,
    refreshTree,
    setIncludeHidden,
    searchWorkspace,
    selectWorkspaceEntry,
    loadPreview,
    createEntry,
    renameEntry,
    savePreview,
    deleteEntry,
    clearSelection
  }
})

function normalizeEntries(value: unknown): WorkspaceEntry[] {
  if (!Array.isArray(value)) {
    return []
  }

  return value
    .map(normalizeEntry)
    .filter((entry): entry is WorkspaceEntry => Boolean(entry))
    .sort((left, right) => {
      if (left.kind !== right.kind) {
        return left.kind === 'directory' ? -1 : 1
      }
      return left.name.localeCompare(right.name, 'zh-CN') || left.path.localeCompare(right.path)
    })
}

function normalizeEntry(value: unknown): WorkspaceEntry | null {
  if (!isRecord(value)) {
    return null
  }

  const path = normalizeRelativePath(String(value.path ?? ''))
  const kind = value.kind === 'directory' ? 'directory' : value.kind === 'file' ? 'file' : null

  if (!path || !kind) {
    return null
  }

  return {
    path,
    name: String(value.name ?? path.split('/').at(-1) ?? path),
    kind,
    size: Number(value.size ?? 0) || 0,
    updatedAt: numberOrUndefined(value.updatedAt),
    hidden: value.hidden === true,
    hasChildren: typeof value.hasChildren === 'boolean' ? value.hasChildren : undefined
  }
}

function normalizePreview(value: WorkspaceFilePreview): WorkspaceFilePreview {
  const path = requireRelativePath(value.path)
  return {
    path,
    name: value.name || path.split('/').at(-1) || path,
    kind: value.kind === 'directory' ? 'directory' : 'file',
    size: Number(value.size ?? 0) || 0,
    encoding: typeof value.encoding === 'string' ? value.encoding : null,
    content: typeof value.content === 'string' ? value.content : null,
    binary: value.binary === true,
    truncated: value.truncated === true,
    updatedAt: Number(value.updatedAt ?? 0) || 0,
    sha256: null
  }
}

function isEditableTextPreview(value: WorkspaceFilePreview | null): boolean {
  return Boolean(
    value &&
    !value.binary &&
    !value.truncated &&
    value.content !== null &&
    isUtf8Encoding(value.encoding)
  )
}

function isUtf8Encoding(encoding: string | null | undefined): boolean {
  const normalized = encoding?.trim().toLowerCase().replace(/_/g, '-')
  return normalized === 'utf-8' || normalized === 'utf8'
}

async function computePreviewSha256(value: WorkspaceFilePreview): Promise<string | null> {
  if (!isEditableTextPreview(value) || value.content === null) {
    return null
  }

  try {
    const bytes = new TextEncoder().encode(value.content)
    const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes)
    return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
  } catch {
    return null
  }
}

function normalizeMutationEntry(value: unknown): WorkspaceEntry | null {
  if (isRecord(value) && 'entry' in value) {
    return normalizeEntry(value.entry)
  }
  return normalizeEntry(value)
}

function normalizeRelativePath(path: string): string {
  const normalized = path.trim().replace(/\\/g, '/').replace(/^\.\//, '').replace(/\/$/, '')

  if (!normalized) {
    return ''
  }

  if (normalized.startsWith('/') || /^[a-zA-Z]:\//.test(normalized)) {
    return ''
  }

  const segments = normalized.split('/').filter((segment) => segment && segment !== '.')
  return segments.length && !segments.some((segment) => segment === '..') ? segments.join('/') : ''
}

function requireRelativePath(path: string): string {
  const normalized = normalizeRelativePath(path)
  if (!normalized) {
    throw new Error('只能操作当前工作区内的相对路径。')
  }
  return normalized
}

function normalizeParentPath(path: string): string {
  const normalized = requireRelativePath(path)
  const index = normalized.lastIndexOf('/')
  return index < 0 ? '' : normalized.slice(0, index)
}

function joinRelativePath(parentPath: string, name: string): string {
  const normalizedName = name.trim()
  if (
    !normalizedName ||
    normalizedName === '.' ||
    normalizedName === '..' ||
    /[/\\]/.test(normalizedName)
  ) {
    return ''
  }
  const parent = normalizeRelativePath(parentPath)
  return normalizeRelativePath(parent ? `${parent}/${normalizedName}` : normalizedName)
}

function numberOrUndefined(value: unknown): number | undefined {
  const number = Number(value)
  return Number.isFinite(number) ? number : undefined
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function jsonHeaders(): HeadersInit {
  return { 'Content-Type': 'application/json' }
}

async function requestJson<T>(
  path: string,
  init: RequestInit | undefined,
  fallback: string
): Promise<T> {
  useServicesStore().assertBusinessReady()
  let response: Response
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, init)
  } catch (error) {
    if (isAbortError(error)) {
      throw error
    }
    throw new Error(`${fallback}：本地服务暂不可用，请稍后重试。`)
  }

  if (!response.ok) {
    throw new Error(await readApiError(response, fallback))
  }

  if (response.status === 204) {
    return {} as T
  }
  return (await response.json()) as T
}

async function readApiError(response: Response, fallback: string): Promise<string> {
  try {
    const data = (await response.json()) as ApiErrorPayload
    const detail = isRecord(data.detail) ? data.detail : {}
    const code = data.code || String(detail.code ?? '')
    const translatedMessage = translateErrorCode(code)
    return (
      translatedMessage ||
      (response.status === 502
        ? '服务请求失败，请稍后重试。'
        : data.message ||
          String(detail.message ?? '') ||
          `${fallback}：请求失败（${response.status}）。`)
    )
  } catch {
    return response.status === 502
      ? '服务请求失败，请稍后重试。'
      : `${fallback}：请求失败（${response.status}）。`
  }
}

function translateErrorCode(code: string): string {
  const messages: Record<string, string> = {
    workspace_required: '请先为当前会话选择工作区。',
    workspace_missing: '工作区目录不存在或已移动，请重新选择工作区。',
    workspace_tcc_permission_denied:
      'macOS 拒绝访问此工作区。请在系统隐私设置中为实际运行主体授权后重试。',
    workspace_subprocess_permission_mismatch:
      '文件访问与命令子进程权限不一致，请完成系统授权后重试。',
    path_escape_denied: '已阻止访问工作区之外的路径。',
    workspace_path_invalid: '工作区路径无效。',
    file_too_large: '文件过大，无法在应用内完整预览。',
    binary_file_unsupported: '该文件是二进制文件，无法作为文本预览或编辑。',
    file_conflict: '文件已在外部发生变化，请刷新后重试。'
  }
  return messages[code] ?? ''
}

function getReadableError(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}
