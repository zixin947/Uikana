<script setup lang="ts">
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  CircleStop,
  Code2,
  FileCode2,
  Globe2,
  LoaderCircle,
  Plug,
  Plus,
  RefreshCw,
  RotateCw,
  Server,
  ShieldCheck,
  Trash2,
  Wrench,
  X
} from '@lucide/vue'
import {
  computed,
  h,
  nextTick,
  onBeforeUnmount,
  ref,
  shallowRef,
  watch,
  type FunctionalComponent
} from 'vue'
import { useDelayedIndicator, useLatestRequest } from '../../lib/usePending'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { createMcpUpdatePayload, useExtensionsStore } from '../../stores/extensions'
import type {
  McpCapabilityType,
  McpEditField,
  McpServerCreateIn,
  McpServerOut,
  McpTransport,
  SkillCreateIn,
  SkillDetailOut,
  SkillOut
} from '../../stores/extensions'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { useServicesStore } from '../../stores/services'

type ExtensionTab = 'skills' | 'mcp' | 'builtin'
type EditorMode = 'create' | 'edit' | null
interface SkillDraft {
  name: string
  description: string
  instructions: string
  license: string
  compatibility: string
  allowedTools: string
  enabled: boolean
}

interface McpDraft {
  name: string
  slug: string
  transport: McpTransport
  enabled: boolean
  command: string
  args: string
  env: string
  secretNames: string
  secretValues: string
  clearSecretNames: string
  networkAccess: boolean
  url: string
  headers: string
}

const chatStore = useChatStore()
const extensionsStore = useExtensionsStore()
const servicesStore = useServicesStore()
const { activePersistedConversationId: activeConversationId, activeWorkspace } =
  storeToRefs(chatStore)
const {
  businessReady,
  canUseAi,
  readyCycle,
  snapshot: servicesSnapshot
} = storeToRefs(servicesStore)
const {
  visibleSkills: skills,
  panelTab: activeTab,
  skillNextCursor,
  selectedSkillId,
  selectedSkillDetail,
  selectedSkillResources,
  skillResourceNextCursor,
  selectedSkillResource,
  visibleMcpServers: mcpServers,
  mcpNextCursor,
  selectedMcpServerId,
  selectedMcpServerDetail,
  isLoading,
  isLoadingSkillDetail,
  isLoadingMcpDetail,
  skillRegistryError,
  mcpRegistryError,
  skillPageError,
  mcpPageError,
  skillResourceError,
  previewError,
  previewPath,
  isLoadingMoreSkills,
  isLoadingMoreMcp,
  isLoadingSkillResources,
  isLoadingSkillResource,
  pendingActionKeys,
  loadError,
  skillError,
  mcpError,
  integrationUnavailable,
  disabledSkillIds,
  disabledMcpServerIds,
  overridesKnown,
  overridesError
} = storeToRefs(extensionsStore)

const skillEditorMode = ref<EditorMode>(null)
const mcpEditorMode = ref<EditorMode>(null)
const skillBase = shallowRef<SkillDetailOut | null>(null)
const mcpBase = shallowRef<McpServerOut | null>(null)
const deleteTarget = ref<{
  kind: 'skill' | 'mcp'
  id: string
  name: string
  revision: number
} | null>(null)
const enableMcpTarget = shallowRef<McpServerOut | 'form' | null>(null)
const importing = ref(false)
const importEnabled = ref(false)
const saving = ref(false)
const dirty = ref(false)
const discarding = ref(false)
const comparing = ref(false)
const editorError = ref('')
const confirmationError = ref('')
let lastEditorFocus: { field: string; scroll: number } | null = null
const extensionDialogRef = ref<HTMLElement | null>(null)
const extensionDialogOpen = computed(() =>
  Boolean(
    skillEditorMode.value ||
    mcpEditorMode.value ||
    deleteTarget.value ||
    enableMcpTarget.value ||
    importing.value
  )
)
const serviceKey = computed(() => [servicesSnapshot.value?.generation, readyCycle.value].join(':'))
const editorSource = ref('')
const reload = useLatestRequest()
const capabilityType = ref<McpCapabilityType>('tool')
const capabilityLabels = { tool: '工具', resource: '资源', prompt: '提示词' }
const skillDraft = ref(createEmptySkillDraft())
const mcpDraft = ref(createEmptyMcpDraft())
const mcpDirtyFields = ref<McpEditField[]>([])
const currentWorkspaceId = computed(() => activeWorkspace.value.workspaceId || null)
const selectionReady = computed(() =>
  Boolean(activeConversationId.value && extensionsStore.canUseOverrides(activeConversationId.value))
)
const canCreate = computed(
  () => businessReady.value && !isLoading.value && !pendingActionKeys.value.length
)
const registryError = computed(() =>
  activeTab.value === 'skills' ? skillRegistryError.value : mcpRegistryError.value
)
const canWrite = computed(() => canCreate.value && !registryError.value)
const showLoading = useDelayedIndicator(isLoading)
const showSkillDetail = useDelayedIndicator(isLoadingSkillDetail)
const showMcpDetail = useDelayedIndicator(isLoadingMcpDetail)
const showResources = useDelayedIndicator(isLoadingSkillResources)
const showPreview = useDelayedIndicator(isLoadingSkillResource)
const capability = computed(() =>
  extensionsStore.capabilityPage(
    selectedMcpServerId.value,
    capabilityType.value,
    currentWorkspaceId.value
  )
)
const showCapabilities = useDelayedIndicator(computed(() => Boolean(capability.value?.loading)))
const expanded = ref(new Set<string>())
const capabilityScope = computed(() =>
  JSON.stringify([currentWorkspaceId.value, selectedMcpServerId.value, capabilityType.value])
)
watch([capabilityScope, capability], () => expanded.value.clear())
const runtimeNote = computed(() => {
  if (!canUseAi.value) return 'AI 服务尚未就绪，暂时无法测试、重启或读取能力。'
  if (selectedMcpServerDetail.value?.transport === 'stdio' && !currentWorkspaceId.value)
    return '请先为会话绑定工作区，再测试、重启或读取本地服务能力。'
  if (mcpRegistryError.value) return '请先重新读取服务列表。'
  if (!selectedMcpServerDetail.value?.enabled) return '服务已停用。启用后可重启或读取能力。'
  return ''
})
const probeFeedback = ref('')
const probeRead = useLatestRequest()
watch([selectedMcpServerId, currentWorkspaceId, serviceKey], () => {
  probeRead.cancel()
  probeFeedback.value = ''
})

const root = ref<HTMLElement | null>(null)
const keyword = ref('')
const filter = ref<'all' | 'enabled' | 'disabled' | 'issue'>('all')
const filtering = computed(() => Boolean(keyword.value.trim() || filter.value !== 'all'))
function resetFilter(): void {
  keyword.value = ''
  filter.value = 'all'
}
function openImport(): void {
  importEnabled.value = false
  importing.value = true
}
function matches(item: SkillOut | McpServerOut): boolean {
  if (!item.name.toLowerCase().includes(keyword.value.trim().toLowerCase())) return false
  if (filter.value === 'issue')
    return 'validationStatus' in item
      ? item.validationStatus === 'invalid'
      : item.runtimeStatus === 'degraded'
  return filter.value === 'all' || item.enabled === (filter.value === 'enabled')
}
const filteredSkills = computed(() => skills.value.filter(matches))
const filteredServers = computed(() => mcpServers.value.filter(matches))
const filtered = computed(() =>
  activeTab.value === 'skills' ? filteredSkills.value : filteredServers.value
)
const rowTabStop = computed(() => {
  const id = activeTab.value === 'skills' ? selectedSkillId.value : selectedMcpServerId.value
  return filtered.value.some((item) => item.id === id) ? id : filtered.value[0]?.id
})
const tabPositions = new Map<ExtensionTab, { list: number; detail: number; layout: number }>()
function rememberScroll(tab: ExtensionTab): void {
  const top = (name: string): number => root.value?.querySelector(name)?.scrollTop ?? 0
  tabPositions.set(tab, {
    list: top('.resource-list'),
    detail: top('.resource-detail'),
    layout: top('.management-layout')
  })
}
watch(activeTab, (tab, previous) => {
  rememberScroll(previous)
  void nextTick(() => {
    if (tab !== activeTab.value) return
    const saved = tabPositions.get(tab)
    root.value?.querySelector('.resource-list')?.scrollTo(0, saved?.list ?? 0)
    root.value?.querySelector('.resource-detail')?.scrollTo(0, saved?.detail ?? 0)
    root.value?.querySelector('.management-layout')?.scrollTo(0, saved?.layout ?? 0)
  })
})
watch([skills, mcpServers], () => {
  const list = root.value?.querySelector<HTMLElement>('.resource-list')
  if (!list?.scrollTop) return
  const anchor = Array.from(list.querySelectorAll<HTMLElement>('.resource-row')).find(
    (row) => row.offsetTop + row.offsetHeight > list.scrollTop
  )
  const position = list.scrollTop
  const offset = anchor ? position - anchor.offsetTop : 0
  void nextTick(() => {
    if (list.isConnected)
      list.scrollTop = anchor?.isConnected ? anchor.offsetTop + offset : position
  })
})

function moveChoice(event: KeyboardEvent): void {
  if (event.isComposing || event.altKey || event.metaKey || event.ctrlKey) return
  const group = event.currentTarget as HTMLElement
  const current = event.target as HTMLElement
  const row = current.matches('.resource-row-main')
  if (!row && !current.matches('[role="radio"]')) return
  const items = Array.from(
    group.querySelectorAll<HTMLButtonElement>(
      row ? '.resource-row-main:enabled' : '[role="radio"]:enabled'
    )
  )
  const at = items.indexOf(current as HTMLButtonElement)
  if (at < 0) return
  const positions: Record<string, number> = {
    ArrowLeft: at - 1,
    ArrowUp: at - 1,
    ArrowRight: at + 1,
    ArrowDown: at + 1,
    Home: 0,
    End: items.length - 1
  }
  if (!Object.hasOwn(positions, event.key)) return
  event.preventDefault()
  const next = items[(positions[event.key] + items.length) % items.length]
  next.focus()
  if (!row) next.click()
}

