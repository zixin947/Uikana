<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { useDelayedIndicator, useLatestRequest } from '../../lib/usePending'
import { useSettingsStore } from '../../stores/settings'
import {
  AtSign,
  FileText,
  Folder,
  Hash,
  ListTodo,
  LoaderCircle,
  MessagesSquare,
  Quote,
  Sparkles,
  X
} from '@lucide/vue'
import { quoteExcerpt, quoteSourceLabel } from '../../lib/quotedSelection'
import { useChatStore } from '../../stores/chat'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import type { ImageDraft } from '../../stores/composerDrafts'
import { useExtensionsStore } from '../../stores/extensions'
import {
  composerTrigger,
  removeComposerTrigger,
  isTextContextFile,
  maxComposerFileBytes,
  maxComposerFiles,
  maxComposerTotalBytes
} from '../../lib/composerContext'
import {
  conversationReferenceType,
  parseWorkspaceReference,
  workspaceReferenceType
} from '../../lib/workspaceDrag'
import FloatingPanel from '../layout/FloatingPanel.vue'
import ChatAttachmentImage from './ChatAttachmentImage.vue'
import { quoteTodo, todoApi, type Todo } from '../../lib/todos'

const props = defineProps<{ disabled: boolean; placeholder: string; plain?: boolean }>()
const emit = defineEmits<{ send: []; busy: [value: boolean]; restricted: [value: boolean] }>()
const chat = useChatStore()
const drafts = useComposerDraftsStore()
const extensions = useExtensionsStore()
const current = computed(() => drafts.get(chat.activeConversationId))
const input = ref<HTMLTextAreaElement | null>(null)
const imagePicker = ref<HTMLInputElement | null>(null)
const caret = ref(0)
const composing = ref(false)
let compositionEndedAt = -Infinity
const dismissed = ref(false)
const index = ref(0)
const dragOver = ref(false)
const errors = ref<Record<string, string>>({})
const importing = drafts.importing
const ownerId = computed(() => chat.activePersistedConversationId)
const workspaceId = computed(() => chat.activeWorkspace.workspaceId || null)
const restrictionsReady = computed(() =>
  Boolean(ownerId.value && extensions.canUseOverrides(ownerId.value))
)
const unavailableSelection = computed<string>(() => {
  if (props.plain || (!current.value.skillIds.length && !current.value.tools.length)) return ''
  if (!restrictionsReady.value)
    return extensions.overridesError || '会话扩展设置尚未就绪，可继续编辑或移除引用。'
  const unavailableSkill = current.value.skillIds.find(
    (id) =>
      extensions.isSkillDisabled(id) || !extensions.enabledSkills.some((skill) => skill.id === id)
  )
  if (unavailableSkill) {
    const skill = extensions.visibleSkills.find((skill) => skill.id === unavailableSkill)
    return `${skill?.name ?? '所选 Skill'} 当前不可用，请检查扩展设置或移除该项。`
  }
  const missingTool = current.value.tools.find(
    (tool) =>
      extensions.isMcpServerDisabled(tool.serverId) ||
      !extensions.mcpServers.some(
        (server) =>
          server.id === tool.serverId &&
          server.enabled &&
          (server.transport !== 'stdio' || workspaceId.value)
      )
  )
  return missingTool
    ? `无法使用 ${missingTool.serverName} 的 ${missingTool.name}，请检查工作区和扩展设置或移除引用。`
    : ''
})
const readingFiles = computed(() => importing.has(chat.activeConversationId))
const busy = computed(() => readingFiles.value || Boolean(unavailableSelection.value))
watch(readingFiles, (value) => emit('busy', value), { immediate: true })
watch(unavailableSelection, (issue) => emit('restricted', Boolean(issue)), {
  immediate: true,
  flush: 'sync'
})
const tools = computed(() => (props.plain ? [] : current.value.tools))
const trigger = computed(() => {
  if (props.disabled || composing.value || dismissed.value) return null
  const token = composerTrigger(current.value.text, caret.value)
  return props.plain && token?.kind !== '&' ? null : token
})
type Candidate = {
  id: string
  name: string
  detail: string
  kind: 'file' | 'directory' | 'skill' | 'tool' | 'todo' | 'conversation'
  path?: string
  serverId?: string
  serverName?: string
  todo?: Todo
}
const files = ref<Candidate[]>([])
const todos = ref<Candidate[]>([])
const loading = ref(false)
const searchError = ref('')
const search = useLatestRequest()
const searchRetry = ref(0)
const suggestionId = useId()
const suggestions = ref<HTMLElement | null>(null)
const kind = computed(() => trigger.value?.kind)
const isExtension = computed(() => kind.value === '/' || kind.value === '#')
const registryError = computed(() =>
  kind.value === '/' ? extensions.skillRegistryError : extensions.mcpRegistryError
)
const moreRegistry = computed(() =>
  kind.value === '/' ? extensions.skillNextCursor : extensions.mcpNextCursor
)
const pageError = computed(() =>
  kind.value === '/' ? extensions.skillPageError : extensions.mcpPageError
)
const loadingPage = computed(() =>
  kind.value === '/' ? extensions.isLoadingMoreSkills : extensions.isLoadingMoreMcp
)
const servers = computed(() => {
  if (kind.value !== '#' || !restrictionsReady.value) return []
  return extensions.mcpServers.filter(
    (server) =>
      server.enabled &&
      !extensions.isMcpServerDisabled(server.id) &&
      (server.transport !== 'stdio' || workspaceId.value) &&
      !extensions.isMutating('mcp', server.id)
  )
})
const toolPages = computed(() =>
  servers.value.map((server) => ({
    server,
    page: extensions.capabilityPage(server.id, 'tool', workspaceId.value)
  }))
)
const failedTools = computed(() => toolPages.value.filter((item) => item.page?.error))
const moreTools = computed(() =>
  toolPages.value.filter((item) => item.page?.nextCursor && !item.page.error)
)
const isSearching = computed(
  () =>
    loading.value ||
    (isExtension.value &&
      (extensions.isLoading ||
        extensions.isLoadingOverrides ||
        extensions.isSavingOverrides ||
        loadingPage.value ||
        toolPages.value.some((item) => !item.page || item.page.loading)))
)
const showSearching = useDelayedIndicator(isSearching)
const limit = ref(30)
const queryKey = computed(() => {
  const token = trigger.value
  return (
    token &&
    JSON.stringify([
      chat.activeConversationId,
      workspaceId.value,
      chat.activeWorkspace.workspacePath,
      token.kind,
      token.start,
      token.query,
      searchRetry.value
    ])
  )
})

