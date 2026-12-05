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
  Wrench
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'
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
  mcpCapabilityNextCursors,
  isLoading,
  isLoadingDetail,
  isLoadingMoreSkills,
  isLoadingMoreMcp,
  isLoadingSkillResources,
  isLoadingSkillResource,
  loadingCapabilityKeys,
  pendingActionKeys,
  loadError,
  skillError,
  mcpError,
  capabilityError,
  integrationUnavailable,
  disabledSkillIds,
  disabledMcpServerIds,
  overridesKnown,
  isLoadingOverrides,
  isSavingOverrides,
  overridesError
} = storeToRefs(extensionsStore)

const activeTab = ref<ExtensionTab>('skills')
const skillEditorMode = ref<EditorMode>(null)
const mcpEditorMode = ref<EditorMode>(null)
const deleteTarget = ref<{ kind: 'skill' | 'mcp'; id: string; name: string } | null>(null)
const enableMcpTarget = ref<McpServerOut | null>(null)
const extensionDialogRef = ref<HTMLElement | null>(null)
const extensionDialogOpen = computed(() =>
  Boolean(
    skillEditorMode.value || mcpEditorMode.value || deleteTarget.value || enableMcpTarget.value
  )
)
function closeExtensionDialog(): void {
  if (enableMcpTarget.value) enableMcpTarget.value = null
  else if (deleteTarget.value) deleteTarget.value = null
  else if (mcpEditorMode.value) closeMcpEditor()
  else skillEditorMode.value = null
}
useDialogFocus(extensionDialogRef, extensionDialogOpen, closeExtensionDialog)
const capabilityType = ref<McpCapabilityType>('tool')
const skillDraft = ref(createEmptySkillDraft())
const mcpDraft = ref(createEmptyMcpDraft())
const mcpDirtyFields = ref<McpEditField[]>([])
const mcpFormError = ref('')
const currentWorkspaceId = computed(() => activeWorkspace.value.workspaceId ?? '')
const canCreate = computed(() => businessReady.value)
const selectedCapabilities = computed(
  () => mcpCapabilities.value[selectedMcpServerId.value]?.[capabilityType.value] ?? []
)
const isLoadingCapabilities = computed(() =>
  loadingCapabilityKeys.value.includes(`${selectedMcpServerId.value}:${capabilityType.value}`)
)
const capabilityNextCursor = computed(
  () => mcpCapabilityNextCursors.value[selectedMcpServerId.value]?.[capabilityType.value] ?? null
)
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

function openCreateSkill(): void {
  if (!canCreate.value) return
  skillDraft.value = createEmptySkillDraft()
  skillEditorMode.value = 'create'
}

function openEditSkill(): void {
  const detail = selectedSkillDetail.value
  if (!detail) return
  skillDraft.value = {
    name: detail.name,
    description: detail.description,
    instructions: detail.instructions,
    license: detail.license ?? '',
    compatibility: detail.compatibility ?? '',
    allowedTools: detail.allowedTools.join(', '),
    enabled: detail.enabled
  }
  skillEditorMode.value = 'edit'
}

async function saveSkill(asNew = false): Promise<void> {
  const payload = createSkillPayload()
  if (!payload.name || !payload.instructions) return
  const result =
    skillEditorMode.value === 'edit' && !asNew && selectedSkillId.value
      ? await extensionsStore.updateSkill(selectedSkillId.value, payload)
      : await extensionsStore.createSkill(payload)
  if (result) skillEditorMode.value = null
}

async function importSkillFromLocal(): Promise<void> {
  if (!canCreate.value || isPending('skill:import-local')) return
  const selection = await window.api.extensions.selectSkillPackage()
  if (!selection) return
  await extensionsStore.importLocalSkill({
    path: selection.path,
    enabled: true
  })
}

async function validateSelectedSkill(): Promise<void> {
  if (selectedSkillId.value) await extensionsStore.validateSkill(selectedSkillId.value)
}

async function reloadSelectedSkill(): Promise<void> {
  if (selectedSkillId.value) await extensionsStore.selectSkill(selectedSkillId.value)
}