function saveEditorFocus(): void {
  const dialog = extensionDialogRef.value
  const field = document.activeElement
  if (dialog && field && dialog.contains(field))
    lastEditorFocus = {
      field: field?.getAttribute('name') || '',
      scroll: dialog.scrollTop
    }
}
function closeExtensionDialog(): void {
  if (saving.value) return
  confirmationError.value = ''
  if (discarding.value) discarding.value = false
  else if (enableMcpTarget.value) enableMcpTarget.value = null
  else if (deleteTarget.value) deleteTarget.value = null
  else if (importing.value) importing.value = false
  else if (dirty.value) {
    saveEditorFocus()
    discarding.value = true
  } else finishEditor()
}
useDialogFocus(extensionDialogRef, extensionDialogOpen, closeExtensionDialog)
watch(
  extensionDialogRef,
  (dialog) => {
    if (!dialog) return
    if (lastEditorFocus && dialog.matches('.editor-dialog')) {
      const { field, scroll } = lastEditorFocus
      lastEditorFocus = null
      dialog.scrollTop = scroll
      const control = field
        ? dialog.querySelector<HTMLElement>('[name="' + CSS.escape(field) + '"]')
        : null
      const fallback =
        dialog.querySelector<HTMLElement>('button[type="submit"]:enabled') ??
        dialog.querySelector<HTMLElement>('[data-initial-focus]')
      ;(control ?? fallback)?.focus()
      return
    }
    dialog.querySelector<HTMLElement>('[data-initial-focus]')?.focus({ preventScroll: true })
  },
  { flush: 'post' }
)
watch(
  saving,
  (active) => {
    const dialog = extensionDialogRef.value
    if (!dialog || active || document.activeElement !== document.body) return
    const target =
      dialog.querySelector<HTMLElement>('[role="alert"]') ??
      dialog.querySelector<HTMLElement>('[data-initial-focus]')
    if (target?.matches('[role="alert"]')) target.tabIndex = -1
    target?.focus()
  },
  { flush: 'post' }
)
watch(extensionDialogOpen, (open) => {
  if (open) {
    lastEditorFocus = null
    editorSource.value = serviceKey.value
    confirmationError.value = ''
  } else {
    void nextTick(() => {
      if (document.activeElement === document.body)
        root.value
          ?.querySelector<HTMLElement>(
            '.resource-row-main[tabindex="0"], .resource-list header button:enabled'
          )
          ?.focus({ preventScroll: true })
    })
  }
})
onBeforeUnmount(() => {
  reload.cancel()
  mcpDraft.value = createEmptyMcpDraft()
})

const builtinTools = [
  { name: '读取文件', code: 'read_file', description: '读取工作区内允许访问的文本文件。' },
  { name: '写入文件', code: 'write_file', description: '在审批与工作区边界内创建文本文件。' },
  { name: '编辑文件', code: 'edit_file', description: '对工作区文本文件执行受控修改。' },
  { name: '运行命令', code: 'bash', description: '在沙箱、权限规则和审批策略内运行命令。' }
]

watch(
  [businessReady, readyCycle, () => servicesSnapshot.value?.generation ?? 0],
  ([ready, cycle, serviceGeneration]) => {
    void extensionsStore.syncServiceState(ready, cycle, serviceGeneration)
  },
  { immediate: true }
)

watch(
  [activeConversationId, businessReady],
  ([conversationId, ready]) => {
    if (ready) void extensionsStore.activateConversationOverrides(conversationId, true)
  },
  { immediate: true }
)

type Field = 'name' | 'description' | 'instructions' | 'compatibility' | McpEditField
type FieldErrors = Partial<Record<Field, string>>
const touched = ref(new Set<Field>())
const submitted = ref(false)
const replaceRuntime = ref(false)
const runtimeChanged = computed(
  () =>
    mcpEditorMode.value === 'create' ||
    replaceRuntime.value ||
    mcpDirtyFields.value.some(
      (field) => !['name', 'slug', 'enabled', 'secretValues', 'clearSecretNames'].includes(field)
    )
)
const fields = computed<FieldErrors>(() => {
  const errors: FieldErrors = {}
  const name = (skillEditorMode.value ? skillDraft.value : mcpDraft.value).name.trim()
  if (!name) errors.name = '请输入名称，不能只填空格。'
  else if ([...name].length > 128) errors.name = '名称最多 128 个字符。'
  if (skillEditorMode.value) {
    const draft = skillDraft.value
    if (!draft.description.trim() || [...draft.description.trim()].length > 1024)
      errors.description = '请输入 1 至 1024 个字符的描述。'
    if ([...draft.compatibility.trim()].length > 500)
      errors.compatibility = '兼容性说明最多 500 个字符。'
    if (!draft.instructions.trim()) errors.instructions = '请输入 Skill 说明，不能只填空格。'
    return errors
  }
  const draft = mcpDraft.value
  const stdio = draft.transport === 'stdio'
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(draft.slug.trim()))
    errors.slug = '请用小写字母或数字，词组间可用一个连字符。'
  if (runtimeChanged.value) {
    if (stdio && !draft.command.trim()) errors.command = '请填写可执行文件。'
    if (!stdio) {
      try {
        const target = new URL(draft.url.trim())
        if (
          !['http:', 'https:'].includes(target.protocol) ||
          target.username ||
          target.password ||
          target.hash
        )
          errors.url = '请填写不含账号、密码和片段的服务地址。'
      } catch {
        errors.url = '请填写有效的 HTTPS 或本机回环地址。'
      }
    }
    if (mcpBase.value && !replaceRuntime.value) {
      const required: McpEditField[] = stdio ? ['args', 'env'] : ['headers']
      for (const field of required)
        if (!mcpDirtyFields.value.includes(field))
          errors[field] = '请重新填写，或明确确认整组替换后留空。'
    }
  }
  const publicField = stdio ? 'env' : 'headers'
  const valid = stdio ? /^[A-Za-z_][A-Za-z0-9_]{0,127}$/ : /^[A-Za-z0-9][A-Za-z0-9-]{0,127}$/
  const key = (name: string): string => (stdio ? name : name.toLowerCase())
  const secrets = splitList(draft.secretNames)
  const clear = splitList(draft.clearSecretNames)
  for (const [field, names] of [
    ['secretNames', secrets],
    ['clearSecretNames', clear]
  ] as const) {
    if (names.some((name) => !valid.test(name)) || new Set(names.map(key)).size !== names.length)
      errors[field] = '名称格式无效或重复，请逐项检查。'
  }
  const secretKeys = new Set(secrets.map(key))
  for (const field of [publicField, 'secretValues'] as const) {
    const seen = new Set<string>()
    const problems: string[] = []
    for (const { name, value, line } of keyValueLines(draft[field])) {
      let problem = ''
      if (!name || !valid.test(name)) problem = '请按 NAME=value 填写有效名称'
      else if (seen.has(key(name))) problem = '名称重复'
      else if (field === 'secretValues') {
        if (!secrets.includes(name)) problem = '请先声明同名密钥'
        else if (clear.includes(name)) problem = '不能同时设置和清除'
        else if (!value || value.length > 65536) problem = '密钥值为空或过长'
      } else if (secretKeys.has(key(name))) problem = '与密钥重名'
      else if (value.length > 8192) problem = '值过长'
      seen.add(key(name))
      if (problem) problems.push(`第 ${line} 行：${problem}`)
    }
    if (problems.length) errors[field] = problems.join('。')
  }
  return errors
})
function fieldError(field: Field): string {
  return submitted.value || touched.value.has(field) ? (fields.value[field] ?? '') : ''
}
const FieldError: FunctionalComponent<{ field: Field }> = ({ field }) => {
  const message = fieldError(field)
  return message
    ? h('span', { id: 'extension-error-' + field, class: 'field-error', role: 'alert' }, message)
    : null
}
function fieldProps(field: Field): Record<string, unknown> {
  const invalid = Boolean(fieldError(field))
  return {
    name: field,
    'aria-invalid': invalid,
    'aria-describedby': invalid ? 'extension-error-' + field : undefined,
    onBlur: () => touched.value.add(field)
  }
}
function validateFields(): boolean {
  submitted.value = true
  if (!Object.keys(fields.value).length) return true
  void nextTick(() =>
    extensionDialogRef.value?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
  )
  return false
}
function resetForm(): void {
  alternate.value = { names: '', fields: [], replace: false }
  touched.value.clear()
  submitted.value = false
  dirty.value = false
  comparing.value = false
  replaceRuntime.value = false
  mcpDirtyFields.value = []
  editorError.value = ''
}
function finishEditor(): void {
  reload.cancel()
  discarding.value = false
  enableMcpTarget.value = null
  skillEditorMode.value = null
  mcpEditorMode.value = null
  skillBase.value = null
  mcpBase.value = null
  skillDraft.value = createEmptySkillDraft()
  mcpDraft.value = createEmptyMcpDraft()
  resetForm()
}

const sourceChanged = computed(
  () => !businessReady.value || editorSource.value !== serviceKey.value
)
const skillChanged = computed(() => {
  const base = skillBase.value
  return (
    base &&
    (extensionsStore.skillConflictId === base.id ||
      selectedSkillId.value !== base.id ||
      !skills.value.some(
        (item) =>
          item.id === base.id &&
          item.revision === base.revision &&
          item.contentSha256 === base.contentSha256
      ))
  )
})
const mcpChanged = computed(() => {
  const base = mcpBase.value
  return (
    base &&
    (extensionsStore.mcpConflictId === base.id ||
      selectedMcpServerId.value !== base.id ||
      !mcpServers.value.some(
        (item) =>
          item.id === base.id &&
          item.configRevision === base.configRevision &&
          item.configSha256 === base.configSha256
      ))
  )
})
const blocked = computed(() => saving.value || !canWrite.value || sourceChanged.value)
const editorNotice = computed(() => {
  if (sourceChanged.value) return '服务已变化。请保留草稿，确认来源后重新打开。'
  if (registryError.value) return '列表读取失败，已保留草稿。请重新读取列表。'
  if (skillChanged.value || mcpChanged.value)
    return '原对象已变化或不可用。已保留草稿，重新加载会替换当前表单。'
  return ''
})
function skillFields(detail: SkillDetailOut): SkillDraft {
  return {
    name: detail.name,
    description: detail.description,
    instructions: detail.instructions,
    license: detail.license ?? '',
    compatibility: detail.compatibility ?? '',
    allowedTools: detail.allowedTools.join(', '),
    enabled: detail.enabled
  }
}
const differences = computed(() => {
  const detail = selectedSkillDetail.value
  if (!comparing.value || !detail || detail.id !== skillBase.value?.id) return []
  const latest = skillFields(detail)
  const labels = {
    name: '名称',
    description: '描述',
    instructions: '说明',
    license: '许可',
    compatibility: '兼容性',
    allowedTools: '允许工具',
    enabled: '启用'
  }
  return (Object.keys(labels) as (keyof SkillDraft)[])
    .filter((key) => latest[key] !== skillDraft.value[key])
    .map((key) => ({
      label: labels[key],
      value: key === 'enabled' ? (latest.enabled ? '是' : '否') : latest[key] || '空'
    }))
})

function openCreateSkill(): void {
  if (!canWrite.value) return
  resetForm()
  skillBase.value = null
  skillDraft.value = createEmptySkillDraft()
  skillEditorMode.value = 'create'
}

function openEditSkill(): void {
  const detail = selectedSkillDetail.value
  if (!detail) return
  resetForm()
  skillBase.value = detail
  extensionsStore.skillConflictId = ''
  skillDraft.value = skillFields(detail)
  skillEditorMode.value = 'edit'
}

async function saveSkill(asNew = false): Promise<void> {
  if (blocked.value || (!asNew && skillChanged.value) || !validateFields()) return
  const payload = createSkillPayload()
  const base = skillBase.value
  if (skillEditorMode.value === 'edit' && !base) return
  saving.value = true
  try {
    const result =
      base && !asNew
        ? await extensionsStore.updateSkill(base.id, payload, base.revision)
        : await extensionsStore.createSkill(payload)
    if (result && !sourceChanged.value) finishEditor()
    else editorError.value = skillError.value || '未能保存 Skill，请检查列表后再试。'
  } finally {
    saving.value = false
  }
}