watch([servers, workspaceId], ([available, workspace]) => {
  for (const server of available) void extensions.loadMcpCapabilities(server.id, 'tool', workspace)
})

let searchTimer: ReturnType<typeof setTimeout> | undefined
const matches = computed<Candidate[]>(() => {
  const query = trigger.value?.query.toLowerCase() || ''
  if (trigger.value?.kind === '@') return [...todos.value, ...files.value]
  if (trigger.value?.kind === '&')
    return [...chat.conversations]
      .filter(
        (item) =>
          item.id !== chat.activeConversationId &&
          !current.value.conversations.some((entry) => entry.id === item.id) &&
          item.title.toLowerCase().includes(query)
      )
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .slice(0, limit.value + 1)
      .map((item) => ({
        id: item.id,
        name: item.title || '新对话',
        detail: `${item.mode === 'chat' ? '对话' : 'Agent'} · ${new Date(item.updatedAt).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}`,
        kind: 'conversation' as const
      }))
  if (!isExtension.value || !restrictionsReady.value) return []
  const options: Candidate[] = []
  if (kind.value === '/') {
    for (const item of extensions.enabledSkills) {
      if (
        extensions.isSkillDisabled(item.id) ||
        !`${item.name} ${item.description}`.toLowerCase().includes(query)
      )
        continue
      options.push({ id: item.id, name: item.name, detail: item.description, kind: 'skill' })
      if (options.length > limit.value) break
    }
  } else {
    for (const { server, page } of toolPages.value) {
      for (const tool of page?.items ?? []) {
        if (!`${tool.name} ${server.name} ${tool.description}`.toLowerCase().includes(query))
          continue
        options.push({
          id: `${server.id}:${tool.name}`,
          name: tool.name,
          detail: `${server.name} · ${tool.description}`,
          kind: 'tool',
          serverId: server.id,
          serverName: server.name
        })
        if (options.length > limit.value) return options
      }
    }
  }
  return options
})
const candidates = computed(() => matches.value.slice(0, limit.value))
const emptyReason = computed(() => {
  if (isExtension.value) {
    if (!ownerId.value) return '会话保存后可以选择扩展。'
    if (!restrictionsReady.value) return extensions.overridesError || '会话扩展设置尚未就绪。'
    if (registryError.value) return registryError.value
    if (kind.value === '/') {
      if (!extensions.skills.length) return '还没有安装 Skill。'
      if (!extensions.enabledSkills.length) return '已加载的 Skill 均已停用或校验失败。'
      if (!extensions.enabledSkills.some((item) => !extensions.isSkillDisabled(item.id)))
        return '当前会话已停用这些 Skill。'
    } else {
      if (!extensions.mcpServers.length) return '还没有配置 MCP 服务。'
      const enabled = extensions.mcpServers.filter((server) => server.enabled)
      if (!enabled.length) return '已加载的 MCP 服务均已停用。'
      if (enabled.every((server) => extensions.isMcpServerDisabled(server.id)))
        return '当前会话已停用这些 MCP 服务。'
      if (!servers.value.length)
        return !workspaceId.value ? '使用本地服务前请先绑定工作区。' : '正在更新 MCP 服务。'
      if (failedTools.value.length) return ''
      if (!toolPages.value.some((item) => item.page?.items.length))
        return '当前可用的服务没有工具。'
    }
  }
  if (kind.value === '@' && !chat.activeWorkspace.workspacePath)
    return '没有匹配的待办。绑定工作区后还可以引用文件。'
  return '已加载的内容中没有匹配项。可继续输入，或按 Esc 关闭。'
})

