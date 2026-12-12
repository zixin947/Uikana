<script setup lang="ts">
import {
  ChevronRight,
  Copy,
  LoaderCircle,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  X
} from '@lucide/vue'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore, type ToolApprovalMode } from '../../stores/chat'
import { permissionModes } from '../../lib/agentPermissionMode'
import { useDialogFocus } from '../../lib/useDialogFocus'
import {
  usePermissionAuditStore,
  type CreatePermissionRuleInput,
  type PermissionRuleDecision,
  type PermissionRuleMatchType,
  type PermissionRuleScope,
  type ToolApprovalMode as ToolAuditMode,
  type ToolAuditEvent,
  type ToolAuditFilters,
  type ToolAuditStatus,
  type ToolPermissionRule
} from '../../stores/permissionAudit'
import { useServicesStore } from '../../stores/services'

const chatStore = useChatStore()
const permissionAuditStore = usePermissionAuditStore()
const servicesStore = useServicesStore()

const {
  activeConversationId,
  activeToolApprovalMode,
  activeWorkspace,
  isSavingToolSettings,
  toolSettingsError
} = storeToRefs(chatStore)
const { aiReady, businessReady } = storeToRefs(servicesStore)
const {
  auditError,
  auditEvents,
  auditIntegrationUnavailable,
  conversationRules,
  createRuleError,
  deletingRuleId,
  hasMoreAudit,
  highlightedRuleId,
  isCreatingRule,
  isLoadingAudit,
  isLoadingMoreAudit,
  isLoadingRules,
  ruleMutationError,
  rulesError,
  selectedAuditEvent,
  workspaceRules
} = storeToRefs(permissionAuditStore)

const auditModeLabels: Record<ToolAuditMode, string> = {
  ask: '旧版询问',
  yolo: '旧版 YOLO',
  auto: permissionModes.auto.label,
  plan: permissionModes.plan.label
}

const ruleDraft = reactive<CreatePermissionRuleInput>({
  scope: 'conversation',
  toolName: '',
  subject: '',
  matchType: 'literal',
  decision: 'allow'
})
const auditDraft = reactive({
  conversationScope: 'current' as 'current' | 'all',
  toolName: '',
  relativePath: '',
  status: '' as '' | ToolAuditStatus,
  mode: '' as '' | ToolAuditMode,
  createdFrom: '',
  createdTo: ''
})
const pendingDeleteRule = ref<ToolPermissionRule | null>(null)
const deleteDialog = ref<HTMLElement | null>(null)
useDialogFocus(
  deleteDialog,
  computed(() => !!pendingDeleteRule.value),
  () => {
    if (!deletingRuleId.value) pendingDeleteRule.value = null
  }
)
const copiedDigestId = ref<string | null>(null)

const workspaceAvailable = computed(() => Boolean(activeWorkspace.value.workspaceId))
const hasRules = computed(
  () => conversationRules.value.length > 0 || workspaceRules.value.length > 0
)

watch(
  [activeConversationId, () => activeWorkspace.value.workspaceId, businessReady],
  ([conversationId, workspaceId, ready]) => {
    pendingDeleteRule.value = null
    permissionAuditStore.selectAuditEvent(null)
    if (!ready || !conversationId) {
      permissionAuditStore.deactivate()
      return
    }

    resetAuditDraft()
    permissionAuditStore.activate(conversationId, workspaceId ?? null)
    void Promise.all([
      permissionAuditStore.loadRules(),
      permissionAuditStore.refreshAudit(buildAuditFilters())
    ])
  },
  { immediate: true }
)

watch(workspaceAvailable, (available) => {
  if (!available && ruleDraft.scope === 'workspace') ruleDraft.scope = 'conversation'
})

onBeforeUnmount(() => {
  permissionAuditStore.deactivate()
})

async function setMode(mode: ToolApprovalMode): Promise<void> {
  if (mode === activeToolApprovalMode.value || isSavingToolSettings.value || !businessReady.value)
    return
  await chatStore.updateToolApprovalMode(mode)
}

async function submitRule(): Promise<void> {
  const created = await permissionAuditStore.createRule({ ...ruleDraft })
  if (!created) return
  ruleDraft.toolName = ''
  ruleDraft.subject = ''
}