async function reloadEditor(compare: boolean): Promise<void> {
  if (blocked.value) return
  const signal = reload.begin()
  saving.value = true
  try {
    const skill = skillBase.value
    const server = mcpBase.value
    if (skill) {
      const detail = await extensionsStore.selectSkill(skill.id)
      if (signal.aborted || sourceChanged.value) return
      if (
        !detail ||
        detail.id !== skill.id ||
        selectedSkillDetail.value?.id !== skill.id ||
        selectedSkillDetail.value.revision !== detail.revision
      ) {
        editorError.value = skillError.value || '无法读取目标 Skill，已保留草稿。'
        return
      }
      if (compare) {
        comparing.value = true
        editorError.value = ''
      } else openEditSkill()
    } else if (server) {
      const detail = await extensionsStore.selectMcpServer(server.id)
      if (signal.aborted || sourceChanged.value) return
      if (
        detail?.id === server.id &&
        selectedMcpServerDetail.value?.id === server.id &&
        selectedMcpServerDetail.value.configRevision === detail.configRevision
      )
        openEditMcp()
      else editorError.value = mcpError.value || '无法读取目标服务，已保留草稿。'
    }
  } finally {
    saving.value = false
  }
}

async function importSkillFromLocal(): Promise<void> {
  if (blocked.value) return
  saving.value = true
  try {
    const selection = await window.api.extensions.selectSkillPackage()
    if (!selection || sourceChanged.value) return
    const imported = await extensionsStore.importLocalSkill({
      path: selection.path,
      enabled: importEnabled.value
    })
    if (imported) importing.value = false
    else confirmationError.value = skillError.value || '导入失败，请重试。'
  } catch {
    confirmationError.value = '无法选择本地 Skill 包，请重试。'
  } finally {
    saving.value = false
  }
}

async function validateSelectedSkill(): Promise<void> {
  if (selectedSkillId.value && canWrite.value)
    await extensionsStore.validateSkill(selectedSkillId.value)
}

async function confirmDelete(): Promise<void> {
  const target = deleteTarget.value
  if (!target || blocked.value) return
  const revision =
    target.kind === 'skill'
      ? skills.value.find((item) => item.id === target.id)?.revision
      : mcpServers.value.find((item) => item.id === target.id)?.configRevision
  if (target.revision !== revision) {
    confirmationError.value = '对象已变化或移除，请取消并重新确认。'
    return
  }
  saving.value = true
  try {
    const deleted =
      target.kind === 'skill'
        ? await extensionsStore.deleteSkill(target.id)
        : await extensionsStore.deleteMcpServer(target.id)
    if (deleted) deleteTarget.value = null
    else
      confirmationError.value =
        (target.kind === 'skill' ? skillError.value : mcpError.value) || '删除失败，请重试。'
  } finally {
    saving.value = false
  }
}

async function toggleGlobalSkillEnabled(event: Event, skill: SkillOut): Promise<void> {
  const input = event.currentTarget as HTMLInputElement
  const saved = await extensionsStore.setSkillEnabled(skill, input.checked)
  if (!saved) input.checked = skill.enabled
}

async function toggleGlobalMcpEnabled(event: Event, server: McpServerOut): Promise<void> {
  const input = event.currentTarget as HTMLInputElement
  const enabled = input.checked
  if (enabled) {
    input.checked = server.enabled
    enableMcpTarget.value = server
    return
  }
  const saved = await extensionsStore.setMcpServerEnabled(server, false)
  if (!saved) input.checked = server.enabled
}

type McpSummary = Pick<McpServerOut, 'name' | 'transport' | 'stdio' | 'http'>
const enableSummary = computed<McpSummary | null>(() => {
  const target = enableMcpTarget.value
  if (target !== 'form') return target
  if (mcpBase.value && !runtimeChanged.value)
    return { ...mcpBase.value, name: mcpDraft.value.name.trim() }
  const { name, transport, stdio, http } = createMcpPayload()
  return { name, transport, stdio, http }
})
async function confirmEnableMcp(): Promise<void> {
  const server = enableMcpTarget.value
  if (!server || blocked.value) return
  if (server === 'form') {
    if (mcpChanged.value) {
      confirmationError.value = '服务配置已变化，请返回表单重新加载。'
      return
    }
    await saveMcp(true)
    return
  }
  saving.value = true
  try {
    if (await extensionsStore.setMcpServerEnabled(server, true)) enableMcpTarget.value = null
    else confirmationError.value = mcpError.value || '未能启用该服务，请重试。'
  } finally {
    saving.value = false
  }
}

async function toggleConversationSkill(event: Event, skillId: string): Promise<void> {
  const input = event.currentTarget as HTMLInputElement
  const saved = await extensionsStore.toggleSkillDisabled(skillId)
  if (!saved) input.checked = !extensionsStore.isSkillDisabled(skillId)
}

async function toggleConversationMcp(event: Event, serverId: string): Promise<void> {
  const input = event.currentTarget as HTMLInputElement
  const saved = await extensionsStore.toggleMcpServerDisabled(serverId)
  if (!saved) input.checked = !extensionsStore.isMcpServerDisabled(serverId)
}

function openCreateMcp(): void {
  if (!canWrite.value) return
  resetForm()
  mcpBase.value = null
  mcpDraft.value = createEmptyMcpDraft()
  mcpEditorMode.value = 'create'
}
function openEditMcp(): void {
  const server = selectedMcpServerDetail.value
  if (!server) return
  resetForm()
  mcpBase.value = server
  extensionsStore.mcpConflictId = ''
  mcpDraft.value = {
    ...createEmptyMcpDraft(),
    name: server.name,
    slug: server.slug,
    transport: server.transport,
    enabled: server.enabled,
    secretNames: (server.stdio?.secretEnvNames ?? server.http?.secretHeaderNames ?? []).join(', '),
    networkAccess: server.stdio?.networkAccess ?? false
  }
  mcpEditorMode.value = 'edit'
}

async function saveMcp(confirmed: boolean): Promise<void> {
  if (blocked.value || mcpChanged.value || !validateFields()) return
  const payload = createMcpPayload()
  const base = mcpBase.value
  if (mcpEditorMode.value === 'edit' && !base) return
  const changed = new Set(mcpDirtyFields.value)
  if (replaceRuntime.value) {
    const group: McpEditField[] =
      payload.transport === 'stdio' ? ['command', 'args', 'env'] : ['url', 'headers']
    group.forEach((field) => changed.add(field))
  }
  const update = base
    ? createMcpUpdatePayload(payload, [...changed], splitList(mcpDraft.value.clearSecretNames))
    : null
  if (update && !update.payload) {
    editorError.value = update.error
    return
  }
  if (!confirmed && payload.enabled && !base?.enabled) {
    editorError.value = ''
    saveEditorFocus()
    confirmationError.value = ''
    enableMcpTarget.value = 'form'
    return
  }
  saving.value = true
  try {
    let result: McpServerOut | null
    if (base) {
      if (!update?.payload) return
      result = await extensionsStore.updateMcpServer(base.id, update.payload, base)
    } else result = await extensionsStore.createMcpServer(payload)
    if (result && !sourceChanged.value) finishEditor()
    else {
      enableMcpTarget.value = null
      editorError.value = mcpError.value || '未能保存服务，请检查配置后重试。'
    }
  } finally {
    saving.value = false
  }
}

function markMcpDirty(field: McpEditField): void {
  if (!mcpDirtyFields.value.includes(field)) mcpDirtyFields.value.push(field)
}

const alternate = ref({ names: '', fields: [] as McpEditField[], replace: false })
function changeMcpTransport(transport: McpTransport): void {
  const draft = mcpDraft.value
  if (draft.transport === transport) return
  dirty.value = true
  const shared: McpEditField[] = ['name', 'slug', 'enabled']
  const saved = alternate.value
  alternate.value = {
    names: draft.secretNames,
    fields: mcpDirtyFields.value.filter(
      (field) =>
        !shared.includes(field) &&
        !['transport', 'secretValues', 'clearSecretNames'].includes(field)
    ),
    replace: replaceRuntime.value
  }
  mcpDirtyFields.value = [
    ...mcpDirtyFields.value.filter((field) => shared.includes(field)),
    ...saved.fields
  ]
  replaceRuntime.value = saved.replace
  draft.secretNames = saved.names
  draft.secretValues = ''
  draft.clearSecretNames = ''
  draft.transport = transport
  if (mcpBase.value && transport !== mcpBase.value.transport) markMcpDirty('transport')
}

async function loadCapabilities(
  type: McpCapabilityType,
  mode: 'initial' | 'retry' | 'refresh' = 'initial'
): Promise<void> {
  capabilityType.value = type
  if (
    !selectedMcpServerId.value ||
    runtimeNote.value ||
    extensionsStore.isMutating('mcp', selectedMcpServerId.value)
  )
    return
  await extensionsStore.loadMcpCapabilities(
    selectedMcpServerId.value,
    type,
    currentWorkspaceId.value,
    mode
  )
}
function toggleSchema(event: Event, id: string): void {
  if (!(event.currentTarget as HTMLElement).isConnected) return
  if ((event.currentTarget as HTMLDetailsElement).open) expanded.value.add(id)
  else expanded.value.delete(id)
}
async function probe(restart: boolean): Promise<void> {
  const server = selectedMcpServerDetail.value
  const workspace = currentWorkspaceId.value
  if (!server || !canWrite.value) return
  const signal = probeRead.begin()
  probeFeedback.value = ''
  const result = restart
    ? await extensionsStore.restartMcpServer(server.id, workspace)
    : await extensionsStore.testMcpServer(server.id, workspace)
  if (
    signal.aborted ||
    workspace !== currentWorkspaceId.value ||
    server.id !== selectedMcpServerId.value
  )
    return
  const action = restart ? '重启' : '测试'
  probeFeedback.value = result
    ? `${server.name} · ${action}${result.errorCode ? '失败' : '完成'} · ${runtimeLabel(result.runtimeStatus ?? 'unknown')}`
    : `${server.name} · ${action}失败`
}
function availability(item: SkillOut | McpServerOut): string {
  if (registryError.value) return '列表已过期，请重试读取后再选择。'
  if (!item.enabled) return '全局已停用，本轮不可选。'
  if ('validationStatus' in item && item.validationStatus !== 'valid')
    return '校验失败，修复后才能选择。'
  if (!activeConversationId.value) return '保存会话后可设置会话偏好。'
  if (!selectionReady.value)
    return overridesError.value ? '会话偏好读取失败，请重试。' : '会话偏好尚未就绪。'
  const disabled = 'validationStatus' in item ? disabledSkillIds.value : disabledMcpServerIds.value
  if (disabled.includes(item.id)) return '当前会话已停用，本轮不可选。'
  if ('transport' in item && item.transport === 'stdio' && !currentWorkspaceId.value)
    return '请绑定工作区后再选择工具。'
  return '当前会话允许使用。'
}

function createSkillPayload(): SkillCreateIn {
  return {
    name: skillDraft.value.name.trim(),
    description: skillDraft.value.description.trim(),
    instructions: skillDraft.value.instructions,
    license: skillDraft.value.license.trim() || null,
    compatibility: skillDraft.value.compatibility.trim() || null,
    metadata: skillBase.value?.metadata ?? {},
    allowedTools: splitList(skillDraft.value.allowedTools),
    enabled: skillDraft.value.enabled
  }
}

