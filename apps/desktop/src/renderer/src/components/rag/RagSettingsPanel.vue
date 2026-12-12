<script setup lang="ts">
import {
  Cloud,
  Database,
  FilePlus2,
  FileText,
  Folder,
  Globe2,
  HardDriveDownload,
  LoaderCircle,
  RefreshCw,
  Square,
  Trash2,
  X
} from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRagStore } from '../../stores/rag'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { useDelayedIndicator } from '../../lib/usePending'
import type {
  RagEmbeddingProvider,
  RagSettingsInput,
  RagSource,
  RagSourceStatus,
  RagTask,
  RagTaskStatus
} from '../../stores/rag'
import { useServicesStore } from '../../stores/services'
import { useChatStore } from '../../stores/chat'

const ragStore = useRagStore()
const servicesStore = useServicesStore()
const chatStore = useChatStore()
const { businessReady } = storeToRefs(servicesStore)
const { activeWorkspace } = storeToRefs(chatStore)
const {
  cancellingTaskIds,
  deletingSourceIds,
  integrationUnavailable,
  isDownloadingLocalModel,
  isLoading,
  isLoadingMoreSources,
  isLoadingMoreTasks,
  isRefreshingRuntime,
  isReindexing,
  isSavingSettings,
  isSelectingSources,
  loadError,
  settings,
  settingsError,
  sourceError,
  sourceNextCursor,
  sources,
  status,
  taskError,
  taskNextCursor,
  tasks
} = storeToRefs(ragStore)

const draft = ref<RagSettingsInput | null>(null)
const onlineApiKeyDraft = ref('')
const pendingDeleteSource = ref<RagSource | null>(null)
const deleteDialog = ref<HTMLElement | null>(null)
const showRefresh = useDelayedIndicator(isLoading)
useDialogFocus(
  deleteDialog,
  computed(() => !!pendingDeleteSource.value),
  () => {
    if (
      pendingDeleteSource.value &&
      !deletingSourceIds.value.includes(pendingDeleteSource.value.id)
    )
      pendingDeleteSource.value = null
  }
)
const runtimeLastRefreshedAt = ref<number | null>(null)
let runtimeRefreshTimer: number | null = null
let runtimeRefreshInFlight = false

const availabilityLabel = computed(() => {
  const labels = {
    disabled: '已关闭',
    not_ready: '未就绪',
    ready: '可用',
    degraded: '降级运行',
    unavailable: '不可用'
  }
  return status.value ? labels[status.value.availability] : '等待状态'
})

const hasActiveIndexRuntime = computed(
  () =>
    tasks.value.some((task) => ['queued', 'running', 'interrupted'].includes(task.status)) ||
    Boolean(status.value?.runningTask) ||
    Number(status.value?.queuedTaskCount ?? 0) > 0
)
const canIndexWorkspace = computed(
  () =>
    Boolean(activeWorkspace.value.workspaceId) &&
    !activeWorkspace.value.missing &&
    activeWorkspace.value.accessStatus !== 'denied'
)
const localModelReady = computed(
  () => settings.value?.localModelStatus === 'ready' && Boolean(settings.value.localModelId)
)
const indexLimitLabel = computed(() => {
  const maxFiles = status.value?.limits.maxFiles
  const maxChunks = status.value?.limits.maxChunks
  return maxFiles && maxChunks
    ? `${maxFiles.toLocaleString()} 个文件 / ${maxChunks.toLocaleString()} 个分块`
    : '等待服务返回限制'
})

watch(
  settings,
  (value) => {
    if (!value) {
      draft.value = null
      return
    }
    draft.value = {
      enabled: value.enabled,
      embeddingProvider: value.embeddingProvider,
      onlineBaseUrl: value.onlineBaseUrl,
      onlineModel: value.onlineModel,
      embeddingDimensions: value.embeddingDimensions,
      localModelId: value.localModelId,
      defaultConversationEnabled: value.defaultConversationEnabled,
      topK: value.topK,
      scoreThreshold: value.scoreThreshold,
      maxContextChars: value.maxContextChars
    }
    onlineApiKeyDraft.value = ''
  },
  { immediate: true }
)