let direction: { key: string; step: number; expires: number } | null = null
let pressed: { pointerId: number; item: Candidate } | null = null
watch(
  queryKey,
  () => {
    clearTimeout(searchTimer)
    search.cancel()
    files.value = []
    todos.value = []
    direction = null
    pressed = null
    index.value = 0
    limit.value = kind.value === '#' ? 40 : 30
    loading.value = false
    searchError.value = ''
    if (trigger.value?.kind !== '@') return
    const owner = chat.activeConversationId
    const workspace = chat.activeWorkspace.workspacePath
    const query = trigger.value.query
    const signal = search.begin()
    loading.value = true
    searchTimer = setTimeout(
      async () => {
        const onlyTodos = /^(?:todo|待办)[:：]/i.test(query)
        const todoQuery = query.replace(/^(?:todo|待办)[:：]?/i, '').toLowerCase()
        const readTodos = todoApi
          .list(signal)
          .then((items) => {
            if (signal.aborted || owner !== chat.activeConversationId) return
            todos.value = items
              .filter((item) => item.title.toLowerCase().includes(todoQuery))
              .slice(0, 8)
              .map((item) => ({
                id: 'todo:' + item.id,
                name: item.title,
                kind: 'todo',
                todo: item,
                detail: item.completed ? '待办 · 已完成' : '待办 · 待完成'
              }))
          })
          .catch(() => {
            if (!signal.aborted) searchError.value = '读取待办失败。'
          })
        try {
          if (!workspace || onlyTodos) return
          const params = new URLSearchParams(
            query
              ? { q: query, kind: 'all', limit: '30' }
              : { path: '', depth: '1', includeHidden: 'false' }
          )
          const response = await fetch(
            `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(owner)}/workspace/${query ? 'search' : 'tree'}?${params}`,
            { signal }
          )
          if (!response.ok) throw new Error('读取工作区候选失败，请稍后重试。')
          const data = await response.json()
          if (
            signal.aborted ||
            owner !== chat.activeConversationId ||
            workspace !== chat.activeWorkspace.workspacePath
          )
            return
          files.value = (
            Array.isArray(data.items ?? data.entries) ? (data.items ?? data.entries) : []
          )
            .filter(
              (item: Record<string, unknown>) =>
                ['file', 'directory'].includes(String(item.kind)) &&
                typeof item.path === 'string' &&
                typeof item.name === 'string'
            )
            .slice(0, 30)
            .map((item: { kind: 'file' | 'directory'; path: string; name: string }) => ({
              ...item,
              id: item.path,
              detail: item.path
            }))
        } catch {
          if (!signal.aborted) searchError.value = '读取工作区候选失败，请稍后重试。'
        } finally {
          await readTodos
          if (!signal.aborted) loading.value = false
        }
      },
      query ? 140 : 0
    )
  },
  { flush: 'pre' }
)

function dismiss(): void {
  direction = null
  pressed = null
  dismissed.value = true
  search.cancel()
  clearTimeout(searchTimer)
}