async function confirmDeleteRule(): Promise<void> {
  const rule = pendingDeleteRule.value
  if (!rule) return
  const deleted = await permissionAuditStore.deleteRule(rule.id)
  if (deleted) pendingDeleteRule.value = null
}

function applyAuditFilters(): void {
  permissionAuditStore.selectAuditEvent(null)
  void permissionAuditStore.refreshAudit(buildAuditFilters())
}

function resetAuditFilters(): void {
  resetAuditDraft()
  applyAuditFilters()
}

function resetAuditDraft(): void {
  auditDraft.conversationScope = 'current'
  auditDraft.toolName = ''
  auditDraft.relativePath = ''
  auditDraft.status = ''
  auditDraft.mode = ''
  auditDraft.createdFrom = ''
  auditDraft.createdTo = ''
}

function buildAuditFilters(): ToolAuditFilters {
  return {
    conversationId:
      auditDraft.conversationScope === 'current' ? activeConversationId.value || null : null,
    toolName: auditDraft.toolName,
    relativePath: auditDraft.relativePath,
    status: auditDraft.status || null,
    mode: auditDraft.mode || null,
    createdFrom: toEpochMilliseconds(auditDraft.createdFrom),
    createdTo: toEpochMilliseconds(auditDraft.createdTo)
  }
}

function toEpochMilliseconds(value: string): number | null {
  if (!value) return null
  const timestamp = new Date(value).getTime()
  return Number.isFinite(timestamp) ? timestamp : null
}

function formatTimestamp(timestamp: number): string {
  if (!timestamp) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit'
  }).format(timestamp)
}

function ruleScopeLabel(scope: PermissionRuleScope): string {
  return scope === 'conversation' ? '此会话' : '此工作区'
}

function matchTypeLabel(matchType: PermissionRuleMatchType): string {
  return matchType === 'literal' ? '精确匹配' : '通配匹配'
}

function decisionLabel(decision: PermissionRuleDecision | null): string {
  const labels: Record<PermissionRuleDecision, string> = {
    allow: '允许',
    ask: '询问',
    deny: '拒绝'
  }
  return decision ? labels[decision] : '未记录'
}

function auditStatusLabel(status: ToolAuditStatus): string {
  const labels: Record<ToolAuditStatus, string> = {
    started: '已开始',
    succeeded: '已成功',
    failed: '失败',
    denied: '已拒绝',
    approved: '已允许',
    expired: '已过期'
  }
  return labels[status]
}

function decisionScopeLabel(scope: ToolAuditEvent['decisionScope']): string {
  const labels = {
    once: '仅本次',
    conversation: '此会话',
    workspace: '此工作区'
  }
  return scope ? labels[scope] : '未记录'
}

function errorCodeLabel(code: string | null): string {
  if (!code) return '无'
  const labels: Record<string, string> = {
    workspace_tcc_permission_denied: '系统未授予工作区访问权限',
    workspace_subprocess_permission_mismatch: '子进程工作区权限不一致',
    path_escape_denied: '路径超出工作区边界',
    sandbox_unavailable: '安全沙箱不可用',
    approval_denied: '用户拒绝审批',
    approval_expired: '审批已过期'
  }
  return labels[code] ?? '工具执行错误'
}

async function copyDigest(event: ToolAuditEvent): Promise<void> {
  if (!event.contentSha256) return
  try {
    await navigator.clipboard.writeText(event.contentSha256)
    copiedDigestId.value = event.id
    window.setTimeout(() => {
      if (copiedDigestId.value === event.id) copiedDigestId.value = null
    }, 1600)
  } catch {
    copiedDigestId.value = null
  }
}
</script>