function createMcpPayload(): McpServerCreateIn {
  const secretNames = splitList(mcpDraft.value.secretNames)
  const secretValues = Object.entries(parseKeyValues(mcpDraft.value.secretValues)).map(
    ([name, value]) => ({ name, value })
  )
  const transport = mcpDraft.value.transport
  return {
    name: mcpDraft.value.name.trim(),
    slug: mcpDraft.value.slug.trim(),
    transport,
    enabled: mcpDraft.value.enabled,
    stdio:
      transport === 'stdio'
        ? {
            command: mcpDraft.value.command.trim(),
            args: splitLines(mcpDraft.value.args),
            env: parseKeyValues(mcpDraft.value.env),
            secretEnvNames: secretNames,
            networkAccess: mcpDraft.value.networkAccess
          }
        : null,
    http:
      transport === 'streamable_http'
        ? {
            url: mcpDraft.value.url.trim(),
            headers: parseKeyValues(mcpDraft.value.headers),
            secretHeaderNames: secretNames
          }
        : null,
    secretValues
  }
}

function safeMcpTarget(server: McpSummary): string {
  if (server.transport === 'stdio') {
    const normalized = (server.stdio?.command ?? '').replace(/\\/g, '/')
    return normalized.split('/').filter(Boolean).at(-1) || '未配置可执行文件'
  }
  try {
    return new URL(server.http?.url ?? '').origin
  } catch {
    return '服务地址不可用'
  }
}

function runtimeLabel(status: McpServerOut['runtimeStatus']): string {
  return {
    unknown: '未知',
    starting: '启动中',
    connected: '已连接',
    degraded: '已降级',
    stopped: '已停止'
  }[status]
}

function isPending(key: string): boolean {
  return pendingActionKeys.value.includes(key)
}

function keyValueLines(text: string): { name: string; value: string; line: number }[] {
  return text.split(/\r\n?|\n/).flatMap((raw, index) => {
    if (!raw.trim()) return []
    const separator = raw.indexOf('=')
    return [
      {
        name: separator > 0 ? raw.slice(0, separator).trim() : '',
        value: raw.slice(separator + 1),
        line: index + 1
      }
    ]
  })
}
function parseKeyValues(value: string): Record<string, string> {
  return Object.fromEntries(keyValueLines(value).map((entry) => [entry.name, entry.value]))
}
function splitLines(value: string): string[] {
  return value.split(/\r\n?|\n/).filter((item) => item.trim())
}