watch(
  () => chat.activeConversationId,
  () => {
    dismiss()
    composing.value = false
    caret.value = current.value.text.length
  },
  { flush: 'sync' }
)
function compositionStart(): void {
  dismiss()
  composing.value = true
}
function closeActions(): void {
  dismiss()
  returnToInput()
}
function compositionEnd(): void {
  compositionEndedAt = performance.now()
  composing.value = false
  updateCaret()
}
function updateCaret(): void {
  if (!input.value || document.activeElement !== input.value || composing.value) return
  caret.value = input.value.selectionStart
  dismissed.value = false
}
function blur(event: FocusEvent): void {
  direction = null
  pressed = null
  const next = event.relatedTarget as Node | null
  if (next !== input.value && !suggestions.value?.contains(next)) dismiss()
}
function returnToInput(): void {
  input.value?.focus({ preventScroll: true })
}
function clearQuery(): void {
  const token = trigger.value
  if (!token) return
  current.value.text =
    current.value.text.slice(0, token.start + 1) + current.value.text.slice(token.end)
  caret.value = token.start + 1
  returnToInput()
  void nextTick(() => input.value?.setSelectionRange(caret.value, caret.value))
}
function openExtensions(): void {
  extensions.panelTab = kind.value === '#' ? 'mcp' : 'skills'
  dismiss()
  useSettingsStore().openSettings('extensions')
}
function press(event: PointerEvent, item: Candidate): void {
  pressed = event.isPrimary && event.button === 0 ? { pointerId: event.pointerId, item } : null
}
function commitClick(event: MouseEvent, item: Candidate): void {
  const origin = pressed
  pressed = null
  if (event.button !== 0 || event.ctrlKey) return
  if (
    event.detail &&
    (origin?.item !== item ||
      (event instanceof PointerEvent && origin.pointerId !== event.pointerId) ||
      !(event.currentTarget as HTMLElement).contains(
        document.elementFromPoint(event.clientX, event.clientY)
      ))
  )
    return
  select(item)
}
function select(item: Candidate): void {
  const token = trigger.value
  if (!token || props.disabled || composing.value || !candidates.value.includes(item)) return
  if ((item.kind === 'skill' || item.kind === 'tool') && !restrictionsReady.value) return
  if (item.kind === 'file' || item.kind === 'directory')
    chat.addWorkspaceReference({ kind: item.kind, path: item.path || '', name: item.name })
  else if (item.kind === 'conversation') {
    const problem = drafts.referenceConversation(chat.activeConversationId, {
      id: item.id,
      title: item.name
    })
    if (problem) {
      searchError.value = problem
      return
    }
  } else if (item.kind === 'todo' && item.todo) {
    if (!quoteTodo(current.value, item.todo)) {
      searchError.value = '引用已达上限，请先移除一个引用。'
      return
    }
  } else if (item.kind === 'skill') {
    if (!current.value.skillIds.includes(item.id))
      extensions.toggleConversationSkill(chat.activeConversationId, item.id)
    if (!current.value.skillIds.includes(item.id)) return
  } else if (!current.value.tools.some((tool) => tool.id === item.id))
    current.value.tools.push({
      id: item.id,
      name: item.name,
      serverId: item.serverId!,
      serverName: item.serverName!
    })
  const owner = chat.activeConversationId
  dismiss()
  current.value.text = removeComposerTrigger(current.value.text, token)
  void nextTick(() => {
    if (owner !== chat.activeConversationId) return
    input.value?.focus()
    input.value?.setSelectionRange(token.start, token.start)
    caret.value = token.start
  })
}
function move(step: number): void {
  const length = candidates.value.length
  if (!length) return
  index.value = (index.value + step + length) % length
  void nextTick(() => {
    if (trigger.value)
      document
        .getElementById(`${suggestionId}-${index.value}`)
        ?.scrollIntoView({ block: 'nearest' })
  })
}

watch(candidates, (items, previous) => {
  const active = previous[index.value]
  const retained = active
    ? items.findIndex((item) => item.kind === active.kind && item.id === active.id)
    : -1
  index.value = retained >= 0 ? retained : 0
  if (!items.length || !direction) return
  const buffered = direction
  direction = null
  if (
    buffered.key === queryKey.value &&
    buffered.expires >= performance.now() &&
    document.activeElement === input.value
  )
    move(buffered.step)
})

function keydown(event: KeyboardEvent): void {
  if (
    event.isComposing ||
    composing.value ||
    event.keyCode === 229 ||
    event.shiftKey ||
    event.ctrlKey ||
    event.altKey ||
    event.metaKey
  )
    return
  if (trigger.value && event.key === 'Tab') {
    const first = suggestions.value?.querySelector<HTMLElement>(
      '.suggestion-actions button:enabled'
    )
    if (first) {
      event.preventDefault()
      first.focus()
    }
    return
  }
  if (event.key === 'Enter') {
    event.preventDefault()
    if (props.disabled || event.repeat || performance.now() - compositionEndedAt < 40) return
    if (!trigger.value) {
      if (!busy.value) emit('send')
      return
    }
    const item = candidates.value[index.value]
    if (item) select(item)
    return
  }
  if (!trigger.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    dismiss()
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const step = event.key === 'ArrowDown' ? 1 : -1
    if (candidates.value.length) move(step)
    else if (isSearching.value && queryKey.value && !event.repeat)
      direction = { key: queryKey.value, step, expires: performance.now() + 500 }
  }
}

async function acceptFiles(files: File[], owner: string): Promise<void> {
  if (importing.has(owner)) {
    errors.value[owner] = '正在添加附件，请等当前批次处理完再试。'
    return
  }
  importing.add(owner)
  try {
    await readBatch(files, owner)
  } finally {
    importing.delete(owner)
  }
}