async function confirmDelete(): Promise<void> {
  const target = deleteTarget.value
  if (!target) return
  const deleted =
    target.kind === 'skill'
      ? await extensionsStore.deleteSkill(target.id)
      : await extensionsStore.deleteMcpServer(target.id)
  if (deleted) deleteTarget.value = null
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

async function confirmEnableMcp(): Promise<void> {
  const server = enableMcpTarget.value
  if (!server) return
  const updated = await extensionsStore.setMcpServerEnabled(server, true)
  if (updated) enableMcpTarget.value = null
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
  if (!canCreate.value) return
  mcpDraft.value = createEmptyMcpDraft()
  mcpDirtyFields.value = []
  mcpFormError.value = ''
  mcpEditorMode.value = 'create'
}

function openEditMcp(): void {
  const server = selectedMcpServerDetail.value
  if (!server) return
  mcpDraft.value = {
    name: server.name,
    slug: server.slug,
    transport: server.transport,
    enabled: server.enabled,
    command: '',
    args: '',
    env: '',
    secretNames: (server.stdio?.secretEnvNames ?? server.http?.secretHeaderNames ?? []).join(', '),
    secretValues: '',
    clearSecretNames: '',
    networkAccess: server.stdio?.networkAccess ?? false,
    url: '',
    headers: ''
  }
  mcpDirtyFields.value = []
  mcpFormError.value = ''
  mcpEditorMode.value = 'edit'
}

async function saveMcp(): Promise<void> {
  const payload = createMcpPayload()
  if (!payload.name || !payload.slug) return
  mcpFormError.value = ''
  let result: McpServerOut | null
  if (mcpEditorMode.value === 'edit' && selectedMcpServerId.value) {
    const update = createMcpUpdatePayload(
      payload,
      mcpDirtyFields.value,
      splitList(mcpDraft.value.clearSecretNames)
    )
    if (!update.payload) {
      mcpFormError.value = update.error
      return
    }
    result = await extensionsStore.updateMcpServer(selectedMcpServerId.value, update.payload)
  } else {
    result = await extensionsStore.createMcpServer(payload)
  }
  if (result) {
    closeMcpEditor()
  }
}

function markMcpDirty(field: McpEditField): void {
  if (!mcpDirtyFields.value.includes(field)) {
    mcpDirtyFields.value = [...mcpDirtyFields.value, field]
  }
  mcpFormError.value = ''
}

function changeMcpTransport(transport: McpTransport): void {
  if (mcpDraft.value.transport === transport) return
  mcpDraft.value.transport = transport
  mcpDraft.value.command = ''
  mcpDraft.value.args = ''
  mcpDraft.value.env = ''
  mcpDraft.value.url = ''
  mcpDraft.value.headers = ''
  markMcpDirty('transport')
}

function closeMcpEditor(): void {
  mcpEditorMode.value = null
  mcpDraft.value = createEmptyMcpDraft()
  mcpDirtyFields.value = []
  mcpFormError.value = ''
}

async function loadCapabilities(type: McpCapabilityType): Promise<void> {
  capabilityType.value = type
  if (selectedMcpServerId.value) {
    await extensionsStore.loadMcpCapabilities(
      selectedMcpServerId.value,
      type,
      currentWorkspaceId.value || null
    )
  }
}

function createSkillPayload(): SkillCreateIn {
  return {
    name: skillDraft.value.name.trim(),
    description: skillDraft.value.description.trim(),
    instructions: skillDraft.value.instructions,
    license: skillDraft.value.license.trim() || null,
    compatibility: skillDraft.value.compatibility.trim() || null,
    metadata: {},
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

function safeMcpTarget(server: McpServerOut): string {
  if (server.transport === 'stdio') {
    const normalized = (server.stdio?.command ?? '').replace(/\\/g, '/')
    return normalized.split('/').filter(Boolean).at(-1) || '未配置 executable'
  }
  try {
    return new URL(server.http?.url ?? '').origin
  } catch {
    return '未配置 HTTP origin'
  }
}

function safeMcpArgs(server: McpServerOut): string {
  const args = server.stdio?.args ?? []
  if (!args.length) return '无'
  return args
    .map((arg) => {
      if (/^(?:\/|[a-zA-Z]:\\|\\\\)/.test(arg)) return '[受保护路径]'
      if (/(?:api[_-]?key|authorization|secret|token)\s*[:=]/i.test(arg)) return '[敏感参数]'
      return arg.slice(0, 80)
    })
    .join(' ')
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

function parseKeyValues(value: string): Record<string, string> {
  return Object.fromEntries(
    splitLines(value)
      .map((line) => {
        const separator = line.indexOf('=')
        return separator > 0 ? [line.slice(0, separator).trim(), line.slice(separator + 1)] : null
      })
      .filter((entry): entry is [string, string] => Boolean(entry?.[0]))
  )
}

function splitLines(value: string): string[] {
  return value
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean)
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
  <section class="extensions-panel" aria-labelledby="extensions-heading">
    <header class="extensions-toolbar">
      <div>
        <span>全局扩展注册表</span>
        <strong id="extensions-heading">Skills 与 MCP 对所有 workspace 生效</strong>
      </div>
      <button
        type="button"
        class="icon-button"
        :disabled="isLoading || pendingActionKeys.length > 0"
        aria-label="刷新 Agent 扩展"
        title="刷新 Agent 扩展"
        @click="extensionsStore.activateGlobalRegistry(true)"
      >
        <RefreshCw :class="{ spinning: isLoading }" :size="16" />
      </button>
    </header>

    <nav class="extension-tabs" aria-label="Agent 扩展分类">
      <button
        type="button"
        :class="{ active: activeTab === 'skills' }"
        @click="activeTab = 'skills'"
      >
        <FileCode2 :size="15" /> Skills
      </button>
      <button type="button" :class="{ active: activeTab === 'mcp' }" @click="activeTab = 'mcp'">
        <Plug :size="15" /> MCP
      </button>
      <button
        type="button"
        :class="{ active: activeTab === 'builtin' }"
        @click="activeTab = 'builtin'"
      >
        <Wrench :size="15" /> 内置工具
      </button>
    </nav>

    <div v-if="!businessReady" class="empty-state" role="status">
      <LoaderCircle class="spinning" :size="26" />
      <strong>服务启动中</strong>
      <p>Agent 扩展将在本地服务就绪后读取，不会使用假数据。</p>
    </div>

    <template v-else>
      <p v-if="loadError" class="error-banner" role="alert">
        <AlertTriangle :size="15" /> {{ loadError }}
        <button type="button" @click="extensionsStore.refreshGlobalRegistry()">重试</button>
      </p>
      <p v-else-if="integrationUnavailable" class="error-banner" role="status">
        <AlertTriangle :size="15" /> 集成未就绪，请等待服务接通后手动重试。
      </p>
      <p v-if="!canUseAi" class="service-note" role="status">
        AI 服务启动中，扩展配置仍可管理，连接测试与重启暂不可用。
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

      <div v-if="activeTab === 'skills'" class="management-layout">
        <aside class="resource-list" aria-label="Skills 列表">
          <header>
            <strong>Skills</strong>
            <div>
              <button
                type="button"
                class="icon-button"
                :disabled="!canCreate"
                aria-label="新建 Skill"
                title="新建 Skill"
                @click="openCreateSkill"
              >
                <Plus :size="15" />
              </button>
              <button
                type="button"
                class="icon-button"
                :disabled="!canCreate || isPending('skill:import-local')"
                aria-label="从本地导入 Skill"
                title="从本地导入 SKILL.md 或 Skill 文件夹"
                @click="importSkillFromLocal"
              >
                <LoaderCircle v-if="isPending('skill:import-local')" class="spinning" :size="15" />
                <FileCode2 v-else :size="15" />
              </button>
            </div>
          </header>
          <p v-if="isLoading" class="inline-state">
            <LoaderCircle class="spinning" :size="15" />读取中
          </p>
          <p v-else-if="!skills.length && !loadError" class="inline-state">
            全局注册表还没有 Skills。
          </p>
          <div
            v-for="skill in skills"
            :key="skill.id"
            class="resource-row"
            :class="{ active: selectedSkillId === skill.id }"
          >
            <button
              type="button"
              class="resource-row-main"
              @click="extensionsStore.selectSkill(skill.id)"
            >
              <span>
                <strong :title="skill.name">{{ skill.name }}</strong>
                <small>{{
                  skill.validationStatus === 'invalid' ? '校验失败' : '全局 Skill'
                }}</small>
              </span>
              <AlertTriangle v-if="skill.validationStatus === 'invalid'" :size="14" />
              <ChevronRight v-else :size="14" />
            </button>
            <label class="row-switch" :title="skill.enabled ? '停用 Skill' : '启用 Skill'">
              <input
                type="checkbox"
                :checked="skill.enabled"
                :disabled="
                  skill.validationStatus === 'invalid' || isPending(`skill:update:${skill.id}`)
                "
                :aria-label="`${skill.enabled ? '停用' : '启用'} Skill ${skill.name}`"
                @change="toggleGlobalSkillEnabled($event, skill)"
              />
            </label>
          </div>
          <button
            v-if="skillNextCursor"
            type="button"
            class="load-more"
            :disabled="isLoadingMoreSkills"
            @click="extensionsStore.loadMoreSkills"
          >
            {{ isLoadingMoreSkills ? '读取中...' : '加载更多' }}
          </button>
        </aside>

        <main class="resource-detail">
          <p v-if="skillError" class="detail-error" role="alert">{{ skillError }}</p>
          <p v-if="isLoadingDetail" class="inline-state">
            <LoaderCircle class="spinning" :size="15" />读取详情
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
                    isPending(`skill:update:${selectedSkillDetail.id}`) ||
                    selectedSkillDetail.validationStatus === 'invalid'
                  "
                  @change="toggleGlobalSkillEnabled($event, selectedSkillDetail)"
                />
                启用
              </label>
              <label
                class="switch-label"
                :title="overridesKnown ? '仅影响当前会话' : '正在读取会话设置'"
              >
                <input
                  type="checkbox"
                  :checked="!disabledSkillIds.includes(selectedSkillDetail.id)"
                  :disabled="
                    !activeConversationId ||
                    !overridesKnown ||
                    isLoadingOverrides ||
                    isSavingOverrides
                  "
                  @change="toggleConversationSkill($event, selectedSkillDetail.id)"
                />
                本会话启用
              </label>
            </header>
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
              <p v-if="isLoadingSkillResources" class="inline-state">
                <LoaderCircle class="spinning" :size="14" />读取资源
              </p>
              <p v-else-if="!selectedSkillResources.length" class="inline-state">
                当前 Skill 没有附加资源。
              </p>
              <ul v-else class="resource-metadata-list">
                <li v-for="resource in selectedSkillResources" :key="resource.relativePath">
                  <button
                    type="button"
                    :title="resource.relativePath"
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
                v-if="skillResourceNextCursor"
                type="button"
                class="load-more"
                :disabled="isLoadingSkillResources"
                @click="extensionsStore.loadMoreSkillResources"
              >
                {{ isLoadingSkillResources ? '读取中...' : '加载更多资源' }}
              </button>
              <div v-if="isLoadingSkillResource" class="inline-state">
                <LoaderCircle class="spinning" :size="14" />读取资源内容
              </div>
              <div v-else-if="selectedSkillResource" class="resource-preview">
                <strong :title="selectedSkillResource.relativePath">{{
                  selectedSkillResource.relativePath
                }}</strong>
                <p v-if="selectedSkillResource.binary">
                  二进制资源仅展示元数据，不在 Renderer 内联正文。
                </p>
                <pre v-else>{{ selectedSkillResource.content ?? '空文本资源' }}</pre>
              </div>
            </section>
            <div class="detail-actions">
              <button type="button" @click="openEditSkill">编辑</button>
              <button
                type="button"
                :disabled="isPending(`skill:validate:${selectedSkillDetail.id}`)"
                @click="validateSelectedSkill"
              >
                验证
              </button>
              <button
                type="button"
                class="danger"
                @click="
                  deleteTarget = {
                    kind: 'skill',
                    id: selectedSkillDetail.id,
                    name: selectedSkillDetail.name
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
        <aside class="resource-list" aria-label="MCP 服务列表">
          <header>
            <strong>MCP Servers</strong>
            <button
              type="button"
              class="icon-button"
              :disabled="!canCreate"
              aria-label="添加 MCP 服务"
              title="添加 MCP 服务"
              @click="openCreateMcp"
            >
              <Plus :size="15" />
            </button>
          </header>
          <p v-if="isLoading" class="inline-state">
            <LoaderCircle class="spinning" :size="15" />读取中
          </p>
          <p v-else-if="!mcpServers.length && !loadError" class="inline-state">
            全局注册表还没有 MCP 服务。
          </p>
          <div
            v-for="server in mcpServers"
            :key="server.id"
            class="resource-row"
            :class="{ active: selectedMcpServerId === server.id }"
          >
            <button
              type="button"
              class="resource-row-main"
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
              <ChevronRight :size="14" />
            </button>
            <label class="row-switch" :title="server.enabled ? '停用 MCP 服务' : '启用 MCP 服务'">
              <input
                type="checkbox"
                :checked="server.enabled"
                :disabled="isPending(`mcp:update:${server.id}`)"
                :aria-label="`${server.enabled ? '停用' : '启用'} MCP 服务 ${server.name}`"
                @change="toggleGlobalMcpEnabled($event, server)"
              />
            </label>
          </div>
          <button
            v-if="mcpNextCursor"
            type="button"
            class="load-more"
            :disabled="isLoadingMoreMcp"
            @click="extensionsStore.loadMoreMcpServers"
          >
            {{ isLoadingMoreMcp ? '读取中...' : '加载更多' }}
          </button>
        </aside>

        <main class="resource-detail">
          <p v-if="mcpError" class="detail-error" role="alert">{{ mcpError }}</p>
          <p v-if="isLoadingDetail" class="inline-state">
            <LoaderCircle class="spinning" :size="15" />读取详情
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
                  :disabled="isPending(`mcp:update:${selectedMcpServerDetail.id}`)"
                  @change="toggleGlobalMcpEnabled($event, selectedMcpServerDetail)"
                />启用</label
              >
              <label
                class="switch-label"
                :title="overridesKnown ? '仅影响当前会话' : '正在读取会话设置'"
              >
                <input
                  type="checkbox"
                  :checked="!disabledMcpServerIds.includes(selectedMcpServerDetail.id)"
                  :disabled="
                    !activeConversationId ||
                    !overridesKnown ||
                    isLoadingOverrides ||
                    isSavingOverrides
                  "
                  @change="toggleConversationMcp($event, selectedMcpServerDetail.id)"
                />
                本会话启用
              </label>
            </header>
            <dl class="detail-grid">
              <div>
                <dt>Transport</dt>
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
              <p v-if="!selectedMcpServerDetail.secretStates.length">未声明 secret。</p>
              <ul v-else>
                <li v-for="secret in selectedMcpServerDetail.secretStates" :key="secret.name">
                  <span>{{ secret.name }}</span
                  ><strong>{{ secret.configured ? '已配置' : '未配置' }}</strong>
                </li>
              </ul>
            </section>
            <section class="detail-section">
              <div class="capability-tabs">
                <button
                  v-for="type in ['tool', 'resource', 'prompt'] as McpCapabilityType[]"
                  :key="type"
                  type="button"
                  :class="{ active: capabilityType === type }"
                  @click="loadCapabilities(type)"
                >
                  {{ type === 'tool' ? 'Tools' : type === 'resource' ? 'Resources' : 'Prompts' }}
                </button>
              </div>
              <p v-if="capabilityError" class="detail-error">{{ capabilityError }}</p>
              <p v-else-if="isLoadingCapabilities" class="inline-state">
                <LoaderCircle class="spinning" :size="15" />读取能力
              </p>
              <p v-else-if="!selectedCapabilities.length" class="inline-state">
                展开分类后读取安全能力摘要。
              </p>
              <details
                v-for="capability in selectedCapabilities"
                :key="capability.id"
                class="capability-item"
              >
                <summary>{{ capability.name }}</summary>
                <p>{{ capability.description || '暂无描述' }}</p>
                <pre v-if="capability.inputSchema">{{
                  JSON.stringify(capability.inputSchema, null, 2)
                }}</pre>
              </details>
              <button
                v-if="capabilityNextCursor"
                type="button"
                class="load-more"
                :disabled="isLoadingCapabilities"
                @click="
                  extensionsStore.loadMoreMcpCapabilities(
                    selectedMcpServerDetail.id,
                    capabilityType,
                    currentWorkspaceId || null
                  )
                "
              >
                {{ isLoadingCapabilities ? '读取中...' : '加载更多能力' }}
              </button>
            </section>
            <p
              v-if="selectedMcpServerDetail.transport === 'stdio' && !currentWorkspaceId"
              class="service-note"
              role="status"
            >
              stdio 测试与重启需要当前会话先绑定工作区；全局配置仍可编辑。
            </p>
            <div class="detail-actions">
              <button type="button" @click="openEditMcp">编辑</button>
              <button
                type="button"
                :disabled="
                  !canUseAi ||
                  (selectedMcpServerDetail.transport === 'stdio' && !currentWorkspaceId) ||
                  isPending(`mcp:test:${selectedMcpServerDetail.id}`)
                "
                @click="
                  extensionsStore.testMcpServer(
                    selectedMcpServerDetail.id,
                    currentWorkspaceId || null
                  )
                "
              >
                <ShieldCheck :size="14" /> 测试
              </button>
              <button
                type="button"
                :disabled="
                  !selectedMcpServerDetail.enabled ||
                  !canUseAi ||
                  (selectedMcpServerDetail.transport === 'stdio' && !currentWorkspaceId) ||
                  isPending(`mcp:restart:${selectedMcpServerDetail.id}`)
                "
                @click="
                  extensionsStore.restartMcpServer(
                    selectedMcpServerDetail.id,
                    currentWorkspaceId || null
                  )
                "
              >
                <RotateCw :size="14" /> 重启
              </button>
              <button
                type="button"
                class="danger"
                @click="
                  deleteTarget = {
                    kind: 'mcp',
                    id: selectedMcpServerDetail.id,
                    name: selectedMcpServerDetail.name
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
            <strong>内置工具</strong>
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
          <CheckCircle2 :size="16" />
        </article>
      </div>
    </template>

    <Teleport to="body">
      <div v-if="skillEditorMode" class="dialog-backdrop">
        <form
          ref="extensionDialogRef"
          class="editor-dialog"
          role="dialog"
          aria-modal="true"
          aria-label="扩展配置"
          @submit.prevent="saveSkill(false)"
        >
          <header>
            <div>
              <h3>{{ skillEditorMode === 'create' ? '新建 Skill' : '编辑 Skill' }}</h3>
              <p>说明遵循 Agent Skills SKILL.md；表单失败后会保留。</p>
            </div>
            <button
              type="button"
              class="icon-button"
              aria-label="关闭"
              @click="skillEditorMode = null"
            >
              ×
            </button>
          </header>
          <div class="form-grid">
            <label><span>名称</span><input v-model="skillDraft.name" required /></label
            ><label><span>描述</span><input v-model="skillDraft.description" /></label
            ><label><span>License</span><input v-model="skillDraft.license" /></label
            ><label><span>兼容性</span><input v-model="skillDraft.compatibility" /></label>
          </div>
          <label
            ><span>允许工具（逗号分隔）</span><input v-model="skillDraft.allowedTools"
          /></label>
          <label
            ><span>Skill 说明</span
            ><textarea v-model="skillDraft.instructions" rows="12" required />
          </label>
          <label class="switch-label"
            ><input v-model="skillDraft.enabled" type="checkbox" />保存后启用</label
          >
          <p v-if="skillError" class="detail-error" role="alert">{{ skillError }}</p>
          <footer>
            <button type="button" @click="skillEditorMode = null">取消</button
            ><button
              v-if="skillEditorMode === 'edit' && skillError.includes('重新加载')"
              type="button"
              @click="reloadSelectedSkill"
            >
              重新加载版本</button
            ><button
              v-if="skillEditorMode === 'edit' && skillError.includes('其他操作更新')"
              type="button"
              @click="saveSkill(true)"
            >
              另存为</button
            ><button
              type="submit"
              class="primary"
              :disabled="
                isPending(
                  skillEditorMode === 'create' ? 'skill:create' : `skill:update:${selectedSkillId}`
                )
              "
            >
              保存
            </button>
          </footer>
        </form>
      </div>

      <div v-if="mcpEditorMode" class="dialog-backdrop">
        <form
          ref="extensionDialogRef"
          class="editor-dialog"
          role="dialog"
          aria-modal="true"
          aria-label="扩展配置"
          @submit.prevent="saveMcp"
        >
          <header>
            <div>
              <h3>{{ mcpEditorMode === 'create' ? '添加 MCP 服务' : '编辑 MCP 服务' }}</h3>
              <p>secret 仅本次提交，保存后不会回显。</p>
            </div>
            <button type="button" class="icon-button" aria-label="关闭" @click="closeMcpEditor">
              ×
            </button>
          </header>
          <div class="transport-tabs">
            <button
              type="button"
              :class="{ active: mcpDraft.transport === 'stdio' }"
              @click="changeMcpTransport('stdio')"
            >
              <CircleStop :size="14" /> stdio</button
            ><button
              type="button"
              :class="{ active: mcpDraft.transport === 'streamable_http' }"
              @click="changeMcpTransport('streamable_http')"
            >
              <Globe2 :size="14" /> Streamable HTTP
            </button>
          </div>
          <div class="form-grid">
            <label
              ><span>名称</span
              ><input v-model="mcpDraft.name" required @input="markMcpDirty('name')" /></label
            ><label
              ><span>Slug</span
              ><input v-model="mcpDraft.slug" required @input="markMcpDirty('slug')"
            /></label>
          </div>
          <template v-if="mcpDraft.transport === 'stdio'"
            ><label
              ><span>Executable</span
              ><input
                v-model="mcpDraft.command"
                :required="mcpEditorMode === 'create'"
                :placeholder="mcpEditorMode === 'edit' ? '留空保持现有；修改时需完整重新填写' : ''"
                @input="markMcpDirty('command')" /></label
            ><label
              ><span>Args（每行一项）</span
              ><textarea
                v-model="mcpDraft.args"
                rows="3"
                :placeholder="
                  mcpEditorMode === 'edit' ? '留空保持现有；修改运行配置时请重新填写' : ''
                "
                @input="markMcpDirty('args')"
              /></label
            ><label
              ><span>非秘密环境变量（NAME=value）</span
              ><textarea
                v-model="mcpDraft.env"
                rows="3"
                :placeholder="mcpEditorMode === 'edit' ? '留空保持现有；不会回写星号占位' : ''"
                @input="markMcpDirty('env')"
              /></label
            ><label class="switch-label"
              ><input
                v-model="mcpDraft.networkAccess"
                type="checkbox"
                @change="markMcpDirty('networkAccess')"
              />允许网络访问（仍受沙箱与审批限制）</label
            ></template
          >
          <template v-else
            ><label
              ><span>HTTPS / Loopback URL</span
              ><input
                v-model="mcpDraft.url"
                type="url"
                :required="mcpEditorMode === 'create'"
                :placeholder="mcpEditorMode === 'edit' ? '留空保持现有；修改时需完整重新填写' : ''"
                @input="markMcpDirty('url')" /></label
            ><label
              ><span>非秘密 Headers（NAME=value）</span
              ><textarea
                v-model="mcpDraft.headers"
                rows="3"
                :placeholder="mcpEditorMode === 'edit' ? '留空保持现有；不会回写星号占位' : ''"
                @input="markMcpDirty('headers')"
              /></label
          ></template>
          <label
            ><span>Secret 名称（逗号分隔）</span
            ><input
              v-model="mcpDraft.secretNames"
              autocomplete="off"
              @input="markMcpDirty('secretNames')" /></label
          ><label
            ><span>本次 Secret 值（NAME=value，不回显）</span
            ><textarea
              v-model="mcpDraft.secretValues"
              class="secret-input"
              rows="3"
              autocomplete="off"
              @input="markMcpDirty('secretValues')"
            />
          </label>
          <label v-if="mcpEditorMode === 'edit'"
            ><span>明确清除 Secret（名称逗号分隔）</span
            ><input
              v-model="mcpDraft.clearSecretNames"
              autocomplete="off"
              placeholder="留空不清除"
              @input="markMcpDirty('clearSecretNames')"
          /></label>
          <label class="switch-label"
            ><input
              v-model="mcpDraft.enabled"
              type="checkbox"
              @change="markMcpDirty('enabled')"
            />保存后启用</label
          >
          <p v-if="mcpFormError || mcpError" class="detail-error" role="alert">
            {{ mcpFormError || mcpError }}
          </p>
          <footer>
            <button type="button" @click="closeMcpEditor">取消</button
            ><button
              type="submit"
              class="primary"
              :disabled="
                isPending(
                  mcpEditorMode === 'create' ? 'mcp:create' : `mcp:update:${selectedMcpServerId}`
                )
              "
            >
              保存
            </button>
          </footer>
        </form>
      </div>

      <div v-if="deleteTarget" class="dialog-backdrop">
        <section
          ref="extensionDialogRef"
          class="confirm-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="extension-delete-title"
        >
          <AlertTriangle :size="22" />
          <h3 id="extension-delete-title">
            删除{{ deleteTarget.kind === 'skill' ? ' Skill' : ' MCP 服务' }}？
          </h3>
          <p>“{{ deleteTarget.name }}”将从后续 Agent 运行中移除，此操作无法撤销。</p>
          <footer>
            <button type="button" @click="deleteTarget = null">取消</button
            ><button
              type="button"
              class="danger"
              :disabled="isPending(`${deleteTarget.kind}:delete:${deleteTarget.id}`)"
              @click="confirmDelete"
            >
              确认删除
            </button>
          </footer>
        </section>
      </div>

      <div v-if="enableMcpTarget" class="dialog-backdrop">
        <section
          ref="extensionDialogRef"
          class="confirm-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="enable-mcp-title"
        >
          <header>
            <ShieldCheck :size="18" />
            <h3 id="enable-mcp-title">启用 MCP 服务？</h3>
          </header>
          <p>
            将启用全局 MCP 服务 {{ enableMcpTarget.name }}。stdio 连接运行时会使用当前 workspace
            作为 cwd，仍受审批、权限规则与沙箱限制。
          </p>
          <dl class="confirm-facts">
            <div>
              <dt>目标</dt>
              <dd>{{ safeMcpTarget(enableMcpTarget) }}</dd>
            </div>
            <div v-if="enableMcpTarget.stdio">
              <dt>参数</dt>
              <dd>{{ safeMcpArgs(enableMcpTarget) }}</dd>
            </div>
            <div v-if="enableMcpTarget.stdio">
              <dt>网络</dt>
              <dd>{{ enableMcpTarget.stdio.networkAccess ? '允许（受策略限制）' : '不允许' }}</dd>
            </div>
          </dl>
          <p v-if="mcpError" class="detail-error" role="alert">{{ mcpError }}</p>
          <footer>
            <button type="button" @click="enableMcpTarget = null">取消</button>
            <button
              type="button"
              class="primary"
              :disabled="isPending(`mcp:update:${enableMcpTarget.id}`)"
              @click="confirmEnableMcp"
            >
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
  min-height: 0;
  grid-template-rows: auto auto minmax(0, 1fr);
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
  grid-template-columns: minmax(190px, 0.38fr) minmax(0, 1fr);
  overflow: hidden;
}
.resource-list {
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
  grid-template-columns: minmax(0, 1fr) 28px;
  align-items: center;
  gap: 8px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--ui-text);
  padding: 3px 5px 3px 8px;
  text-align: left;
}
.resource-row:hover,
.resource-row.active {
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
  width: 28px;
  height: 32px;
  place-items: center;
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
  color: var(--ui-subtle);
  font-size: 10px;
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
  opacity: 0.45;
}
.danger {
  border-color: rgba(var(--ui-danger-rgb), 0.3) !important;
  color: var(--ui-danger) !important;
}
.primary {
  border-color: var(--ui-accent) !important;
  background: var(--ui-accent) !important;
  color: var(--ui-bg) !important;
}
.icon-button {
  display: grid;
  width: 32px;
  height: 32px;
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
  align-items: center;
  gap: 6px;
  padding: 12px 6px;
}
.detail-error,
.error-banner {
  color: var(--ui-danger);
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
  grid-template-columns: 20px minmax(0, 1fr) 18px;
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
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.5);
  padding: 18px;
}
.editor-dialog {
  display: grid;
  gap: 13px;
}
.compact-dialog {
  width: min(480px, 100%);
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
  outline: 0;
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
@media (max-width: 620px) {
  .management-layout {
    grid-template-columns: minmax(0, 1fr);
    overflow: auto;
  }
  .resource-list {
    max-height: 230px;
    border-right: 0;
    border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  }
  .resource-detail {
    overflow: visible;
  }
  .form-grid,
  .detail-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .extension-tabs {
    padding-right: 12px;
    padding-left: 12px;
  }
}
</style>