function splitList(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function createEmptySkillDraft(): SkillDraft {
  return {
    name: '',
    description: '',
    instructions: '',
    license: '',
    compatibility: '',
    allowedTools: '',
    enabled: true
  }
}

function createEmptyMcpDraft(): McpDraft {
  return {
    name: '',
    slug: '',
    transport: 'stdio' as McpTransport,
    enabled: false,
    command: '',
    args: '',
    env: '',
    secretNames: '',
    secretValues: '',
    clearSecretNames: '',
    networkAccess: false,
    url: '',
    headers: ''
  }
}
</script>

<template>
  <section ref="root" class="extensions-panel" aria-labelledby="extensions-heading">
    <header class="extensions-toolbar">
      <div>
        <span>全局扩展注册表</span>
        <strong id="extensions-heading">Skills 与 MCP 对所有工作区生效</strong>
      </div>
      <button
        type="button"
        class="icon-button"
        :disabled="isLoading || pendingActionKeys.length > 0"
        aria-label="刷新 Agent 扩展"
        title="刷新 Agent 扩展"
        :aria-busy="isLoading"
        @click="extensionsStore.refreshGlobalRegistry()"
      >
        <RefreshCw :class="{ spinning: showLoading }" :size="16" />
      </button>
    </header>

    <nav class="extension-tabs" role="radiogroup" aria-label="Agent 扩展分类" @keydown="moveChoice">
      <button
        type="button"
        role="radio"
        :aria-checked="activeTab === 'skills'"
        :tabindex="activeTab === 'skills' ? 0 : -1"
        :class="{ active: activeTab === 'skills' }"
        @click="activeTab = 'skills'"
      >
        <FileCode2 :size="15" /> Skills
      </button>
      <button
        type="button"
        role="radio"
        :aria-checked="activeTab === 'mcp'"
        :tabindex="activeTab === 'mcp' ? 0 : -1"
        :class="{ active: activeTab === 'mcp' }"
        @click="activeTab = 'mcp'"
      >
        <Plug :size="15" /> MCP
      </button>
      <button
        type="button"
        role="radio"
        :aria-checked="activeTab === 'builtin'"
        :tabindex="activeTab === 'builtin' ? 0 : -1"
        :class="{ active: activeTab === 'builtin' }"
        @click="activeTab = 'builtin'"
      >
        <Wrench :size="15" /> 内置工具
      </button>
    </nav>

    <div v-if="!businessReady" class="empty-state" role="status">
      <LoaderCircle class="spinning" :size="26" />
      <strong>服务启动中</strong>
      <p>本地服务就绪后会自动读取扩展。</p>
    </div>

    <template v-else>
      <div class="panel-notices">
        <p v-if="registryError && activeTab !== 'builtin'" class="error-banner" role="alert">
          <AlertTriangle :size="15" /> {{ registryError }} 已加载的列表仅供查看。
          <button
            type="button"
            :disabled="isLoading"
            @click="
              extensionsStore.refreshGlobalRegistry(true, activeTab === 'skills' ? 'skill' : 'mcp')
            "
          >
            重试
          </button>
        </p>
        <p v-else-if="!loadError && integrationUnavailable" class="error-banner" role="status">
          <AlertTriangle :size="15" /> 集成未就绪，请等待服务接通后手动重试。
        </p>
        <p v-if="overridesError" class="error-banner" role="alert">
          <AlertTriangle :size="15" /> {{ overridesError }}
          <button
            v-if="activeConversationId"
            type="button"
            @click="extensionsStore.activateConversationOverrides(activeConversationId, true, true)"
          >
            重试
          </button>
        </p>

        <div v-if="activeTab !== 'builtin'" class="registry-filter">
          <input
            v-model="keyword"
            type="search"
            placeholder="按名称筛选已加载项"
            aria-label="按名称筛选已加载项"
          />
          <select v-model="filter" aria-label="筛选扩展状态">
            <option value="all">全部状态</option>
            <option value="enabled">已启用</option>
            <option value="disabled">已停用</option>
            <option value="issue">{{ activeTab === 'skills' ? '校验失败' : '已降级' }}</option>
          </select>
          <span role="status"
            >已加载 {{ activeTab === 'skills' ? skills.length : mcpServers.length }} 项{{
              filtering ? '，匹配 ' + filtered.length + ' 项' : ''
            }}</span
          >
          <button v-if="filtering" type="button" @click="resetFilter">重置</button>
        </div>
      </div>
      <div v-if="activeTab === 'skills'" class="management-layout">
        <aside
          class="resource-list"
          :aria-busy="isLoading"
          aria-label="Skills 列表"
          @keydown="moveChoice"
        >
          <header>
            <strong>Skills</strong>
            <div>
              <button
                type="button"
                class="icon-button"
                :disabled="!canWrite"
                aria-label="新建 Skill"
                title="新建 Skill"
                @click="openCreateSkill"
              >
                <Plus :size="15" />
              </button>
              <button
                type="button"
                class="icon-button"
                :disabled="!canWrite || isPending('skill:import-local')"
                aria-label="从本地导入 Skill"
                title="从本地导入 SKILL.md 或 Skill 文件夹"
                @click="openImport"
              >
                <LoaderCircle v-if="isPending('skill:import-local')" class="spinning" :size="15" />
                <FileCode2 v-else :size="15" />
              </button>
            </div>
          </header>
          <p v-if="showLoading && !skills.length" class="inline-state" role="status">
            <LoaderCircle class="spinning" :size="15" />读取中
          </p>
          <p v-else-if="!isLoading && !skills.length && !registryError" class="inline-state">
            全局注册表还没有 Skills。
          </p>
          <p v-else-if="filtering && !filteredSkills.length" class="inline-state">
            已加载项中没有匹配结果。
          </p>
          <div
            v-for="skill in filteredSkills"
            :key="skill.id"
            class="resource-row"
            :class="{ active: selectedSkillId === skill.id }"
          >
            <button
              type="button"
              class="resource-row-main"
              :disabled="Boolean(registryError)"
              :aria-pressed="selectedSkillId === skill.id"
              :tabindex="rowTabStop === skill.id ? 0 : -1"
              @click="extensionsStore.selectSkill(skill.id)"
            >
              <span>
                <strong :title="skill.name">{{ skill.name }}</strong>
                <small>{{
                  skill.validationStatus === 'invalid' ? '校验失败' : '全局 Skill'
                }}</small>
              </span>
              <AlertTriangle v-if="skill.validationStatus === 'invalid'" :size="14" />
              <CheckCircle2
                v-else-if="selectedSkillId === skill.id"
                :size="14"
                aria-hidden="true"
              />
              <ChevronRight v-else :size="14" />
            </button>
            <label class="row-switch" :title="skill.enabled ? '停用 Skill' : '启用 Skill'">
              <input
                type="checkbox"
                :checked="skill.enabled"
                :tabindex="rowTabStop === skill.id ? 0 : -1"
                :disabled="!canWrite || (skill.validationStatus === 'invalid' && !skill.enabled)"
                :aria-label="`${skill.enabled ? '停用' : '启用'} Skill ${skill.name}`"
                @change="toggleGlobalSkillEnabled($event, skill)"
              />
            </label>
          </div>
          <p v-if="skillPageError" class="detail-error" role="alert">{{ skillPageError }}</p>
          <button
            v-if="skillNextCursor && !registryError"
            type="button"
            class="load-more"
            :disabled="isLoading || isLoadingMoreSkills"
            @click="extensionsStore.loadMoreSkills"
          >
            {{ isLoadingMoreSkills ? '读取中...' : '加载更多' }}
          </button>
        </aside>

        <main class="resource-detail" :aria-busy="isLoadingSkillDetail">
          <p v-if="skillError && !extensionDialogOpen" class="detail-error" role="alert">
            {{ skillError }}
            <button
              v-if="selectedSkillId"
              type="button"
              :disabled="isLoadingSkillDetail || Boolean(registryError)"
              @click="extensionsStore.selectSkill(selectedSkillId)"
            >
              重读详情
            </button>
          </p>
          <p v-if="isLoadingSkillDetail && !selectedSkillDetail" class="inline-state" role="status">
            <LoaderCircle v-if="showSkillDetail" class="spinning" :size="15" />{{
              skills.find((item) => item.id === selectedSkillId)?.name
            }}
          </p>
          <div v-else-if="selectedSkillDetail" class="detail-content">
            <header>
              <div>
                <h3 :title="selectedSkillDetail.name">{{ selectedSkillDetail.name }}</h3>
                <p>{{ selectedSkillDetail.description || '暂无描述' }}</p>
              </div>
              <label class="switch-label">
                <input
                  type="checkbox"
                  :checked="selectedSkillDetail.enabled"
                  :disabled="
                    !canWrite ||
                    isLoadingSkillDetail ||
                    (selectedSkillDetail.validationStatus === 'invalid' &&
                      !selectedSkillDetail.enabled)
                  "
                  @change="toggleGlobalSkillEnabled($event, selectedSkillDetail)"
                />
                全局启用
              </label>
              <label
                class="switch-label"
                :title="overridesKnown ? '仅影响当前会话' : '正在读取会话设置'"
              >
                <input
                  type="checkbox"
                  :checked="overridesKnown && !disabledSkillIds.includes(selectedSkillDetail.id)"
                  aria-describedby="skill-availability"
                  :disabled="!selectionReady || !canWrite"
                  @change="toggleConversationSkill($event, selectedSkillDetail.id)"
                />
                会话允许
              </label>
            </header>
            <p id="skill-availability" class="availability">
              {{ availability(selectedSkillDetail) }}
            </p>
            <dl class="detail-grid">
              <div>
                <dt>版本</dt>
                <dd>{{ selectedSkillDetail.version || '未声明' }}</dd>
              </div>
              <div>
                <dt>来源</dt>
                <dd>全局注册表</dd>
              </div>
              <div>
                <dt>License</dt>
                <dd>{{ selectedSkillDetail.license || '未声明' }}</dd>
              </div>
              <div>
                <dt>兼容性</dt>
                <dd>{{ selectedSkillDetail.compatibility || '未声明' }}</dd>
              </div>
              <div>
                <dt>资源</dt>
                <dd>{{ selectedSkillDetail.resourceCount }}</dd>
              </div>
              <div>
                <dt>大小</dt>
                <dd>{{ selectedSkillDetail.totalBytes }} B</dd>
              </div>
            </dl>
            <section class="detail-section">
              <h4>允许工具</h4>
              <p>{{ selectedSkillDetail.allowedTools.join('、') || '未限制' }}</p>
            </section>
            <section class="detail-section">
              <h4>说明预览</h4>
              <pre>{{ selectedSkillDetail.instructions || '暂无说明正文' }}</pre>
            </section>
            <section class="detail-section">
              <h4>资源列表</h4>
              <p v-if="skillResourceError" class="detail-error" role="alert">
                {{ skillResourceError }}
                <button type="button" @click="extensionsStore.retrySkillResources()">重试</button>
              </p>
              <p v-else-if="showResources" class="inline-state">
                <LoaderCircle class="spinning" :size="14" />读取资源
              </p>
              <p
                v-else-if="!isLoadingSkillResources && !selectedSkillResources.length"
                class="inline-state"
              >
                当前 Skill 没有附加资源。
              </p>
              <ul v-if="selectedSkillResources.length" class="resource-metadata-list">
                <li v-for="resource in selectedSkillResources" :key="resource.relativePath">
                  <button
                    type="button"
                    :title="resource.relativePath"
                    :disabled="Boolean(registryError) || isLoadingSkillDetail"
                    :aria-pressed="previewPath === resource.relativePath"
                    @click="extensionsStore.readSkillResource(resource.relativePath)"
                  >
                    <span>{{ resource.relativePath }}</span>
                    <small
                      >{{ resource.binary ? '二进制' : resource.mediaType || '文本' }} ·
                      {{ resource.size }} B</small
                    >
                  </button>
                </li>
              </ul>
              <button
                v-if="skillResourceNextCursor && !skillResourceError"
                type="button"
                class="load-more"
                :disabled="isLoadingSkillResources"
                @click="extensionsStore.loadMoreSkillResources"
              >
                {{ isLoadingSkillResources ? '读取中...' : '加载更多资源' }}
              </button>
              <p v-if="previewError" class="detail-error" role="alert">
                {{ previewError }}
                <button type="button" @click="extensionsStore.readSkillResource(previewPath)">
                  重试
                </button>
              </p>
              <div v-else-if="showPreview" class="inline-state">
                <LoaderCircle class="spinning" :size="14" />读取资源内容
              </div>
              <div v-else-if="selectedSkillResource" class="resource-preview">
                <strong :title="selectedSkillResource.relativePath">{{
                  selectedSkillResource.relativePath
                }}</strong>
                <p v-if="selectedSkillResource.binary">二进制资源仅显示文件信息。</p>
                <pre v-else>{{ selectedSkillResource.content ?? '空文本资源' }}</pre>
              </div>
            </section>
            <div class="detail-actions">
              <button
                type="button"
                :disabled="!canWrite || isLoadingSkillDetail"
                @click="openEditSkill"
              >
                编辑
              </button>
              <button
                type="button"
                :disabled="!canWrite || isLoadingSkillDetail"
                @click="validateSelectedSkill"
              >
                验证
              </button>
              <button
                type="button"
                class="danger"
                :disabled="!canWrite || isLoadingSkillDetail"
                @click="
                  deleteTarget = {
                    kind: 'skill',
                    id: selectedSkillDetail.id,
                    name: selectedSkillDetail.name,
                    revision: selectedSkillDetail.revision
                  }
                "
              >
                <Trash2 :size="14" /> 删除
              </button>
            </div>
          </div>
          <div v-else class="empty-state compact">
            <FileCode2 :size="24" />
            <p>选择一个 Skill 查看详情。</p>
          </div>
        </main>
      </div>

      <div v-else-if="activeTab === 'mcp'" class="management-layout">
        <aside
          class="resource-list"
          :aria-busy="isLoading"
          aria-label="MCP 服务列表"
          @keydown="moveChoice"
        >
          <header>
            <strong>MCP 服务</strong>
            <button
              type="button"
              class="icon-button"
              :disabled="!canWrite"
              aria-label="添加 MCP 服务"
              title="添加 MCP 服务"
              @click="openCreateMcp"
            >
              <Plus :size="15" />
            </button>
          </header>
          <p v-if="showLoading && !mcpServers.length" class="inline-state" role="status">
            <LoaderCircle class="spinning" :size="15" />读取中
          </p>
          <p v-else-if="!isLoading && !mcpServers.length && !registryError" class="inline-state">
            全局注册表还没有 MCP 服务。
          </p>
          <p v-else-if="filtering && !filteredServers.length" class="inline-state">
            已加载项中没有匹配结果。
          </p>
          <div
            v-for="server in filteredServers"
            :key="server.id"
            class="resource-row"
            :class="{ active: selectedMcpServerId === server.id }"
          >
            <button
              type="button"
              class="resource-row-main"
              :disabled="Boolean(registryError)"
              :aria-pressed="selectedMcpServerId === server.id"
              :tabindex="rowTabStop === server.id ? 0 : -1"
              @click="extensionsStore.selectMcpServer(server.id)"
            >
              <span>
                <strong :title="server.name">{{ server.name }}</strong>
                <small :title="safeMcpTarget(server)"
                  >{{ server.transport === 'stdio' ? 'stdio' : 'Streamable HTTP' }} ·
                  {{ safeMcpTarget(server) }}</small
                >
                <small
                  >{{ runtimeLabel(server.runtimeStatus) }} · {{ server.toolCount }} 工具 ·
                  {{ server.resourceCount }} 资源 · {{ server.promptCount }} 提示</small
                >
              </span>
              <CheckCircle2
                v-if="selectedMcpServerId === server.id"
                :size="14"
                aria-hidden="true"
              />
              <ChevronRight v-else :size="14" />
            </button>
            <label class="row-switch" :title="server.enabled ? '停用 MCP 服务' : '启用 MCP 服务'">
              <input
                type="checkbox"
                :checked="server.enabled"
                :tabindex="rowTabStop === server.id ? 0 : -1"
                :disabled="!canWrite"
                :aria-label="`${server.enabled ? '停用' : '启用'} MCP 服务 ${server.name}`"
                @change="toggleGlobalMcpEnabled($event, server)"
              />
            </label>
          </div>
          <p v-if="mcpPageError" class="detail-error" role="alert">{{ mcpPageError }}</p>
          <button
            v-if="mcpNextCursor && !registryError"
            type="button"
            class="load-more"
            :disabled="isLoading || isLoadingMoreMcp"
            @click="extensionsStore.loadMoreMcpServers"
          >
            {{ isLoadingMoreMcp ? '读取中...' : '加载更多' }}
          </button>
        </aside>

        <main class="resource-detail" :aria-busy="isLoadingMcpDetail">
          <p v-if="mcpError && !extensionDialogOpen" class="detail-error" role="alert">
            {{ mcpError }}
            <button
              v-if="selectedMcpServerId"
              type="button"
              :disabled="isLoadingMcpDetail || Boolean(registryError)"
              @click="extensionsStore.selectMcpServer(selectedMcpServerId)"
            >
              重读详情
            </button>
          </p>
          <p
            v-if="isLoadingMcpDetail && !selectedMcpServerDetail"
            class="inline-state"
            role="status"
          >
            <LoaderCircle v-if="showMcpDetail" class="spinning" :size="15" />{{
              mcpServers.find((item) => item.id === selectedMcpServerId)?.name
            }}
          </p>
          <div v-else-if="selectedMcpServerDetail" class="detail-content">
            <header>
              <div>
                <h3 :title="selectedMcpServerDetail.name">{{ selectedMcpServerDetail.name }}</h3>
                <p>{{ safeMcpTarget(selectedMcpServerDetail) }}</p>
              </div>
              <label class="switch-label"
                ><input
                  type="checkbox"
                  :checked="selectedMcpServerDetail.enabled"
                  :disabled="!canWrite || isLoadingMcpDetail"
                  @change="toggleGlobalMcpEnabled($event, selectedMcpServerDetail)"
                />全局启用</label
              >
              <label
                class="switch-label"
                :title="overridesKnown ? '仅影响当前会话' : '正在读取会话设置'"
              >
                <input
                  type="checkbox"
                  :checked="
                    overridesKnown && !disabledMcpServerIds.includes(selectedMcpServerDetail.id)
                  "
                  aria-describedby="mcp-availability"
                  :disabled="!selectionReady || !canWrite"
                  @change="toggleConversationMcp($event, selectedMcpServerDetail.id)"
                />
                会话允许
              </label>
            </header>
            <p id="mcp-availability" class="availability">
              {{ availability(selectedMcpServerDetail) }}
            </p>
            <dl class="detail-grid">
              <div>
                <dt>传输方式</dt>
                <dd>
                  {{ selectedMcpServerDetail.transport === 'stdio' ? 'stdio' : 'Streamable HTTP' }}
                </dd>
              </div>
              <div>
                <dt>运行状态</dt>
                <dd>{{ runtimeLabel(selectedMcpServerDetail.runtimeStatus) }}</dd>
              </div>
              <div>
                <dt>协议</dt>
                <dd>{{ selectedMcpServerDetail.negotiatedProtocolVersion || '尚未协商' }}</dd>
              </div>
              <div>
                <dt>能力</dt>
                <dd>
                  {{ selectedMcpServerDetail.toolCount }} 工具 ·
                  {{ selectedMcpServerDetail.resourceCount }} 资源 ·
                  {{ selectedMcpServerDetail.promptCount }} 提示
                </dd>
              </div>
            </dl>
            <section class="detail-section">
              <h4>密钥状态</h4>
              <p v-if="!selectedMcpServerDetail.secretStates.length">未声明密钥。</p>
              <ul v-else>
                <li v-for="secret in selectedMcpServerDetail.secretStates" :key="secret.name">
                  <span>{{ secret.name }}</span
                  ><strong>{{ secret.configured ? '已配置' : '未配置' }}</strong>
                </li>
              </ul>
            </section>
            <section class="detail-section">
              <div
                class="capability-tabs"
                role="radiogroup"
                aria-label="能力分类"
                @keydown="moveChoice"
              >
                <button
                  v-for="(label, type) in capabilityLabels"
                  :key="type"
                  type="button"
                  role="radio"
                  :aria-checked="capabilityType === type"
                  :tabindex="capabilityType === type ? 0 : -1"
                  :class="{ active: capabilityType === type }"
                  @click="loadCapabilities(type)"
                >
                  {{ label }}
                </button>
              </div>
              <p v-if="runtimeNote" id="runtime-note" class="service-note" role="status">
                {{ runtimeNote }}
              </p>
              <template v-else>
                <p v-if="capability?.error" class="detail-error" role="alert">
                  {{ capabilityLabels[capabilityType] }}读取失败。{{ capability.error }}
                  <button type="button" @click="loadCapabilities(capabilityType, 'retry')">
                    重试
                  </button>
                </p>
                <p v-else class="inline-state" role="status" :aria-busy="capability?.loading">
                  <LoaderCircle v-if="showCapabilities" class="spinning" :size="15" />
                  {{ capabilityLabels[capabilityType]
                  }}{{
                    showCapabilities
                      ? '读取中'
                      : capability?.readAt
                        ? (capability.nextCursor ? '已加载 ' : '共 ') +
                          capability.items.length +
                          ' 项'
                        : '尚未读取'
                  }}
                  <button
                    type="button"
                    :disabled="capability?.loading || !canWrite"
                    @click="loadCapabilities(capabilityType, 'refresh')"
                  >
                    {{ capability?.readAt ? '刷新' : '读取' }}
                  </button>
                  <small v-if="capability?.readAt"
                    >更新于 {{ new Date(capability.readAt).toLocaleTimeString('zh-CN') }}</small
                  >
                </p>
                <details
                  v-for="item in capability?.items"
                  :key="capabilityScope + item.id"
                  v-memo="[capabilityScope, item, expanded.has(item.id)]"
                  class="capability-item"
                  @toggle="toggleSchema($event, item.id)"
                >
                  <summary>{{ item.name }}</summary>
                  <template v-if="expanded.has(item.id)">
                    <p>{{ item.description || '暂无描述' }}</p>
                    <pre v-if="item.inputSchema">{{
                      JSON.stringify(item.inputSchema, null, 2)
                    }}</pre>
                  </template>
                </details>
                <button
                  v-if="capability?.nextCursor && !capability.error"
                  type="button"
                  class="load-more"
                  :disabled="capability.loading"
                  @click="
                    extensionsStore.loadMoreMcpCapabilities(
                      selectedMcpServerId,
                      capabilityType,
                      currentWorkspaceId
                    )
                  "
                >
                  加载更多能力
                </button>
              </template>
            </section>
            <p v-if="probeFeedback" class="availability" role="status">{{ probeFeedback }}</p>
            <div class="detail-actions">
              <button
                type="button"
                :disabled="!canWrite || isLoadingMcpDetail"
                @click="openEditMcp"
              >
                编辑
              </button>
              <button
                type="button"
                :disabled="
                  !canWrite ||
                  !canUseAi ||
                  (selectedMcpServerDetail.transport === 'stdio' && !currentWorkspaceId)
                "
                :aria-describedby="runtimeNote ? 'runtime-note' : undefined"
                @click="probe(false)"
              >
                <ShieldCheck :size="14" />
                {{ isPending(`mcp:test:${selectedMcpServerId}`) ? '测试中' : '测试' }}
              </button>
              <button
                type="button"
                :disabled="!canWrite || Boolean(runtimeNote)"
                :aria-describedby="runtimeNote ? 'runtime-note' : undefined"
                @click="probe(true)"
              >
                <RotateCw :size="14" />
                {{ isPending(`mcp:restart:${selectedMcpServerId}`) ? '重启中' : '重启' }}
              </button>
              <button
                type="button"
                class="danger"
                :disabled="!canWrite || isLoadingMcpDetail"
                @click="
                  deleteTarget = {
                    kind: 'mcp',
                    id: selectedMcpServerDetail.id,
                    name: selectedMcpServerDetail.name,
                    revision: selectedMcpServerDetail.configRevision
                  }
                "
              >
                <Trash2 :size="14" /> 删除
              </button>
            </div>
          </div>
          <div v-else class="empty-state compact">
            <Server :size="24" />
            <p>选择一个 MCP 服务查看详情。</p>
          </div>
        </main>
      </div>

      <div v-else class="builtin-list">
        <header>
          <Wrench :size="18" />
          <div>
            <strong>内置工具清单</strong>
            <p>内置工具继续遵守工作区边界、审批、权限规则与审计。</p>
          </div>
        </header>
        <article v-for="tool in builtinTools" :key="tool.code">
          <Code2 :size="17" />
          <div>
            <strong>{{ tool.name }}</strong
            ><code>{{ tool.code }}</code>
            <p>{{ tool.description }}</p>
          </div>
        </article>
      </div>
    </template>

    <Teleport to="body">
      <div v-if="skillEditorMode && !discarding && !enableMcpTarget" class="dialog-backdrop">
        <form
          ref="extensionDialogRef"
          role="dialog"
          aria-modal="true"
          class="editor-dialog"
          novalidate
          autocomplete="off"
          aria-labelledby="skill-editor-title"
          :aria-busy="saving"
          @keydown.stop
          @input="dirty = true"
          @submit.prevent="saveSkill(false)"
        >
          <fieldset :disabled="saving">
            <header>
              <div>
                <h3 id="skill-editor-title">
                  {{ skillEditorMode === 'create' ? '新建 Skill' : '编辑 Skill' }}
                </h3>
                <p>
                  保存后对所有工作区生效。{{
                    skillBase ? '当前编辑版本 ' + skillBase.revision : ''
                  }}
                </p>
              </div>
              <button
                type="button"
                class="icon-button"
                aria-label="关闭"
                @click="closeExtensionDialog"
              >
                <X :size="16" />
              </button>
            </header>
            <div class="form-grid">
              <label
                ><span>名称</span>
                <input
                  v-model="skillDraft.name"
                  required
                  data-initial-focus
                  v-bind="fieldProps('name')"
                />
                <FieldError field="name" />
              </label>
              <label
                ><span>描述</span>
                <input
                  v-model="skillDraft.description"
                  required
                  v-bind="fieldProps('description')"
                />
                <FieldError field="description" />
              </label>
              <label><span>许可</span><input v-model="skillDraft.license" /></label>
              <label
                ><span>兼容性</span>
                <input v-model="skillDraft.compatibility" v-bind="fieldProps('compatibility')" />
                <FieldError field="compatibility" />
              </label>
            </div>
            <label
              ><span>允许工具（逗号分隔）</span><input v-model="skillDraft.allowedTools"
            /></label>
            <label
              ><span>Skill 说明</span>
              <textarea
                v-model="skillDraft.instructions"
                rows="10"
                required
                v-bind="fieldProps('instructions')"
              />
              <FieldError field="instructions" />
            </label>
            <label class="switch-label"
              ><input v-model="skillDraft.enabled" type="checkbox" />保存后启用</label
            >
            <p v-if="editorNotice" class="detail-error" role="alert">
              {{ editorNotice }}
              <button
                v-if="registryError && !sourceChanged"
                type="button"
                :disabled="isLoading"
                @click="extensionsStore.refreshGlobalRegistry(true, 'skill')"
              >
                重读列表
              </button>
            </p>
            <p v-if="editorError" class="detail-error" role="alert">{{ editorError }}</p>
            <section v-if="comparing" class="detail-section">
              <h4>与草稿不同的已保存字段（版本 {{ selectedSkillDetail?.revision }}）</h4>
              <p v-if="!differences.length">当前可编辑字段相同。</p>
              <div v-for="change in differences" :key="change.label">
                <strong>{{ change.label }}</strong>
                <pre>{{ change.value }}</pre>
              </div>
            </section>
            <p v-if="skillChanged" class="service-note">
              另存为时请更改名称。新 Skill 只包含表单内容和元数据，不复制资源文件。
            </p>
            <footer>
              <button type="button" @click="closeExtensionDialog">取消</button>
              <button
                v-if="skillChanged"
                type="button"
                :disabled="blocked"
                @click="reloadEditor(true)"
              >
                查看差异
              </button>
              <button
                v-if="skillChanged"
                type="button"
                :disabled="blocked"
                @click="reloadEditor(false)"
              >
                重新加载版本
              </button>
              <button
                v-if="skillChanged"
                type="button"
                :disabled="blocked || skillDraft.name.trim() === skillBase?.name"
                @click="saveSkill(true)"
              >
                另存为
              </button>
              <button type="submit" class="primary" :disabled="blocked || Boolean(skillChanged)">
                {{ saving ? '处理中' : '保存' }}
              </button>
            </footer>
          </fieldset>
        </form>
      </div>

      <div v-if="mcpEditorMode && !discarding && !enableMcpTarget" class="dialog-backdrop">
        <form
          ref="extensionDialogRef"
          role="dialog"
          aria-modal="true"
          class="editor-dialog"
          novalidate
          autocomplete="off"
          aria-labelledby="mcp-editor-title"
          :aria-busy="saving"
          @keydown.stop
          @input="dirty = true"
          @submit.prevent="saveMcp(false)"
        >
          <fieldset :disabled="saving">
            <header>
              <div>
                <h3 id="mcp-editor-title">
                  {{ mcpEditorMode === 'create' ? '添加 MCP 服务' : '编辑 MCP 服务' }}
                </h3>
                <p>密钥值仅用于本次保存，切换传输方式会清除待写入的密钥值与清除列表。</p>
              </div>
              <button
                type="button"
                class="icon-button"
                aria-label="关闭"
                @click="closeExtensionDialog"
              >
                <X :size="16" />
              </button>
            </header>
            <div
              class="transport-tabs"
              role="radiogroup"
              aria-label="传输方式"
              @keydown="moveChoice"
            >
              <button
                v-for="type in ['stdio', 'streamable_http'] as const"
                :key="type"
                type="button"
                role="radio"
                :aria-checked="mcpDraft.transport === type"
                :tabindex="mcpDraft.transport === type ? 0 : -1"
                :class="{ active: mcpDraft.transport === type }"
                @click="changeMcpTransport(type)"
              >
                <CircleStop v-if="type === 'stdio'" :size="14" /><Globe2 v-else :size="14" />{{
                  type === 'stdio' ? 'stdio' : 'Streamable HTTP'
                }}
              </button>
            </div>
            <div class="form-grid">
              <label
                ><span>名称</span>
                <input
                  v-model="mcpDraft.name"
                  required
                  data-initial-focus
                  v-bind="fieldProps('name')"
                  @input="markMcpDirty('name')"
                />
                <FieldError field="name" />
              </label>
              <label
                ><span>标识（Slug）</span>
                <input
                  v-model="mcpDraft.slug"
                  required
                  v-bind="fieldProps('slug')"
                  @input="markMcpDirty('slug')"
                />
                <FieldError field="slug" />
              </label>
            </div>
            <p v-if="mcpBase" class="service-note">
              版本
              {{
                mcpBase.configRevision
              }}。运行配置留空且未修改时保持原值。修改后需完整填写本组字段。只改名称或替换已有密钥时，可保留运行配置。
            </p>
            <template v-if="mcpDraft.transport === 'stdio'">
              <label
                ><span>可执行文件</span>
                <input
                  v-model="mcpDraft.command"
                  :required="runtimeChanged"
                  v-bind="fieldProps('command')"
                  @input="markMcpDirty('command')"
                />
                <FieldError field="command" />
              </label>
              <label
                ><span>参数（每行一项）</span>
                <textarea
                  v-model="mcpDraft.args"
                  rows="3"
                  v-bind="fieldProps('args')"
                  @input="markMcpDirty('args')"
                />
                <FieldError field="args" />
              </label>
              <label
                ><span>非保密环境变量（每行 NAME=value）</span>
                <textarea
                  v-model="mcpDraft.env"
                  rows="3"
                  v-bind="fieldProps('env')"
                  @input="markMcpDirty('env')"
                />
                <FieldError field="env" />
              </label>
              <label class="switch-label"
                ><input
                  v-model="mcpDraft.networkAccess"
                  type="checkbox"
                  @change="markMcpDirty('networkAccess')"
                />允许网络访问（仍受沙箱与审批限制）</label
              >
            </template>
            <template v-else>
              <label
                ><span>HTTPS 或本机回环地址</span>
                <input
                  v-model="mcpDraft.url"
                  type="url"
                  :required="runtimeChanged"
                  v-bind="fieldProps('url')"
                  @input="markMcpDirty('url')"
                />
                <FieldError field="url" />
              </label>
              <label
                ><span>非保密请求头（每行 NAME=value）</span>
                <textarea
                  v-model="mcpDraft.headers"
                  rows="3"
                  v-bind="fieldProps('headers')"
                  @input="markMcpDirty('headers')"
                />
                <FieldError field="headers" />
              </label>
            </template>
            <label v-if="mcpBase && runtimeChanged" class="switch-label"
              ><input v-model="replaceRuntime" type="checkbox" />确认替换整组配置，留空的{{
                mcpDraft.transport === 'stdio' ? '参数和环境变量' : '请求头'
              }}将清空</label
            >
            <label
              ><span>密钥名称（逗号分隔）</span>
              <input
                v-model="mcpDraft.secretNames"
                autocomplete="off"
                v-bind="fieldProps('secretNames')"
                @input="markMcpDirty('secretNames')"
              />
              <FieldError field="secretNames" />
            </label>
            <label
              ><span>本次写入的密钥（每行 NAME=value）</span>
              <textarea
                v-model="mcpDraft.secretValues"
                rows="3"
                class="secret-input"
                autocomplete="off"
                spellcheck="false"
                v-bind="fieldProps('secretValues')"
                @input="markMcpDirty('secretValues')"
              />
              <FieldError field="secretValues" />
            </label>
            <label v-if="mcpBase"
              ><span>清除密钥（名称逗号分隔，留空保留）</span>
              <input
                v-model="mcpDraft.clearSecretNames"
                autocomplete="off"
                v-bind="fieldProps('clearSecretNames')"
                @input="markMcpDirty('clearSecretNames')"
              />
              <FieldError field="clearSecretNames" />
            </label>
            <label class="switch-label"
              ><input
                v-model="mcpDraft.enabled"
                type="checkbox"
                @change="markMcpDirty('enabled')"
              />保存后启用</label
            >
            <p v-if="editorNotice" class="detail-error" role="alert">
              {{ editorNotice }}
              <button
                v-if="registryError && !sourceChanged"
                type="button"
                :disabled="isLoading"
                @click="extensionsStore.refreshGlobalRegistry(true, 'mcp')"
              >
                重读列表
              </button>
            </p>
            <p v-if="editorError" class="detail-error" role="alert">{{ editorError }}</p>

            <footer>
              <button type="button" @click="closeExtensionDialog">取消</button>

              <button
                v-if="mcpChanged"
                type="button"
                :disabled="blocked"
                @click="reloadEditor(false)"
              >
                重新加载版本
              </button>

              <button
                type="submit"
                class="primary"
                :disabled="
                  blocked ||
                  Boolean(mcpChanged) ||
                  (mcpEditorMode === 'edit' && !mcpDirtyFields.length)
                "
              >
                {{ saving ? '处理中' : '保存' }}
              </button>
            </footer>
          </fieldset>
        </form>
      </div>

      <div v-if="discarding" class="dialog-backdrop">
        <section
          ref="extensionDialogRef"
          role="dialog"
          aria-modal="true"
          class="confirm-dialog"
          aria-labelledby="discard-title"
          @keydown.stop
        >
          <h3 id="discard-title">放弃未保存的修改？</h3>
          <footer>
            <button type="button" data-initial-focus @click="discarding = false">继续编辑</button>
            <button type="button" class="danger" @click="finishEditor">放弃修改</button>
          </footer>
        </section>
      </div>

      <div v-if="importing" class="dialog-backdrop">
        <section
          ref="extensionDialogRef"
          role="dialog"
          aria-modal="true"
          class="confirm-dialog"
          aria-labelledby="extension-import-title"
          @keydown.stop
        >
          <h3 id="extension-import-title">导入本地 Skill</h3>
          <p>将导入全局注册表，默认仅保存。启用后所有工作区都可以使用。</p>
          <label class="switch-label"
            ><input v-model="importEnabled" type="checkbox" :disabled="saving" />导入后启用</label
          >
          <p v-if="confirmationError || editorNotice" class="detail-error" role="alert">
            {{ confirmationError || editorNotice }}
          </p>
          <footer>
            <button
              type="button"
              :disabled="saving"
              data-initial-focus
              @click="closeExtensionDialog"
            >
              取消
            </button>
            <button type="button" class="primary" :disabled="blocked" @click="importSkillFromLocal">
              选择本地包
            </button>
          </footer>
        </section>
      </div>
      <div v-if="deleteTarget" class="dialog-backdrop">
        <section
          ref="extensionDialogRef"
          role="dialog"
          aria-modal="true"
          class="confirm-dialog"
          aria-labelledby="extension-delete-title"
          @keydown.stop
        >
          <h3 id="extension-delete-title">
            删除{{ deleteTarget.kind === 'skill' ? ' Skill' : ' MCP 服务' }}？
          </h3>
          <p>“{{ deleteTarget.name }}”将从所有工作区的后续运行中移除，此操作无法撤销。</p>
          <p v-if="confirmationError || editorNotice" class="detail-error" role="alert">
            {{ confirmationError || editorNotice }}
          </p>
          <footer>
            <button
              type="button"
              :disabled="saving"
              data-initial-focus
              @click="closeExtensionDialog"
            >
              取消
            </button>
            <button type="button" class="danger" :disabled="blocked" @click="confirmDelete">
              确认删除
            </button>
          </footer>
        </section>
      </div>
      <div v-if="enableSummary" class="dialog-backdrop">
        <section
          ref="extensionDialogRef"
          role="dialog"
          aria-modal="true"
          class="confirm-dialog"
          aria-labelledby="enable-mcp-title"
          @keydown.stop
        >
          <h3 id="enable-mcp-title">启用 MCP 服务？</h3>
          <p>服务“{{ enableSummary.name }}”将在所有工作区启用。运行时仍受审批、权限和沙箱限制。</p>
          <p v-if="enableSummary.stdio">本地服务在当前会话绑定的工作区中运行。</p>
          <dl class="confirm-facts">
            <div>
              <dt>目标</dt>
              <dd>{{ safeMcpTarget(enableSummary) }}</dd>
            </div>
            <div v-if="enableSummary.stdio">
              <dt>参数</dt>
              <dd>{{ enableSummary.stdio.args.length }} 项</dd>
            </div>
            <div v-if="enableSummary.stdio">
              <dt>网络</dt>
              <dd>{{ enableSummary.stdio.networkAccess ? '允许（受策略限制）' : '不允许' }}</dd>
            </div>
          </dl>
          <p v-if="confirmationError || editorNotice" class="detail-error" role="alert">
            {{ confirmationError || editorNotice }}
          </p>
          <footer>
            <button
              type="button"
              :disabled="saving"
              data-initial-focus
              @click="closeExtensionDialog"
            >
              取消
            </button>
            <button type="button" class="primary" :disabled="blocked" @click="confirmEnableMcp">
              确认启用
            </button>
          </footer>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.extensions-panel {
  display: grid;
  height: calc(100dvh - 100px);
  min-height: 430px;
  container: extensions / inline-size;
  grid-template-rows: auto auto auto minmax(0, 1fr);
  color: var(--ui-text);
}
.extensions-toolbar,
.resource-list header,
.detail-content > header,
.builtin-list > header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.extensions-toolbar {
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  padding: 14px 20px;
}
.extensions-toolbar div {
  min-width: 0;
  display: grid;
  gap: 3px;
}
.extensions-toolbar span {
  color: var(--ui-subtle);
  font-size: 11px;
}
.extensions-toolbar strong {
  overflow: hidden;
  color: var(--ui-accent);
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.extension-tabs,
.transport-tabs,
.capability-tabs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  padding: 10px 20px;
}
.extension-tabs {
  min-width: 0;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
}
.extension-tabs button,
.transport-tabs button,
.capability-tabs button {
  display: inline-flex;
  min-width: 0;
  min-height: 34px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--ui-subtle);
  cursor: pointer;
}
.extension-tabs button.active,
.transport-tabs button.active,
.capability-tabs button.active {
  border-color: rgba(var(--ui-accent-rgb), 0.28);
  background: rgba(var(--ui-accent-rgb), 0.11);
  color: var(--ui-accent);
}
.management-layout {
  display: grid;
  min-height: 0;
  grid-template-columns: minmax(228px, 0.4fr) minmax(0, 1fr);
  overflow: hidden;
}
.resource-list {
  position: relative;
  min-width: 0;
  overflow: auto;
  border-right: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  padding: 12px;
}
.resource-list header {
  padding: 4px 4px 10px;
}
.resource-list header div {
  display: flex;
  gap: 5px;
}
.resource-row {
  display: grid;
  width: 100%;
  min-width: 0;
  min-height: 54px;
  grid-template-columns: minmax(0, 1fr) 44px;
  align-items: center;
  gap: 8px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--ui-text);
  padding: 3px 5px 3px 8px;
  text-align: left;
}
.resource-row:hover {
  background: rgba(var(--ui-accent-rgb), 0.045);
}
.resource-row.active,
.resource-metadata-list button[aria-pressed='true'] {
  box-shadow: inset 3px 0 var(--ui-accent);
  border-color: rgba(var(--ui-accent-rgb), 0.24);
  background: rgba(var(--ui-accent-rgb), 0.09);
}
.resource-row-main {
  display: grid;
  min-width: 0;
  min-height: 46px;
  grid-template-columns: minmax(0, 1fr) 16px;
  align-items: center;
  gap: 7px;
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  padding: 4px 0;
  text-align: left;
}
.row-switch {
  display: grid;
  width: 44px;
  height: 44px;
  place-items: center;
  cursor: pointer;
}
.row-switch input {
  margin: 0;
  accent-color: var(--ui-accent);
}
.resource-row span {
  min-width: 0;
  display: grid;
  gap: 3px;
}
.resource-row strong,
.resource-row small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.resource-row small {
  color: var(--ui-secondary);
  font-size: 11px;
}
.resource-detail {
  min-width: 0;
  overflow: auto;
  padding: 18px;
}
.detail-content {
  display: grid;
  gap: 18px;
}
.detail-content h3 {
  max-width: 100%;
  margin: 0;
  overflow: hidden;
  font-size: 17px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.detail-content header p,
.detail-section p {
  margin: 4px 0 0;
  color: var(--ui-subtle);
  font-size: 12px;
  line-height: 1.5;
}
.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  margin: 0;
  background: rgba(var(--ui-text-rgb), 0.07);
}
.detail-grid div {
  min-width: 0;
  background: var(--ui-bg);
  padding: 9px;
}
.detail-grid dt {
  color: var(--ui-subtle);
  font-size: 10px;
}
.detail-grid dd {
  margin: 3px 0 0;
  overflow-wrap: anywhere;
  color: var(--ui-text);
  font-size: 12px;
}
.detail-section {
  min-width: 0;
  border-top: 1px solid rgba(var(--ui-text-rgb), 0.07);
  padding-top: 12px;
}
.detail-section h4 {
  margin: 0 0 8px;
  font-size: 12px;
}
.detail-section pre,
.capability-item pre {
  max-height: 250px;
  overflow: auto;
  border: 1px solid rgba(var(--ui-text-rgb), 0.07);
  border-radius: 6px;
  background: var(--ui-bg);
  color: var(--ui-text);
  font:
    11px/1.55 ui-monospace,
    monospace;
  padding: 10px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.detail-section ul {
  display: grid;
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.detail-section li {
  display: flex;
  min-width: 0;
  justify-content: space-between;
  gap: 8px;
  overflow-wrap: anywhere;
  color: var(--ui-muted);
  font-size: 12px;
}
.resource-metadata-list {
  display: grid;
  gap: 4px;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}
.resource-metadata-list button {
  display: grid;
  width: 100%;
  min-width: 0;
  gap: 2px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 7px 8px;
  text-align: left;
}
.resource-metadata-list button:hover {
  background: rgba(var(--ui-accent-rgb), 0.08);
}
.resource-metadata-list span,
.resource-metadata-list small,
.resource-preview strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.resource-metadata-list small {
  color: var(--ui-subtle);
  font-size: 10px;
}
.resource-preview {
  display: grid;
  min-width: 0;
  gap: 7px;
  margin-top: 9px;
  border-top: 1px solid rgba(var(--ui-text-rgb), 0.07);
  padding-top: 9px;
}
.resource-preview pre {
  max-height: 220px;
}
.detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}
button {
  font: inherit;
}
.detail-actions button,
.load-more,
.editor-dialog footer button,
.confirm-dialog footer button,
.error-banner button {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  justify-content: center;
  gap: 5px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.23);
  border-radius: 7px;
  background: rgba(var(--ui-accent-rgb), 0.07);
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 10px;
}
button:disabled {
  cursor: not-allowed;
  opacity: 0.75;
}
.danger {
  border-color: rgba(var(--ui-danger-rgb), 0.3) !important;
  color: color-mix(in srgb, var(--ui-danger) 80%, var(--ui-text)) !important;
}
.primary {
  border-color: var(--ui-accent) !important;
  background: var(--ui-accent) !important;
  color: var(--ui-on-accent) !important;
}
.icon-button {
  display: grid;
  width: 44px;
  height: 44px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.22);
  border-radius: 7px;
  background: rgba(var(--ui-accent-rgb), 0.07);
  color: var(--ui-accent);
  cursor: pointer;
  padding: 0;
}
.switch-label {
  display: inline-flex;
  min-height: 44px;
  align-items: center;
  gap: 7px;
  color: var(--ui-muted);
  font-size: 12px;
}
.switch-label input {
  accent-color: var(--ui-accent);
}
.inline-state,
.detail-error,
.error-banner {
  margin: 0;
  color: var(--ui-subtle);
  font-size: 12px;
  line-height: 1.5;
}
.inline-state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 12px 6px;
}
.detail-error,
.error-banner,
.field-error,
.detail-section .detail-error,
.confirm-dialog .detail-error {
  color: color-mix(in srgb, var(--ui-danger) 80%, var(--ui-text));
  overflow-wrap: anywhere;
}
.error-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid rgba(var(--ui-danger-rgb), 0.2);
  background: rgba(var(--ui-danger-rgb), 0.07);
  padding: 9px 20px;
}
.service-note {
  margin: 8px 20px 0;
  border-left: 2px solid rgba(var(--ui-accent-rgb), 0.42);
  color: var(--ui-accent);
  font-size: 11px;
  line-height: 1.5;
  padding: 4px 9px;
}
.empty-state {
  display: grid;
  min-height: 230px;
  place-content: center;
  justify-items: center;
  gap: 7px;
  color: var(--ui-subtle);
  padding: 20px;
  text-align: center;
}
.empty-state.compact {
  min-height: 180px;
}
.empty-state strong {
  color: var(--ui-text);
}
.empty-state p {
  max-width: 360px;
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
}
.builtin-list {
  min-height: 0;
  overflow: auto;
  padding: 20px;
}
.builtin-list > header {
  justify-content: flex-start;
  margin-bottom: 15px;
}
.builtin-list header p {
  margin: 3px 0 0;
  color: var(--ui-subtle);
  font-size: 12px;
}
.builtin-list article {
  display: grid;
  min-width: 0;
  grid-template-columns: 20px minmax(0, 1fr);
  gap: 10px;
  border-top: 1px solid rgba(var(--ui-text-rgb), 0.07);
  padding: 13px 4px;
}
.builtin-list article div {
  min-width: 0;
}
.builtin-list article code {
  margin-left: 8px;
  color: var(--ui-accent);
  font-size: 10px;
}
.builtin-list article p {
  margin: 4px 0 0;
  color: var(--ui-subtle);
  font-size: 12px;
}
.capability-tabs,
.transport-tabs {
  padding: 0;
}
.capability-item {
  border-top: 1px solid rgba(var(--ui-text-rgb), 0.06);
  padding: 8px 0;
}
.capability-item summary {
  cursor: pointer;
  color: var(--ui-text);
  font-size: 12px;
}
.dialog-backdrop {
  grid-template-columns: minmax(0, 1fr);
  position: fixed;
  inset: 0;
  z-index: 320;
  display: grid;
  place-items: center;
  background: rgba(5, 6, 9, 0.72);
  padding: 18px;
}
.editor-dialog,
.confirm-dialog {
  box-sizing: border-box;
  width: min(640px, 100%);
  max-height: calc(100vh - 36px);
  overflow: auto;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.27);
  border-radius: 8px;
  background: var(--ui-bg);
  color: var(--ui-text);
  overflow-wrap: anywhere;
  overscroll-behavior: contain;
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.5);
  padding: 18px;
}
.editor-dialog {
  display: grid;
  gap: 13px;
}
.editor-dialog fieldset {
  display: contents;
}
.editor-dialog header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.editor-dialog h3,
.confirm-dialog h3 {
  margin: 0;
  font-size: 16px;
}
.editor-dialog header p,
.confirm-dialog p {
  margin: 4px 0 0;
  color: var(--ui-subtle);
  font-size: 12px;
  line-height: 1.5;
}
.editor-dialog label {
  display: grid;
  min-width: 0;
  gap: 6px;
  color: var(--ui-muted);
  font-size: 12px;
}
.editor-dialog label.switch-label {
  display: flex;
}
.editor-dialog input:not([type='checkbox']),
.editor-dialog textarea,
.editor-dialog select {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 7px;
  background: var(--ui-bg);
  color: var(--ui-text);
  padding: 9px 10px;
}
.editor-dialog input:not([type='checkbox']) {
  height: 38px;
}
.editor-dialog textarea {
  resize: vertical;
}
.secret-input {
  -webkit-text-security: disc;
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.editor-dialog footer,
.confirm-dialog footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}
.confirm-dialog {
  width: min(420px, 100%);
  text-align: center;
}
.confirm-dialog > svg {
  color: var(--ui-danger);
}
.confirm-dialog footer {
  margin-top: 18px;
}
.confirm-facts {
  display: grid;
  gap: 6px;
  margin: 14px 0 0;
  text-align: left;
}
.confirm-facts div {
  display: grid;
  min-width: 0;
  grid-template-columns: 58px minmax(0, 1fr);
  gap: 8px;
}
.confirm-facts dt {
  color: var(--ui-subtle);
  font-size: 11px;
}
.confirm-facts dd {
  margin: 0;
  overflow-wrap: anywhere;
  color: var(--ui-text);
  font-size: 11px;
}
.load-more {
  width: 100%;
  margin-top: 8px;
}
.spinning {
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.extensions-toolbar button[aria-busy='true'] {
  opacity: 1;
  cursor: progress;
}
.panel-notices {
  min-width: 0;
  max-height: 35dvh;
  overflow: auto;
}
.registry-filter,
.detail-content > header,
.error-banner {
  flex-wrap: wrap;
}
.registry-filter {
  display: flex;
  gap: 8px;
  padding: 8px 16px;
  align-items: center;
  font-size: 12px;
  color: var(--ui-secondary);
}
.registry-filter input {
  min-width: 0;
  flex: 1 1 160px;
}
.registry-filter :is(input, select, button),
.inline-state button,
.detail-error button {
  min-height: 34px;
  padding: 5px 8px;
  border-radius: 6px;
  border: 1px solid var(--ui-border);
  background-color: var(--ui-surface);
  color: var(--ui-text);
}
.registry-filter input::placeholder {
  color: var(--ui-muted);
}
.availability {
  font-size: 12px;
  margin: 0;
  color: var(--ui-secondary);
}
.detail-content,
.editor-dialog {
  grid-template-columns: minmax(0, 1fr);
}
.detail-content header > div {
  min-width: 0;
  flex: 1 1 12rem;
}
.detail-content,
.registry-filter,
.resource-row,
.inline-state {
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.detail-section .service-note {
  margin: 8px 0 0;
}
.transport-tabs {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
[role='radio'][aria-checked='true'] {
  font-weight: 600;
  box-shadow: inset 0 -2px var(--ui-accent);
}
.editor-dialog :is(input, textarea, select):focus-visible {
  border-color: var(--ui-accent);
  outline: 2px solid var(--ui-accent);
  outline-offset: 2px;
}
.editor-dialog [aria-invalid='true'] {
  box-shadow: inset 0 0 0 1px var(--ui-danger);
}
.extensions-panel :focus-visible,
.editor-dialog button:focus-visible,
.confirm-dialog button:focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 1px;
}
.editor-dialog p,
.confirm-dialog p {
  text-wrap: pretty;
}
@media (any-pointer: coarse) {
  button,
  .extensions-panel button,
  .editor-dialog button,
  .confirm-dialog button,
  .registry-filter input,
  .registry-filter select {
    min-height: 44px;
    min-width: 44px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .spinning {
    animation: none;
  }
}
@media (max-width: 620px) {
  .form-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@container extensions (max-width: 620px) {
  .management-layout {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto auto;
    align-content: start;
    overflow: auto;
  }
  .resource-list {
    max-height: clamp(160px, 32dvh, 260px);
    border-right: 0;
    border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  }
  .resource-detail {
    overflow: visible;
  }
  .detail-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .extension-tabs {
    padding-right: 12px;
    padding-left: 12px;
  }
}
</style>