async function readBatch(files: File[], owner: string, names?: string[]): Promise<void> {
  if (!chat.conversations.some((item) => item.id === owner)) return
  const draft = drafts.get(owner)
  errors.value[owner] = ''
  const failures: string[] = []
  try {
    for (const [index, file] of files.slice(0, maxComposerFiles).entries()) {
      if (drafts.drafts[owner] !== draft) break
      const name = names?.[index] || file.name
      if (draft.snapshots.length + draft.images.length >= maxComposerFiles) {
        failures.push('每份草稿最多添加 20 个文件。')
        break
      }
      const mediaType = supportedImageType(file, name)
      if (mediaType) {
        const imageBytes = draft.images.reduce((sum, entry) => sum + entry.size, 0)
        if (
          !file.size ||
          file.size > 8 * 1024 * 1024 ||
          imageBytes + file.size > 16 * 1024 * 1024 ||
          draft.images.length >= 4
        ) {
          failures.push(`${name}：单张限 8 MiB，总计限 16 MiB，最多 4 张图片。`)
          continue
        }
        try {
          const image = await chat.uploadComposerImage(owner, file, name, mediaType)
          if (drafts.drafts[owner] === draft) draft.images.push(image)
        } catch (error) {
          failures.push(error instanceof Error ? error.message : '图片上传失败。')
        }
      } else {
        if (!isTextContextFile(name, file.type)) {
          failures.push(`${name}：请选择 UTF-8 文本或 PNG、JPEG、WebP 图片。`)
          continue
        }
        if (
          file.size > maxComposerFileBytes ||
          draft.snapshots.reduce((sum, item) => sum + item.size, 0) + file.size >
            maxComposerTotalBytes
        ) {
          failures.push(`${name}：单文件限 100KB，文本总量限 256KB。`)
          continue
        }
        const content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
        if (content.includes('\0')) {
          failures.push(`${name}：不是文本文件。`)
          continue
        }
        draft.snapshots.push({ id: crypto.randomUUID(), name, size: file.size, content })
      }
    }
    if (files.length > maxComposerFiles) failures.push('单次最多添加 20 个文件，其余未读取。')
  } catch {
    failures.push('部分文件无法读取，请确认文件为 UTF-8 文本。')
  } finally {
    errors.value[owner] = failures.join(' ')
  }
}
function supportedImageType(file: File, name: string): ImageDraft['mediaType'] | undefined {
  if (file.type === 'image/png' || file.type === 'image/jpeg' || file.type === 'image/webp')
    return file.type
  if (file.type && file.type !== 'application/octet-stream') return
  const extension = name.split('.').at(-1)?.toLowerCase()
  if (extension === 'png') return 'image/png'
  if (extension === 'jpeg' || extension === 'jpg') return 'image/jpeg'
  if (extension === 'webp') return 'image/webp'
  return undefined
}
async function selectImages(): Promise<void> {
  if (props.disabled || readingFiles.value) return
  const owner = chat.activeConversationId
  const select = window.api?.fileContext?.selectImageFiles
  if (!select) {
    imagePicker.value?.click()
    return
  }
  importing.add(owner)
  try {
    const files = (await select()).map(
      ({ name, mediaType, data }) => new File([new Uint8Array(data)], name, { type: mediaType })
    )
    if (files.length) await readBatch(files, owner)
  } catch (error) {
    errors.value[owner] = error instanceof Error ? error.message : '无法读取所选图片。'
  } finally {
    importing.delete(owner)
  }
}
function pickImages(event: Event): void {
  const target = event.target as HTMLInputElement
  const files = [...(target.files ?? [])]
  target.value = ''
  if (files.length) void acceptFiles(files, chat.activeConversationId)
}
defineExpose({ selectImages })

function paste(event: ClipboardEvent): void {
  const files = Array.from(event.clipboardData?.files ?? [])
  if (!files.length) return
  event.preventDefault()
  if (props.disabled) return
  void acceptFiles(files, chat.activeConversationId)
}
function drag(event: DragEvent): void {
  if (props.disabled) return
  if (
    event.dataTransfer?.types.some(
      (type) =>
        type === 'Files' ||
        type === conversationReferenceType ||
        (!props.plain && type === workspaceReferenceType)
    )
  ) {
    event.preventDefault()
    dragOver.value = true
  }
}
async function drop(event: DragEvent): Promise<void> {
  dragOver.value = false
  event.preventDefault()
  if (props.disabled || !event.dataTransfer) return
  const owner = chat.activeConversationId
  const conversationId = event.dataTransfer.getData(conversationReferenceType)
  if (conversationId) {
    const conversation = chat.conversations.find((item) => item.id === conversationId)
    errors.value[owner] = conversation
      ? drafts.referenceConversation(owner, { id: conversation.id, title: conversation.title })
      : '找不到这个会话。'
    return
  }
  const reference = event.dataTransfer.getData(workspaceReferenceType)
  if (reference) {
    if (props.plain) return
    const entry = parseWorkspaceReference(
      reference,
      owner,
      chat.activeWorkspace.workspacePath || ''
    )
    if (entry) chat.addWorkspaceReference(entry)
    else errors.value[owner] = '只能引用当前会话工作区中的文件。'
    return
  }
  const entries = Array.from(event.dataTransfer.items)
    .map((item) => item.webkitGetAsEntry?.())
    .filter((item): item is FileSystemEntry => Boolean(item))
  const fallback = Array.from(event.dataTransfer.files)
  if (!entries.some((entry) => entry.isDirectory)) {
    await acceptFiles(fallback, owner)
    return
  }
  const files: File[] = []
  const names: string[] = []
  let visited = 0
  async function visit(entry: FileSystemEntry, prefix = '', depth = 0): Promise<void> {
    if (++visited > 200 || depth > 6 || files.length >= maxComposerFiles) return
    const path = `${prefix}${entry.name}`
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) =>
        (entry as FileSystemFileEntry).file(resolve, reject)
      )
      files.push(file)
      names.push(path)
      return
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader()
    while (visited < 200 && files.length < maxComposerFiles) {
      const batch = await new Promise<FileSystemEntry[]>((resolve, reject) =>
        reader.readEntries(resolve, reject)
      )
      if (!batch.length) break
      for (const child of batch) await visit(child, `${path}/`, depth + 1)
    }
  }
  if (importing.has(owner)) {
    errors.value[owner] = '正在添加附件，请等当前批次处理完再试。'
    return
  }
  importing.add(owner)
  try {
    for (const entry of entries) await visit(entry)
    await readBatch(files, owner, names)
    if (visited >= 200 || files.length >= maxComposerFiles)
      errors.value[owner] += ' 文件夹导入已达上限，其余文件未读取。'
  } catch {
    errors.value[owner] = '文件夹读取失败，请改为拖入单个文件。'
  } finally {
    importing.delete(owner)
  }
}
function onVisibilityChange(): void {
  if (document.hidden) dismiss()
}
document.addEventListener('visibilitychange', onVisibilityChange)
window.addEventListener('blur', dismiss)
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  window.removeEventListener('blur', dismiss)
  dismiss()
})
</script>