<template>
  <section v-if="!businessReady" class="integration-state" role="status">
    <ShieldCheck :size="22" />
    <strong>集成未就绪</strong>
    <p>本地业务服务恢复后，可查看权限规则与工具审计。</p>
  </section>

  <section v-else-if="!activeConversationId" class="integration-state" role="status">
    <ShieldCheck :size="22" />
    <strong>请先选择会话</strong>
    <p>权限规则和默认审计筛选都以当前会话为入口。</p>
  </section>

  <div v-else class="permission-audit-panel">
    <p v-if="!aiReady" class="degraded-notice">
      AI 服务暂不可用；规则和审计仍可管理，新规则将在 AI 服务恢复后的后续运行中生效。
    </p>

    <section class="settings-section">
      <div class="section-heading">
        <div>
          <h3>当前会话权限</h3>
          <p>此设置随当前会话保存。</p>
        </div>
      </div>
      <div class="mode-control" role="radiogroup" aria-label="会话权限模式">
        <button
          v-for="(option, mode) in permissionModes"
          :key="mode"
          type="button"
          role="radio"
          :aria-checked="activeToolApprovalMode === mode"
          :class="{ active: activeToolApprovalMode === mode }"
          :disabled="isSavingToolSettings"
          @click="setMode(mode)"
        >
          {{ option.label }}
        </button>
      </div>
      <p class="mode-description">{{ permissionModes[activeToolApprovalMode].description }}</p>
      <p class="priority-copy">禁止规则和工作区边界始终生效，敏感操作保留确认。</p>
      <p v-if="toolSettingsError" class="inline-error" role="alert">
        {{ toolSettingsError }}
      </p>
    </section>

    <section class="settings-section scope-guide">
      <h3>授权范围</h3>
      <dl>
        <div>
          <dt>仅本次</dt>
          <dd>只对当前审批生效，不会保存为规则。</dd>
        </div>
        <div>
          <dt>此会话</dt>
          <dd>持久规则只作用于当前会话。</dd>
        </div>
        <div>
          <dt>此工作区</dt>
          <dd>持久规则作用于同一工作区下的会话。</dd>
        </div>
      </dl>
    </section>

    <section class="settings-section">
      <div class="section-heading">
        <div>
          <h3>权限规则</h3>
          <p>审批生成的规则为只读；手动调整请删除后重新创建。</p>
        </div>
        <button
          class="icon-action"
          type="button"
          title="刷新规则"
          aria-label="刷新规则"
          :disabled="isLoadingRules"
          @click="permissionAuditStore.loadRules"
        >
          <RefreshCw :class="{ spinning: isLoadingRules }" :size="15" />
        </button>
      </div>

      <p v-if="rulesError" class="inline-error" role="alert">
        {{ rulesError }}
        <button type="button" @click="permissionAuditStore.loadRules">手动重试</button>
      </p>
      <p v-if="ruleMutationError" class="inline-error" role="alert">
        {{ ruleMutationError }}
      </p>

      <div v-if="hasRules" class="rule-groups">
        <div v-for="group in ['conversation', 'workspace']" :key="group" class="rule-group">
          <h4>{{ group === 'conversation' ? '此会话' : '此工作区' }}</h4>
          <p
            v-if="(group === 'conversation' ? conversationRules : workspaceRules).length === 0"
            class="empty-copy"
          >
            暂无规则
          </p>
          <article
            v-for="rule in group === 'conversation' ? conversationRules : workspaceRules"
            :key="rule.id"
            class="rule-row"
            :class="{ highlighted: highlightedRuleId === rule.id }"
          >
            <div class="rule-main">
              <strong>{{ rule.toolName }}</strong>
              <code>{{ rule.subject }}</code>
              <span>
                {{ matchTypeLabel(rule.matchType) }} · {{ decisionLabel(rule.decision) }} ·
                {{ rule.createdFrom === 'user' ? '手动创建' : '审批生成' }}
              </span>
              <time :datetime="new Date(rule.createdAt).toISOString()">
                {{ formatTimestamp(rule.createdAt) }}
              </time>
            </div>
            <button
              class="icon-action danger"
              type="button"
              title="删除规则"
              aria-label="删除规则"
              :disabled="Boolean(deletingRuleId)"
              @click="pendingDeleteRule = rule"
            >
              <Trash2 :size="15" />
            </button>
          </article>
        </div>
      </div>
      <p v-else-if="!isLoadingRules" class="empty-copy">当前会话没有持久权限规则。</p>

      <form class="rule-form" @submit.prevent="submitRule">
        <h4>创建规则</h4>
        <div class="form-grid">
          <label>
            <span>范围</span>
            <select v-model="ruleDraft.scope">
              <option value="conversation">此会话</option>
              <option value="workspace" :disabled="!workspaceAvailable">此工作区</option>
            </select>
          </label>
          <label>
            <span>工具</span>
            <input v-model="ruleDraft.toolName" maxlength="64" placeholder="例如 read_file" />
          </label>
          <label class="wide-field">
            <span>规则对象</span>
            <input v-model="ruleDraft.subject" placeholder="相对路径或明确规则对象" />
          </label>
          <label>
            <span>匹配</span>
            <select v-model="ruleDraft.matchType">
              <option value="literal">精确匹配</option>
              <option value="glob">通配匹配</option>
            </select>
          </label>
          <label>
            <span>决策</span>
            <select v-model="ruleDraft.decision">
              <option value="allow">允许</option>
              <option value="ask">询问</option>
              <option value="deny">拒绝</option>
            </select>
          </label>
        </div>
        <p v-if="!workspaceAvailable" class="field-help">
          当前会话未绑定工作区，因此工作区范围暂不可用。
        </p>
        <p v-if="createRuleError" class="inline-error" role="alert">{{ createRuleError }}</p>
        <button
          class="primary-action"
          type="submit"
          :disabled="isCreatingRule || Boolean(deletingRuleId)"
        >
          <LoaderCircle v-if="isCreatingRule" class="spinning" :size="15" />
          <Plus v-else :size="15" />
          {{ isCreatingRule ? '创建中' : '创建规则' }}
        </button>
      </form>
    </section>

    <section class="settings-section">
      <div class="section-heading">
        <div>
          <h3>工具审计</h3>
          <p>仅展示安全元数据，不包含工具参数、命令、正文或绝对路径。</p>
        </div>
      </div>

      <form class="audit-filters" @submit.prevent="applyAuditFilters">
        <label>
          <span>会话</span>
          <select v-model="auditDraft.conversationScope">
            <option value="current">当前会话</option>
            <option value="all">全部会话</option>
          </select>
        </label>
        <label>
          <span>工具</span>
          <input v-model="auditDraft.toolName" maxlength="64" placeholder="工具名称" />
        </label>
        <label class="wide-field">
          <span>相对路径前缀</span>
          <input v-model="auditDraft.relativePath" placeholder="例如 src/components" />
        </label>
        <label>
          <span>状态</span>
          <select v-model="auditDraft.status">
            <option value="">全部状态</option>
            <option value="started">已开始</option>
            <option value="succeeded">已成功</option>
            <option value="failed">失败</option>
            <option value="denied">已拒绝</option>
            <option value="approved">已允许</option>
            <option value="expired">已过期</option>
          </select>
        </label>
        <label>
          <span>模式</span>
          <select v-model="auditDraft.mode">
            <option value="">全部模式</option>
            <option value="auto">完全自动</option>
            <option value="plan">计划模式</option>
          </select>
        </label>
        <label>
          <span>开始时间</span>
          <input v-model="auditDraft.createdFrom" type="datetime-local" />
        </label>
        <label>
          <span>结束时间</span>
          <input v-model="auditDraft.createdTo" type="datetime-local" />
        </label>
        <div class="filter-actions">
          <button type="button" @click="resetAuditFilters">重置</button>
          <button class="primary-action" type="submit" :disabled="isLoadingAudit">
            <RefreshCw :class="{ spinning: isLoadingAudit }" :size="15" />
            应用筛选
          </button>
        </div>
      </form>

      <p v-if="auditError" class="inline-error" role="alert">
        {{ auditError }}
        <button type="button" @click="applyAuditFilters">手动重试</button>
      </p>
      <p v-if="auditIntegrationUnavailable" class="integration-inline">集成未就绪</p>

      <div v-if="auditEvents.length" class="audit-list">
        <button
          v-for="event in auditEvents"
          :key="event.id"
          class="audit-row"
          type="button"
          @click="permissionAuditStore.selectAuditEvent(event.id)"
        >
          <span class="audit-time">{{ formatTimestamp(event.createdAt) }}</span>
          <strong>{{ event.toolName }}</strong>
          <span class="audit-path">{{ event.relativePath || '无相对路径' }}</span>
          <span class="audit-summary">
            <span>{{ auditModeLabels[event.mode] }} · {{ auditStatusLabel(event.status) }}</span>
            <span v-if="event.recordType === 'approval_decision'">
              授权范围：{{ decisionScopeLabel(event.decisionScope) }}
            </span>
            <span v-if="event.errorCode" class="audit-error">
              {{ errorCodeLabel(event.errorCode) }}
            </span>
          </span>
          <ChevronRight :size="15" />
        </button>
      </div>
      <p v-else-if="!isLoadingAudit && !auditError" class="empty-copy">没有匹配的审计记录。</p>

      <button
        v-if="hasMoreAudit"
        class="load-more"
        type="button"
        :disabled="isLoadingMoreAudit"
        @click="permissionAuditStore.loadMoreAudit"
      >
        <LoaderCircle v-if="isLoadingMoreAudit" class="spinning" :size="15" />
        {{ isLoadingMoreAudit ? '加载中' : '加载更多' }}
      </button>
    </section>
  </div>

  <aside v-if="selectedAuditEvent" class="audit-drawer" aria-label="审计详情">
    <header>
      <div>
        <strong>审计详情</strong><span>{{ selectedAuditEvent.toolName }}</span>
      </div>
      <button
        type="button"
        title="关闭详情"
        aria-label="关闭详情"
        @click="permissionAuditStore.selectAuditEvent(null)"
      >
        <X :size="16" />
      </button>
    </header>
    <dl>
      <div>
        <dt>时间</dt>
        <dd>{{ formatTimestamp(selectedAuditEvent.createdAt) }}</dd>
      </div>
      <div>
        <dt>记录类型</dt>
        <dd>
          {{ selectedAuditEvent.recordType === 'approval_decision' ? '审批决策' : '工具执行' }}
        </dd>
      </div>
      <div>
        <dt>状态</dt>
        <dd>{{ auditStatusLabel(selectedAuditEvent.status) }}</dd>
      </div>
      <div>
        <dt>模式</dt>
        <dd>{{ auditModeLabels[selectedAuditEvent.mode] }}</dd>
      </div>
      <div>
        <dt>决策</dt>
        <dd>{{ decisionLabel(selectedAuditEvent.decision) }}</dd>
      </div>
      <div>
        <dt>授权范围</dt>
        <dd>{{ decisionScopeLabel(selectedAuditEvent.decisionScope) }}</dd>
      </div>
      <div>
        <dt>相对路径</dt>
        <dd>{{ selectedAuditEvent.relativePath || '无' }}</dd>
      </div>
      <div>
        <dt>字节数</dt>
        <dd>{{ selectedAuditEvent.byteCount ?? '无' }}</dd>
      </div>
      <div>
        <dt>错误</dt>
        <dd>{{ errorCodeLabel(selectedAuditEvent.errorCode) }}</dd>
      </div>
      <div v-if="selectedAuditEvent.contentSha256" class="digest-row">
        <dt>内容摘要</dt>
        <dd>
          <code>{{ selectedAuditEvent.contentSha256 }}</code>
        </dd>
        <button type="button" @click="copyDigest(selectedAuditEvent)">
          <Copy :size="14" />{{ copiedDigestId === selectedAuditEvent.id ? '已复制' : '复制' }}
        </button>
      </div>
    </dl>
  </aside>

  <div v-if="pendingDeleteRule" class="confirm-layer" role="presentation">
    <section
      ref="deleteDialog"
      class="confirm-dialog"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="delete-rule-title"
    >
      <h3 id="delete-rule-title">删除权限规则？</h3>
      <p>
        将删除“{{ ruleScopeLabel(pendingDeleteRule.scope) }}”中的 {{ pendingDeleteRule.toolName }}
        规则。该操作不会自动创建替代规则。
      </p>
      <div>
        <button type="button" :disabled="Boolean(deletingRuleId)" @click="pendingDeleteRule = null">
          取消
        </button>
        <button
          class="danger-action"
          type="button"
          :disabled="Boolean(deletingRuleId)"
          @click="confirmDeleteRule"
        >
          <LoaderCircle v-if="deletingRuleId" class="spinning" :size="15" />
          {{ deletingRuleId ? '删除中' : '确认删除' }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.permission-audit-panel {
  display: grid;
  min-height: 0;
  gap: 0;
  overflow: auto;
}
.settings-section {
  display: grid;
  gap: 14px;
  min-width: 0;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  padding: 20px 22px;
}
.section-heading {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
h3,
h4,
p,
dl,
dd {
  margin: 0;
}
h3 {
  color: var(--ui-text);
  font-size: 15px;
}
h4 {
  color: var(--ui-text);
  font-size: 12px;
}
.section-heading p,
.field-help,
.priority-copy,
.empty-copy {
  margin-top: 5px;
  color: var(--ui-subtle);
  font-size: 11px;
  line-height: 1.55;
}
.degraded-notice,
.integration-inline {
  margin: 16px 22px 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.25);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-accent);
  padding: 10px 12px;
  font-size: 12px;
  line-height: 1.55;
}
.mode-control {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 4px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  border-radius: 8px;
  background: var(--ui-bg);
  padding: 4px;
}
.mode-control button {
  min-height: 34px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
}
.mode-control button.active {
  background: rgba(var(--ui-accent-rgb), 0.2);
  color: var(--ui-accent);
}
.mode-control button:disabled,
button:disabled {
  cursor: not-allowed;
  opacity: 0.48;
}
.mode-description {
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.65;
}
.scope-guide dl {
  display: grid;
  gap: 8px;
}
.scope-guide dl > div {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 10px;
  font-size: 12px;
  line-height: 1.5;
}
.scope-guide dt {
  color: var(--ui-accent);
  font-weight: 700;
}
.scope-guide dd {
  color: var(--ui-muted);
}
.icon-action {
  display: grid;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.22);
  border-radius: 7px;
  background: rgba(var(--ui-accent-rgb), 0.06);
  color: var(--ui-accent);
  cursor: pointer;
}
.icon-action.danger {
  color: var(--ui-danger);
}
.rule-groups,
.rule-group {
  display: grid;
  gap: 8px;
}
.rule-row {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr) 32px;
  align-items: start;
  gap: 8px;
  border-left: 2px solid rgba(var(--ui-accent-rgb), 0.28);
  padding: 8px 0 8px 10px;
}
.rule-row.highlighted {
  border-color: var(--ui-accent);
  background: rgba(var(--ui-accent-rgb), 0.06);
}
.rule-main {
  display: grid;
  min-width: 0;
  gap: 4px;
}
.rule-main strong {
  color: var(--ui-text);
  font-size: 12px;
}
.rule-main code,
.digest-row code {
  overflow-wrap: anywhere;
  color: var(--ui-muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
}
.rule-main span,
.rule-main time {
  color: var(--ui-subtle);
  font-size: 10px;
}
.rule-form,
.audit-filters {
  display: grid;
  gap: 12px;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.12);
  padding-top: 14px;
}
.form-grid,
.audit-filters {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.form-grid {
  display: grid;
  gap: 10px;
}
label {
  display: grid;
  min-width: 0;
  gap: 6px;
}
label > span {
  color: var(--ui-muted);
  font-size: 11px;
  font-weight: 700;
}
.wide-field,
.filter-actions {
  grid-column: 1 / -1;
}
input,
select {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 36px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 7px;
  background: var(--ui-bg);
  color: var(--ui-text);
  outline: none;
  padding: 0 9px;
}
input:focus,
select:focus {
  border-color: rgba(var(--ui-accent-rgb), 0.65);
}
.primary-action,
.filter-actions button,
.load-more,
.inline-error button,
.digest-row button,
.confirm-dialog button {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 7px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-accent);
  cursor: pointer;
  padding: 0 11px;
}
.primary-action {
  justify-self: start;
  background: var(--ui-accent);
  color: var(--ui-bg);
  font-weight: 700;
}
.filter-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.inline-error {
  color: var(--ui-danger);
  font-size: 11px;
  line-height: 1.55;
}
.inline-error button {
  min-height: 26px;
  margin-left: 6px;
  padding: 0 7px;
  font-size: 10px;
}
.audit-list {
  display: grid;
  gap: 2px;
}
.audit-row {
  display: grid;
  min-width: 0;
  min-height: 54px;
  grid-template-columns: 110px 92px minmax(0, 1fr) 105px 16px;
  align-items: center;
  gap: 8px;
  border: 0;
  border-bottom: 1px solid rgba(var(--ui-text-rgb), 0.06);
  background: transparent;
  color: var(--ui-subtle);
  cursor: pointer;
  padding: 7px 4px;
  text-align: left;
}
.audit-row:hover {
  background: rgba(var(--ui-accent-rgb), 0.06);
}
.audit-row strong {
  overflow: hidden;
  color: var(--ui-text);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.audit-row span {
  min-width: 0;
  font-size: 10px;
}
.audit-summary {
  display: grid;
  gap: 2px;
}
.audit-error {
  color: var(--ui-danger);
}
.audit-path {
  overflow-wrap: anywhere;
}
.audit-time {
  color: var(--ui-subtle);
}
.load-more {
  justify-self: center;
}
.integration-state {
  display: grid;
  min-height: 320px;
  place-content: center;
  justify-items: center;
  gap: 8px;
  color: var(--ui-accent);
  padding: 24px;
  text-align: center;
}
.integration-state p {
  color: var(--ui-subtle);
  font-size: 12px;
}
.audit-drawer {
  position: absolute;
  inset: 0 0 0 auto;
  z-index: 4;
  display: grid;
  width: min(390px, 92%);
  min-width: 0;
  grid-template-rows: auto minmax(0, 1fr);
  border-left: 1px solid rgba(var(--ui-accent-rgb), 0.25);
  background: var(--ui-bg);
  box-shadow: -18px 0 42px rgba(0, 0, 0, 0.34);
}
.audit-drawer header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  padding: 18px;
}
.audit-drawer header div {
  display: grid;
  gap: 4px;
}
.audit-drawer header span {
  color: var(--ui-subtle);
  font-size: 11px;
}
.audit-drawer header button {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border: 0;
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.05);
  color: var(--ui-text);
  cursor: pointer;
}
.audit-drawer dl {
  display: grid;
  align-content: start;
  gap: 0;
  overflow: auto;
  padding: 12px 18px;
}
.audit-drawer dl > div {
  display: grid;
  min-width: 0;
  grid-template-columns: 84px minmax(0, 1fr);
  gap: 10px;
  border-bottom: 1px solid rgba(var(--ui-text-rgb), 0.05);
  padding: 11px 0;
}
.audit-drawer dt,
.audit-drawer dd {
  color: var(--ui-subtle);
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.audit-drawer dd {
  color: var(--ui-text);
}
.digest-row button {
  grid-column: 2;
  justify-self: start;
  min-height: 28px;
  margin-top: 4px;
}
.confirm-layer {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: grid;
  place-items: center;
  background: rgba(4, 5, 8, 0.66);
  padding: 20px;
}
.confirm-dialog {
  display: grid;
  width: min(400px, 100%);
  gap: 12px;
  border: 1px solid rgba(var(--ui-danger-rgb), 0.28);
  border-radius: 8px;
  background: var(--ui-bg);
  color: var(--ui-text);
  padding: 18px;
}
.confirm-dialog p {
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.6;
}
.confirm-dialog > div {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.confirm-dialog .danger-action {
  border-color: rgba(var(--ui-danger-rgb), 0.45);
  background: rgba(var(--ui-danger-rgb), 0.12);
  color: var(--ui-danger);
}
.spinning {
  animation: spin 800ms linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (max-width: 700px) {
  .settings-section {
    padding-right: 16px;
    padding-left: 16px;
  }
  .form-grid,
  .audit-filters {
    grid-template-columns: minmax(0, 1fr);
  }
  .wide-field,
  .filter-actions {
    grid-column: auto;
  }
  .audit-row {
    grid-template-columns: minmax(0, 1fr) 16px;
    gap: 4px 8px;
  }
  .audit-row > *:not(svg) {
    grid-column: 1;
  }
  .audit-row > svg {
    grid-column: 2;
    grid-row: 1 / 5;
  }
}
</style>