onMounted(() => {
  if (!settings.value || !status.value) void ragStore.loadControlPlane()
  else void refreshRuntimeSnapshot()
  syncRuntimeRefreshTimer()
})

onBeforeUnmount(() => clearRuntimeRefreshTimer())

watch([hasActiveIndexRuntime, businessReady], () => syncRuntimeRefreshTimer())

function setProvider(provider: RagEmbeddingProvider): void {
  if (draft.value) draft.value.embeddingProvider = provider
}

async function saveSettings(): Promise<void> {
  if (!draft.value) return
  const onlineApiKey = onlineApiKeyDraft.value.trim()
  const saved = await ragStore.saveSettings({
    ...draft.value,
    ...(onlineApiKey ? { onlineApiKey } : {})
  })
  if (saved) onlineApiKeyDraft.value = ''
}

async function confirmDeleteSource(): Promise<void> {
  const source = pendingDeleteSource.value
  if (!source) return
  if (await ragStore.deleteSource(source.id)) pendingDeleteSource.value = null
}

function clearRuntimeRefreshTimer(): void {
  if (runtimeRefreshTimer !== null) window.clearInterval(runtimeRefreshTimer)
  runtimeRefreshTimer = null
}

function syncRuntimeRefreshTimer(): void {
  clearRuntimeRefreshTimer()
  if (!businessReady.value || !hasActiveIndexRuntime.value) return
  void refreshRuntimeSnapshot()
  runtimeRefreshTimer = window.setInterval(() => {
    void refreshRuntimeSnapshot()
  }, 1500)
}

async function refreshRuntimeSnapshot(): Promise<void> {
  if (runtimeRefreshInFlight) return
  runtimeRefreshInFlight = true
  try {
    await ragStore.refreshStatusAndTasks()
    runtimeLastRefreshedAt.value = Date.now()
  } finally {
    runtimeRefreshInFlight = false
  }
}