<template>
  <div
    class="composer-input"
    :class="{ dragging: dragOver }"
    @dragover="drag"
    @dragleave.self="dragOver = false"
    @drop.stop="drop"
  >
    <div
      v-if="
        tools.length ||
        current.snapshots.length ||
        current.images.length ||
        current.quotes.length ||
        current.conversations.length
      "
      class="draft-items"
    >
      <span
        v-for="item in current.conversations"
        :key="item.id"
        class="draft-chip conversation-chip"
        :title="`引用会话：${item.title}`"
        ><MessagesSquare :size="13" /><span class="draft-name">{{ item.title }}</span
        ><small>会话</small
        ><button
          type="button"
          :aria-label="`移除会话引用 ${item.title}`"
          @click="
            current.conversations = current.conversations.filter((entry) => entry.id !== item.id)
          "
        >
          <X :size="13" /></button
      ></span>
      <span
        v-for="quote in current.quotes"
        :key="quote.id"
        class="draft-chip quote-chip"
        :title="quote.text"
        ><Quote :size="13" /><span class="quote-copy"
          ><span class="draft-name">{{ quoteExcerpt(quote.text, 60) }}</span
          ><small>{{ quoteSourceLabel(quote) }}</small></span
        ><button
          type="button"
          :aria-label="`移除引用 ${quoteExcerpt(quote.text, 20)}`"
          @click="current.quotes = current.quotes.filter((item) => item.id !== quote.id)"
        >
          <X :size="13" /></button
      ></span>
      <span
        v-for="tool in tools"
        :key="tool.id"
        class="draft-chip"
        :title="`${tool.serverName} / ${tool.name}`"
        ><Hash :size="13" /><span class="draft-name">{{ tool.serverName }} · {{ tool.name }}</span
        ><button
          type="button"
          :aria-label="`移除工具 ${tool.serverName} 的 ${tool.name}`"
          @click="current.tools = current.tools.filter((item) => item.id !== tool.id)"
        >
          <X :size="13" /></button
      ></span>
      <span
        v-for="file in current.snapshots"
        :key="file.id"
        class="draft-chip"
        :title="`${file.name} · 文本附件`"
        ><FileText :size="13" /><span class="draft-name">{{ file.name }}</span
        ><small>{{ file.attachmentId ? '已上传' : '文本快照' }}</small
        ><button
          type="button"
          :aria-label="`移除快照 ${file.name}`"
          @click="current.snapshots = current.snapshots.filter((item) => item.id !== file.id)"
        >
          <X :size="13" /></button
      ></span>
      <span v-for="image in current.images" :key="image.id" class="image-draft"
        ><ChatAttachmentImage
          :id="image.id"
          :conversation-id="chat.activeConversationId"
          :name="image.name" /><span class="draft-name" :title="image.name">{{ image.name }}</span
        ><button
          type="button"
          :aria-label="`移除图片 ${image.name}`"
          @click="current.images = current.images.filter((item) => item.id !== image.id)"
        >
          <X :size="14" /></button
      ></span>
    </div>
    <p v-if="unavailableSelection" class="input-notice error" role="status">
      {{ unavailableSelection }}
    </p>
    <p v-if="readingFiles" class="input-notice" role="status">
      <LoaderCircle class="spin" :size="13" />正在读取文件…
    </p>
    <p
      v-if="errors[chat.activeConversationId] || drafts.persistenceError"
      class="input-notice error"
      role="alert"
    >
      {{ errors[chat.activeConversationId] || drafts.persistenceError }}
    </p>
    <input
      ref="imagePicker"
      type="file"
      accept="image/png,image/jpeg,image/webp"
      hidden
      multiple
      @change="pickImages"
    />
    <textarea
      ref="input"
      v-model="current.text"
      rows="1"
      :disabled="disabled && !chat.activeConversation"
      :placeholder="
        disabled && chat.activeConversation
          ? '可继续编辑草稿，服务恢复后手动发送'
          : placeholder.split('（')[0]
      "
      :title="placeholder"
      :aria-description="placeholder"
      aria-autocomplete="list"
      aria-label="输入消息"
      :aria-expanded="Boolean(trigger)"
      :aria-controls="trigger ? suggestionId : undefined"
      :aria-activedescendant="trigger && candidates[index] ? `${suggestionId}-${index}` : undefined"
      @input="updateCaret"
      @click="updateCaret"
      @keyup.left="updateCaret"
      @keyup.right="updateCaret"
      @keydown="keydown"
      @compositionstart="compositionStart"
      @compositionend="compositionEnd"
      @paste="paste"
      @blur="blur"
    />
    <div v-if="dragOver" class="drop-label">
      {{ plain ? '放开以添加附件或引用会话' : '放开以引用文件 · 支持多文件与文件夹' }}
    </div>
    <FloatingPanel :open="Boolean(trigger)" :anchor="input" :width="420">
      <div
        ref="suggestions"
        class="suggestions"
        @focusout="blur"
        @keydown.esc.stop.prevent="closeActions"
      >
        <header>
          <AtSign v-if="trigger?.kind === '@'" :size="14" /><Sparkles
            v-else-if="trigger?.kind === '/'"
            :size="14"
          /><MessagesSquare v-else-if="trigger?.kind === '&'" :size="14" /><Hash
            v-else
            :size="14"
          />{{
            trigger?.kind === '@'
              ? '文件和待办'
              : trigger?.kind === '/'
                ? '已安装 Skill'
                : trigger?.kind === '&'
                  ? '引用会话'
                  : '已配置 MCP 工具'
          }}<small>↑↓ 选择 · Enter 引用</small>
        </header>
        <div role="status">
          <p v-if="showSearching">正在读取候选…</p>
          <p v-if="searchError">{{ searchError }}</p>
          <p v-else-if="!isSearching && !candidates.length && emptyReason">{{ emptyReason }}</p>
          <p v-if="isExtension && pageError">{{ pageError }}</p>
          <p v-for="{ server, page } in failedTools" :key="server.id">
            {{ server.name }} · {{ page?.error }}
          </p>
        </div>
        <div :id="suggestionId" role="listbox" aria-label="上下文联想" :aria-busy="isSearching">
          <button
            v-for="(item, at) in candidates"
            :id="`${suggestionId}-${at}`"
            :key="item.kind + ':' + item.id"
            type="button"
            role="option"
            tabindex="-1"
            :aria-selected="at === index"
            :class="{ selected: at === index }"
            @pointerdown.prevent="press($event, item)"
            @pointerleave="$event.buttons && (pressed = null)"
            @pointercancel="pressed = null"
            @click="commitClick($event, item)"
            @pointermove="!$event.buttons && (index = at)"
          >
            <Folder v-if="item.kind === 'directory'" :size="15" /><FileText
              v-else-if="item.kind === 'file'"
              :size="15"
            /><Sparkles v-else-if="item.kind === 'skill'" :size="15" /><MessagesSquare
              v-else-if="item.kind === 'conversation'"
              :size="15"
            /><ListTodo v-else-if="item.kind === 'todo'" :size="15" /><Hash
              v-else
              :size="15"
            /><span
              ><strong>{{ item.name }}</strong
              ><small>{{ item.detail }}</small></span
            >
          </button>
        </div>
        <div class="suggestion-actions" @mousedown.prevent @click.capture="returnToInput">
          <button v-if="searchError && kind === '@'" type="button" @click="searchRetry++">
            重试
          </button>
          <button
            v-if="isExtension && ownerId && extensions.overridesError && !restrictionsReady"
            type="button"
            @click="extensions.activateConversationOverrides(ownerId, true, true)"
          >
            重读会话设置
          </button>
          <button
            v-if="isExtension && registryError"
            type="button"
            :disabled="extensions.isLoading"
            @click="extensions.refreshGlobalRegistry(true, kind === '/' ? 'skill' : 'mcp')"
          >
            重读扩展列表
          </button>
          <button
            v-for="{ server } in failedTools"
            :key="server.id"
            type="button"
            @click="extensions.loadMcpCapabilities(server.id, 'tool', workspaceId, 'retry')"
          >
            重试 {{ server.name }}
          </button>
          <button v-if="matches.length > candidates.length" type="button" @click="limit += 40">
            显示更多匹配项
          </button>
          <button
            v-if="isExtension && !registryError && moreRegistry"
            type="button"
            :disabled="loadingPage || extensions.isLoading"
            @click="kind === '/' ? extensions.loadMoreSkills() : extensions.loadMoreMcpServers()"
          >
            {{ pageError ? '重试' : '继续加载' }}{{ kind === '/' ? ' Skill' : ' MCP 服务' }}
          </button>
          <button
            v-for="{ server, page } in moreTools"
            :key="server.id"
            type="button"
            :disabled="page?.loading"
            @click="extensions.loadMoreMcpCapabilities(server.id, 'tool', workspaceId)"
          >
            继续加载 {{ server.name }} 的工具
          </button>
          <button v-if="!candidates.length && trigger?.query" type="button" @click="clearQuery">
            清除关键词
          </button>
          <button
            v-if="isExtension && !candidates.length && !isSearching"
            type="button"
            @click="openExtensions"
          >
            查看扩展和会话设置
          </button>
        </div>
      </div>
    </FloatingPanel>
  </div>