function formatBytes(value: number | null): string {
  if (value === null) return '大小未知'
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / 1024 / 1024).toFixed(1)} MB`
}

function formatSourceStatus(value: RagSourceStatus): string {
  const labels: Record<RagSourceStatus, string> = {
    pending: '等待索引',
    indexed: '已索引',
    failed: '失败',
    deleted: '已删除'
  }
  return labels[value]
}

function formatTaskStatus(value: RagTaskStatus): string {
  const labels: Record<RagTaskStatus, string> = {
    queued: '排队中',
    running: '进行中',
    succeeded: '已完成',
    failed: '失败',
    cancelled: '已取消',
    interrupted: '已中断'
  }
  return labels[value]
}

function formatTaskPhase(task: RagTask): string {
  const labels: Record<string, string> = {
    queued: '等待投递',
    delivery_pending: '等待投递',
    scanning: '扫描文件',
    extracting: '提取正文',
    embedding: '生成向量',
    publishing: '发布索引',
    running: '同步子任务',
    succeeded: '完成',
    failed: '失败',
    cancelled: '取消',
    interrupted: '等待恢复'
  }
  return labels[task.progress.phase] ?? (task.progress.phase || '等待进度')
}

function formatTaskProgress(task: RagTask): string {
  const total = task.progress.totalEstimate
  if (total && total > 0) {
    return `${Math.min(100, Math.round((task.progress.scannedFiles / total) * 100))}%`
  }
  if (task.status === 'succeeded') return '100%'
  return '—'
}

function taskProgressPercent(task: RagTask): number {
  const total = task.progress.totalEstimate
  if (total && total > 0) {
    return Math.max(0, Math.min(100, (task.progress.scannedFiles / total) * 100))
  }
  return task.status === 'succeeded' ? 100 : 0
}

function formatRuntimeLastRefreshed(): string {
  if (runtimeLastRefreshedAt.value === null) return '尚未同步'
  const seconds = Math.max(0, Math.round((Date.now() - runtimeLastRefreshedAt.value) / 1000))
  if (seconds < 3) return '刚刚同步'
  if (seconds < 60) return `${seconds} 秒前同步`
  return `${Math.floor(seconds / 60)} 分钟前同步`
}

function formatTaskTitle(task: RagTask): string {
  const kinds = {
    index: '增量索引',
    rebuild: '重建索引',
    repair: '修复索引',
    local_model_download: '下载本地模型'
  }
  return kinds[task.kind]
}

function formatTaskScope(task: RagTask): string {
  const labels = {
    global: '全局来源',
    workspace: '当前工作区',
    all: '全部来源',
    local_model: '本地模型'
  }
  return labels[task.scope]
}

function canCancelTask(task: RagTask): boolean {
  return task.status === 'queued' || task.status === 'running' || task.status === 'interrupted'
}
</script>

<template>
  <section class="rag-panel" aria-label="知识库设置">
    <header class="rag-summary">
      <div>
        <h3>本地优先知识库</h3>
        <p>检索当前工作区与全局来源；故障时继续普通聊天。</p>
      </div>
      <button type="button" :disabled="isLoading" @click="ragStore.loadControlPlane">
        <LoaderCircle v-if="showRefresh" class="spin" :size="14" />
        <RefreshCw v-else :size="14" />
        重试读取
      </button>
    </header>

    <p v-if="!businessReady" class="integration-state" role="status">
      本地业务服务正在恢复，恢复后可手动重新读取知识库状态。
    </p>
    <p v-else-if="integrationUnavailable" class="integration-state" role="status">
      知识库服务暂未就绪。历史消息仍可浏览，服务恢复后请手动重试。
    </p>
    <p v-if="loadError" class="error-text" role="alert">{{ loadError }}</p>

    <section class="rag-section">
      <div class="section-heading">
        <div>
          <h4>Embedding Provider</h4>
          <p>在线密钥与聊天 API Key 相互独立；响应仅返回 hasApiKey 状态。</p>
        </div>
        <span class="availability" :class="status?.availability">
          {{ availabilityLabel }}
        </span>
      </div>

      <div class="provider-selector" aria-label="Embedding Provider">
        <button
          type="button"
          :class="{ active: draft?.embeddingProvider === 'online' }"
          :disabled="!draft"
          @click="setProvider('online')"
        >
          <Cloud :size="16" />
          online
        </button>
        <button
          type="button"
          :class="{ active: draft?.embeddingProvider === 'local' }"
          :disabled="!draft || !localModelReady"
          title="当前版本没有已验证的本地 Embedding 模型"
          @click="setProvider('local')"
        >
          <Database :size="16" />
          local
        </button>
      </div>

      <template v-if="draft">
        <div v-if="draft.embeddingProvider === 'online'" class="settings-grid">
          <label>
            <span>Base URL</span>
            <input v-model="draft.onlineBaseUrl" type="text" />
          </label>
          <label>
            <span>Embedding 模型</span>
            <input v-model="draft.onlineModel" type="text" />
          </label>
          <label>
            <span>Embedding 维度</span>
            <input v-model.number="draft.embeddingDimensions" type="number" min="1" />
          </label>
          <label>
            <span>在线 API Key</span>
            <input
              v-model="onlineApiKeyDraft"
              type="password"
              :placeholder="settings?.hasOnlineApiKey ? '已安全保存，留空保持不变' : '尚未配置'"
            />
            <small class="key-status" :class="{ configured: settings?.hasOnlineApiKey }">
              {{ settings?.hasOnlineApiKey ? '在线密钥：已配置' : '在线密钥：未配置' }}
            </small>
          </label>
          <p v-if="!settings?.hasOnlineApiKey" class="provider-warning" role="status">
            在线 Embedding 缺少 API Key。保存密钥后再重建索引。
          </p>
        </div>

        <div v-else class="local-model-area">
          <div class="model-download-row">
            <span>
              {{ settings?.localModelId || '当前无可选模型' }} · 状态：{{
                settings?.localModelStatus ?? '未加载'
              }}
              ·
              {{ formatBytes(settings?.localModelBytes ?? null) }}
            </span>
            <button type="button" disabled title="当前版本没有已验证的本地 Embedding 模型">
              <LoaderCircle v-if="isDownloadingLocalModel" class="spin" :size="14" />
              <HardDriveDownload v-else :size="14" />
              下载模型
            </button>
          </div>
          <p class="provider-warning" role="status">
            当前版本没有已验证的本地 Embedding 模型，下载入口将在能力清单可用后开放。
          </p>
        </div>

        <div class="settings-grid compact-grid">
          <label>
            <span>Top K</span>
            <input v-model.number="draft.topK" type="number" min="1" max="50" />
          </label>
          <label>
            <span>分数阈值</span>
            <input
              v-model.number="draft.scoreThreshold"
              type="number"
              min="0"
              max="1"
              step="0.05"
            />
          </label>
          <label>
            <span>最大上下文字符</span>
            <input v-model.number="draft.maxContextChars" type="number" min="1000" max="50000" />
          </label>
        </div>
        <label class="check-row">
          <input v-model="draft.enabled" type="checkbox" />
          启用知识检索
        </label>
        <label class="check-row">
          <input v-model="draft.defaultConversationEnabled" type="checkbox" />
          新会话默认启用
        </label>
        <div class="section-actions">
          <p v-if="settingsError" class="error-text" role="alert">{{ settingsError }}</p>
          <button type="button" :disabled="isSavingSettings" @click="saveSettings">
            <LoaderCircle v-if="isSavingSettings" class="spin" :size="14" />
            保存 RAG 设置
          </button>
        </div>
      </template>
      <p v-else-if="!isLoading" class="empty-state">尚未读取到 RAG 设置。</p>
    </section>

    <section class="rag-section">
      <div class="section-heading">
        <div>
          <h4>索引状态</h4>
          <p>硬上限：{{ indexLimitLabel }}，超限不会切换旧代次。</p>
        </div>
        <button
          type="button"
          :disabled="isRefreshingRuntime"
          @click="ragStore.refreshStatusAndTasks"
        >
          <LoaderCircle v-if="isRefreshingRuntime" class="spin" :size="14" />
          <RefreshCw v-else :size="14" />
          刷新状态
        </button>
      </div>
      <dl class="index-metrics">
        <div>
          <dt>已索引文件</dt>
          <dd>{{ status?.indexedFileCount ?? '—' }}</dd>
        </div>
        <div>
          <dt>已索引分块</dt>
          <dd>{{ status?.indexedChunkCount ?? '—' }}</dd>
        </div>
        <div>
          <dt>排队任务</dt>
          <dd>{{ status?.queuedTaskCount ?? '—' }}</dd>
        </div>
      </dl>
      <div class="generation-grid">
        <div>
          <Globe2 :size="16" />
          <span>
            <strong>全局来源</strong>
            <small v-if="status?.globalGeneration">
              {{ status.globalGeneration.fileCount }} 个文件 ·
              {{ status.globalGeneration.chunkCount }} 个分块
            </small>
            <small v-else>尚无可用索引</small>
          </span>
          <button
            type="button"
            :disabled="isReindexing || !settings?.enabled"
            @click="ragStore.reindex('global')"
          >
            重建全局
          </button>
        </div>
        <div>
          <Folder :size="16" />
          <span>
            <strong>当前工作区</strong>
            <small v-if="status?.workspaceGeneration">
              {{ status.workspaceGeneration.fileCount }} 个文件 ·
              {{ status.workspaceGeneration.chunkCount }} 个分块
            </small>
            <small v-else-if="canIndexWorkspace">尚无可用索引</small>
            <small v-else>当前会话未绑定可访问工作区</small>
          </span>
          <button
            type="button"
            :disabled="isReindexing || !settings?.enabled || !canIndexWorkspace"
            @click="ragStore.reindex('workspace', activeWorkspace.workspaceId || undefined)"
          >
            重建工作区
          </button>
        </div>
      </div>
      <div class="index-actions">
        <button
          type="button"
          :disabled="isReindexing || !settings?.enabled || !canIndexWorkspace"
          @click="ragStore.reindex('all', activeWorkspace.workspaceId || undefined)"
        >
          <LoaderCircle v-if="isReindexing" class="spin" :size="14" />
          <RefreshCw v-else :size="14" />
          重建全部
        </button>
      </div>
    </section>

    <section class="rag-section">
      <div class="section-heading">
        <div>
          <h4>全局知识来源</h4>
          <p>来源正文由 Business API 复制，Renderer 不长期保存原始路径。</p>
        </div>
        <button
          type="button"
          :disabled="!businessReady || isSelectingSources"
          @click="ragStore.selectGlobalSources"
        >
          <LoaderCircle v-if="isSelectingSources" class="spin" :size="14" />
          <FilePlus2 v-else :size="14" />
          添加文件
        </button>
      </div>
      <p v-if="sourceError" class="error-text" role="alert">{{ sourceError }}</p>
      <p v-if="!isLoading && !sources.length" class="empty-state">暂无全局知识来源。</p>
      <div v-else class="source-list">
        <div v-for="source in sources" :key="source.id" class="source-row">
          <FileText :size="16" />
          <div>
            <strong :title="source.displayName">{{ source.displayName }}</strong>
            <small>{{ formatBytes(source.size) }} · {{ source.mediaType || '未知类型' }}</small>
          </div>
          <span :class="`status-${source.status}`">{{ formatSourceStatus(source.status) }}</span>
          <button
            type="button"
            title="删除来源"
            aria-label="删除知识来源"
            :disabled="deletingSourceIds.includes(source.id)"
            @click="pendingDeleteSource = source"
          >
            <Trash2 :size="14" />
          </button>
        </div>
      </div>
      <button
        v-if="sourceNextCursor"
        type="button"
        class="load-more"
        :disabled="isLoadingMoreSources"
        @click="ragStore.loadMoreSources"
      >
        <LoaderCircle v-if="isLoadingMoreSources" class="spin" :size="14" />
        加载更多来源
      </button>
    </section>

    <section class="rag-section">
      <div class="section-heading">
        <div>
          <h4>索引任务</h4>
          <p>
            任务状态会在索引运行时自动同步；
            <span :class="{ live: hasActiveIndexRuntime }">
              {{ hasActiveIndexRuntime ? '实时刷新中' : formatRuntimeLastRefreshed() }}
            </span>
          </p>
        </div>
        <button type="button" :disabled="isRefreshingRuntime" @click="refreshRuntimeSnapshot">
          <LoaderCircle v-if="isRefreshingRuntime" class="spin" :size="14" />
          <RefreshCw v-else :size="14" />
          刷新状态
        </button>
      </div>
      <p v-if="taskError" class="error-text" role="alert">{{ taskError }}</p>
      <p v-if="!isLoading && !tasks.length" class="empty-state">暂无索引任务。</p>
      <div v-else class="task-list">
        <div v-for="task in tasks" :key="task.id" class="task-row">
          <div>
            <strong>{{ formatTaskTitle(task) }}</strong>
            <small>
              {{ formatTaskScope(task) }} · {{ formatTaskPhase(task) }} · 已扫描
              {{ task.progress.scannedFiles }} · 已索引 {{ task.progress.indexedFiles }} · 分块
              {{ task.progress.chunks }}
            </small>
            <div
              class="task-progress"
              role="progressbar"
              :aria-valuenow="Math.round(taskProgressPercent(task))"
              aria-valuemin="0"
              aria-valuemax="100"
            >
              <span :style="{ transform: `scaleX(${taskProgressPercent(task) / 100})` }" />
            </div>
            <small v-if="task.errorMessage" class="task-error">{{ task.errorMessage }}</small>
          </div>
          <span class="task-percent">{{ formatTaskProgress(task) }}</span>
          <span :class="`status-${task.status}`">{{ formatTaskStatus(task.status) }}</span>
          <button
            v-if="canCancelTask(task)"
            type="button"
            :disabled="cancellingTaskIds.includes(task.id)"
            @click="ragStore.cancelTask(task.id)"
          >
            <Square :size="13" />
            取消
          </button>
        </div>
      </div>
      <button
        v-if="taskNextCursor"
        type="button"
        class="load-more"
        :disabled="isLoadingMoreTasks"
        @click="ragStore.loadMoreTasks"
      >
        <LoaderCircle v-if="isLoadingMoreTasks" class="spin" :size="14" />
        加载更多任务
      </button>
    </section>

    <Teleport to="body">
      <div v-if="pendingDeleteSource" class="confirm-backdrop">
        <section
          ref="deleteDialog"
          class="confirm-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-rag-source-title"
        >
          <header>
            <h2 id="delete-rag-source-title">删除知识来源？</h2>
            <button type="button" aria-label="关闭" @click="pendingDeleteSource = null">
              <X :size="16" />
            </button>
          </header>
          <p>将删除“{{ pendingDeleteSource.displayName }}”并排队重建索引，无法撤销。</p>
          <div class="confirm-actions">
            <button type="button" @click="pendingDeleteSource = null">取消</button>
            <button
              type="button"
              class="danger"
              :disabled="deletingSourceIds.includes(pendingDeleteSource.id)"
              @click="confirmDeleteSource"
            >
              <LoaderCircle
                v-if="deletingSourceIds.includes(pendingDeleteSource.id)"
                class="spin"
                :size="14"
              />
              确认删除
            </button>
          </div>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.rag-panel {
  overflow: auto;
  min-height: 0;
  padding: 20px 22px 28px;
}

.rag-summary,
.section-heading,
.model-download-row,
.section-actions,
.index-actions,
.confirm-dialog header,
.confirm-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

h3,
h4,
p {
  margin: 0;
  letter-spacing: 0;
}

h3 {
  font-size: 17px;
}

h4 {
  color: var(--ui-text);
  font-size: 14px;
}

.rag-summary p,
.section-heading p {
  margin-top: 4px;
  color: var(--ui-subtle);
  font-size: 11px;
  line-height: 1.5;
}

.section-heading .live {
  color: var(--ui-success);
}

.rag-section {
  display: grid;
  gap: 13px;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.17);
  margin-top: 18px;
  padding-top: 18px;
}

button {
  display: inline-flex;
  min-height: 32px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.28);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 11px;
  padding: 0 10px;
}

button:hover:not(:disabled) {
  border-color: rgba(var(--ui-accent-rgb), 0.58);
  background: rgba(var(--ui-accent-rgb), 0.14);
}

button:disabled {
  cursor: not-allowed;
  opacity: 0.46;
}

.integration-state,
.error-text,
.empty-state,
.task-error {
  font-size: 12px;
  line-height: 1.5;
}

.integration-state {
  margin-top: 14px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.3);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-accent);
  padding: 9px 11px;
}

.error-text,
.task-error {
  color: var(--ui-danger);
}

.empty-state {
  color: var(--ui-subtle);
}

.availability {
  flex: 0 0 auto;
  border-radius: 999px;
  background: rgba(var(--ui-text-rgb), 0.05);
  color: var(--ui-muted);
  font-size: 10px;
  padding: 5px 8px;
}

.availability.ready {
  background: rgba(var(--ui-success-rgb), 0.12);
  color: var(--ui-success);
}

.availability.degraded,
.availability.not_ready {
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-accent);
}

.provider-selector {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.provider-selector button {
  min-height: 40px;
  font-size: 12px;
}

.provider-selector button.active {
  border-color: var(--ui-accent);
  background: rgba(var(--ui-accent-rgb), 0.17);
  color: var(--ui-accent);
}

.settings-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.compact-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.settings-grid label {
  display: grid;
  min-width: 0;
  gap: 6px;
}

.settings-grid span,
.model-download-row > span,
.check-row {
  color: var(--ui-muted);
  font-size: 11px;
}

.key-status {
  color: var(--ui-subtle);
  font-size: 10px;
}

.key-status.configured {
  color: var(--ui-success);
}

.provider-warning {
  grid-column: 1 / -1;
  color: var(--ui-accent);
  font-size: 11px;
  line-height: 1.5;
}

.local-model-area {
  display: grid;
  gap: 9px;
}

input[type='text'],
input[type='password'],
input[type='number'] {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 34px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.22);
  border-radius: 7px;
  outline: none;
  background: var(--ui-bg);
  color: var(--ui-text);
  padding: 0 9px;
}

input:focus {
  border-color: rgba(var(--ui-accent-rgb), 0.58);
}

.check-row {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

.check-row input {
  accent-color: var(--ui-accent);
}

.section-actions {
  min-height: 34px;
}

.section-actions .error-text {
  flex: 1 1 auto;
}

.index-actions {
  justify-content: flex-end;
}

.index-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
}

.index-metrics > div {
  min-width: 0;
  border-left: 2px solid rgba(var(--ui-accent-rgb), 0.35);
  padding: 4px 8px;
}

.index-metrics dt {
  color: var(--ui-subtle);
  font-size: 10px;
}

.index-metrics dd {
  overflow: hidden;
  margin: 3px 0 0;
  color: var(--ui-text);
  font-size: 15px;
  font-weight: 720;
  text-overflow: ellipsis;
}

.generation-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
}

.generation-grid > div {
  display: grid;
  min-width: 0;
  grid-template-columns: 20px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  border-block: 1px solid rgba(var(--ui-info-rgb), 0.14);
  padding: 9px 0;
}

.generation-grid > div > svg {
  color: var(--ui-info);
}

.generation-grid span {
  display: grid;
  min-width: 0;
  gap: 3px;
}

.generation-grid strong,
.generation-grid small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.generation-grid strong {
  color: var(--ui-text);
  font-size: 11px;
}

.generation-grid small {
  color: var(--ui-subtle);
  font-size: 10px;
}

.source-list,
.task-list {
  display: grid;
  gap: 5px;
}

.load-more {
  justify-self: center;
}

.source-row,
.task-row {
  display: grid;
  min-width: 0;
  align-items: center;
  gap: 9px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.1);
  padding: 8px 4px;
}

.source-row {
  grid-template-columns: 22px minmax(0, 1fr) auto 32px;
}

.task-row {
  grid-template-columns: minmax(0, 1fr) auto auto auto;
}

.source-row > div,
.task-row > div {
  display: grid;
  min-width: 0;
  gap: 3px;
}

.source-row strong,
.source-row small,
.task-row strong,
.task-row small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-row strong,
.task-row strong {
  font-size: 12px;
}

.source-row small,
.task-row small {
  color: var(--ui-subtle);
  font-size: 10px;
}

.source-row > span,
.task-row > span {
  color: var(--ui-muted);
  font-size: 10px;
}

.task-percent {
  min-width: 38px;
  color: var(--ui-accent) !important;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.task-progress {
  overflow: hidden;
  width: min(260px, 100%);
  height: 4px;
  border-radius: 999px;
  background: rgba(var(--ui-accent-rgb), 0.12);
}

.task-progress > span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--ui-accent), var(--ui-success));
  transform-origin: left;
  transition: transform var(--motion-panel) var(--motion-ease);
}

.status-indexed,
.status-succeeded {
  color: var(--ui-success) !important;
}

.status-failed,
.status-interrupted {
  color: var(--ui-danger) !important;
}

.confirm-backdrop {
  position: fixed;
  z-index: 1200;
  display: grid;
  background: rgba(4, 6, 9, 0.74);
  inset: 0;
  padding: 20px;
  place-items: center;
}

.confirm-dialog {
  display: grid;
  width: min(430px, 100%);
  gap: 15px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.4);
  border-radius: 8px;
  background: var(--ui-surface);
  box-shadow: 0 22px 68px rgba(0, 0, 0, 0.5);
  padding: 18px;
}

.confirm-dialog h2 {
  margin: 0;
  font-size: 16px;
}

.confirm-dialog p {
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.55;
}

.confirm-dialog header button {
  width: 30px;
  padding: 0;
}

.confirm-actions {
  justify-content: flex-end;
}

.confirm-actions .danger {
  border-color: rgba(var(--ui-danger-rgb), 0.42);
  color: var(--ui-danger);
}

.spin {
  animation: spin 900ms linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 620px) {
  .rag-summary,
  .section-heading,
  .model-download-row,
  .section-actions {
    align-items: stretch;
    flex-direction: column;
  }

  .settings-grid,
  .compact-grid,
  .generation-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