</template>

<style scoped>
.composer-input {
  --composer-input-padding: 9px;
  --composer-input-min-height: calc(1lh + 2 * var(--composer-input-padding));
  position: relative;
  display: flex;
  min-width: 0;
  min-height: var(--composer-input-min-height);
  flex-direction: column;
  border-radius: var(--ui-radius);
  font-size: 14px;
  line-height: 22px;
}
.composer-input.dragging {
  outline: 1px solid var(--ui-accent);
  background: rgba(var(--ui-accent-rgb), 0.06);
}
textarea {
  display: block;
  width: 100%;
  min-height: var(--composer-input-min-height);
  max-height: min(27dvh, 220px);
  field-sizing: content;
  flex: 0 1 auto;
  overflow-y: auto;
  overscroll-behavior: contain;
  resize: none;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  padding: var(--composer-input-padding) var(--composer-gutter, 12px);
}
textarea:placeholder-shown {
  white-space: nowrap;
}
textarea::placeholder {
  color: var(--ui-muted);
}
textarea:disabled {
  cursor: not-allowed;
  opacity: 0.72;
}
.draft-items {
  display: flex;
  min-height: 0;
  max-height: var(--composer-attachments-max-height);
  flex: 0 1 auto;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 6px;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 10px var(--composer-gutter, 12px) 0;
}
.draft-chip,
.image-draft {
  display: inline-flex;
  min-width: 0;
  max-width: min(320px, 100%);
  min-height: 28px;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--composer-chip-border, var(--ui-border));
  border-radius: 6px;
  background: var(--composer-chip-bg, transparent);
  color: var(--ui-secondary);
  padding: 2px 4px 2px 7px;
  font-size: 12px;
}
.draft-chip > svg,
.draft-chip small {
  flex: 0 0 auto;
  color: var(--ui-muted);
}
.draft-chip small {
  font-size: 10px;
}
.conversation-chip > svg {
  color: var(--ui-accent);
}
.quote-chip {
  border-color: rgba(var(--ui-accent-rgb), 0.28);
  background: rgba(var(--ui-accent-rgb), 0.06);
}
.quote-chip > svg {
  color: var(--ui-accent);
}
.quote-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  line-height: 1.25;
}
.draft-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.draft-items button {
  display: grid;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  place-items: center;
  padding: 0;
  color: var(--ui-muted);
  border: 0;
  border-radius: 4px;
  background: transparent;
  cursor: pointer;
}
.draft-items button:hover {
  color: var(--ui-text);
  background: var(--ui-hover);
}
.image-draft :deep(img) {
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  border-radius: 4px;
  object-fit: contain;
}
.input-notice {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 4px var(--composer-gutter, 12px);
  font-size: 11px;
  color: var(--ui-muted);
}
.input-notice.error {
  color: var(--ui-danger);
}
.drop-label {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: var(--ui-elevated);
  opacity: 0.95;
  border-radius: 10px;
  pointer-events: none;
  color: var(--ui-accent);
  font-size: 12px;
}
.suggestions {
  padding: 5px;
}
.suggestions header {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--ui-muted);
  font-size: 12px;
  padding: 8px;
}
.suggestions header small {
  margin-left: auto;
  font-size: 10px;
  color: var(--ui-muted);
}
.suggestions button {
  display: flex;
  min-height: 44px;
  width: 100%;
  gap: 9px;
  align-items: center;
  text-align: left;
  padding: 8px;
  background: none;
  border: 0;
  border-radius: 7px;
  color: var(--ui-text);
  cursor: pointer;
}
.suggestions button.selected {
  background: var(--ui-hover);
  box-shadow: inset 3px 0 var(--ui-accent);
}
.suggestion-actions {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}
.suggestion-actions button {
  width: auto;
  font-size: 12px;
  overflow-wrap: anywhere;
  text-decoration: underline;
}
.suggestion-actions button:focus-visible {
  outline-offset: -2px;
}
@media (any-pointer: coarse) {
  .draft-items button {
    width: 44px;
    height: 44px;
  }
}
.suggestions button > span {
  min-width: 0;
  display: grid;
  gap: 3px;
}
.suggestions strong {
  overflow-wrap: anywhere;
  font-weight: 500;
  font-size: 12px;
}
.suggestions small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ui-muted);
  font-size: 10px;
}
.suggestions p {
  margin: 10px;
  font-size: 12px;
  color: var(--ui-muted);
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
