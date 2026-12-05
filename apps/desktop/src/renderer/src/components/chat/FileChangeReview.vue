<script setup lang="ts">
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  FileDiff,
  FilePlus2,
  LoaderCircle,
  RefreshCcw,
  RotateCcw,
  X
} from '@lucide/vue'
import { computed, nextTick, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { useFileChangesStore } from '../../stores/fileChanges'
import { useTerminalJobsStore } from '../../stores/terminalJobs'
import type {
  AgentFileChange,
  FileChangeDecision,
  FileSnapshotMeta
} from '../../stores/fileChanges'

import LineDiffView from './LineDiffView.vue'
import { lineDiff } from '../../lib/lineDiff'

const chatStore = useChatStore()
const fileChangesStore = useFileChangesStore()
const terminalJobsStore = useTerminalJobsStore()
const { activeApprovals, activeConversationId, activePersistedConversationId } =
  storeToRefs(chatStore)
const { jobs: activeCommandJobs } = storeToRefs(terminalJobsStore)
const {
  activeChanges,
  activeToolSteps,
  decisionErrors,
  decisionLoadingIds,
  detailErrors,
  detailLoadingIds,
  detailsById,
  discoveryError,
  integrationStatus,
  isBulkUpdating,
  isLoadingList,
  listError,
  recoveryRequiredRuns,
  summary
} = storeToRefs(fileChangesStore)

const isOpen = ref(true)
const expandedIds = ref<string[]>([])
const changesByRun = computed(() => {
  const groups = new Map<string, AgentFileChange[]>()
  for (const change of activeChanges.value) {
    groups.set(change.runId, [...(groups.get(change.runId) ?? []), change])
  }
  return [...groups.entries()].map(([runId, changes]) => ({ runId, changes }))
})
const diffStats = computed(() =>
  Object.fromEntries(
    Object.entries(detailsById.value)
      .filter(
        ([, detail]) =>
          detail.diffAvailable && detail.beforeContent !== null && detail.afterContent !== null
      )
      .map(([id, detail]) => [id, lineDiff(detail.beforeContent || '', detail.afterContent || '')])
  )
)
watch(
  [() => fileChangesStore.focusPath, activeChanges],
  async ([path]) => {
    if (!path) return
    const change = activeChanges.value.find(
      (item) => !item.projectTitle && item.relativePath === path
    )
    if (!change) return
    isOpen.value = true
    if (!expandedIds.value.includes(change.id)) await toggleDetail(change)
    await nextTick()
    document.getElementById(`change-${change.id}`)?.scrollIntoView({ block: 'nearest' })
    fileChangesStore.focusPath = ''
  },
  { immediate: true }
)
const recoveryMessage = computed(
  () =>
    `检测到 ${recoveryRequiredRuns.value.length} 个运行的文件修改记录需要后端恢复，未生成虚假的待确认项。`
)

watch(
  activePersistedConversationId,
  (conversationId) => {
    expandedIds.value = []
    void fileChangesStore.activateConversation(conversationId)
  },
  { immediate: true }
)

watch(
  [activeApprovals, activeCommandJobs],
  ([approvals, jobs]) => {
    const conversationId = activeConversationId.value
    for (const runId of new Set([
      ...approvals.map((approval) => approval.runId),
      ...jobs.map((job) => job.runId).filter((runId): runId is string => Boolean(runId))
    ])) {
      void fileChangesStore.registerRun(runId, conversationId, true)
    }
  },
  { deep: true, immediate: true }
)

async function toggleDetail(change: AgentFileChange): Promise<void> {
  if (expandedIds.value.includes(change.id)) {
    expandedIds.value = expandedIds.value.filter((id) => id !== change.id)
    return
  }
  expandedIds.value = [...expandedIds.value, change.id]
  await fileChangesStore.loadChangeDetail(change.runId, change.id)
}

async function decide(change: AgentFileChange, decision: FileChangeDecision): Promise<void> {
  const conversationId = activeConversationId.value
  const revision = change.revision
  await fileChangesStore.decideChange(change, decision)
  if (conversationId !== activeConversationId.value) return
  const updated = activeChanges.value.find((item) => item.id === change.id)
  if (
    updated &&
    updated.revision > revision &&
    updated.status === decision &&
    !decisionErrors.value[change.id]
  )
    await continueWaitingRun(change.runId)
}

async function decideRun(
  runId: string,
  changes: AgentFileChange[],
  decision: FileChangeDecision
): Promise<void> {
  const conversationId = activeConversationId.value
  const revisions = new Map(changes.map((change) => [change.id, change.revision]))
  await fileChangesStore.decideBulk(runId, changes, decision)
  if (conversationId !== activeConversationId.value) return
  if (
    activeChanges.value.some(
      (item) =>
        item.runId === runId &&
        item.status === decision &&
        item.revision > (revisions.get(item.id) ?? item.revision) &&
        !decisionErrors.value[item.id]
    )
  )
    await continueWaitingRun(runId)
}

async function continueWaitingRun(runId: string): Promise<void> {
  await chatStore.continueAgentRunAfterFileDecision(runId)
}

function refreshReview(): void {
  expandedIds.value = []
  void fileChangesStore.refreshActiveRuns()
}

function isExpanded(changeId: string): boolean {
  return expandedIds.value.includes(changeId)
}

function isBusy(changeId: string): boolean {
  return decisionLoadingIds.value.includes(changeId)
}

function canDecide(change: AgentFileChange, decision: FileChangeDecision): boolean {
  if (!change.actionable || change.blockedByChangeId) return false
  if (decision === 'accepted') return change.status === 'pending'
  if (!hasRecoverableSnapshots(change)) return false
  return decision === 'rejected' ? change.status === 'pending' : change.status === 'accepted'
}

function hasRecoverableSnapshots(change: AgentFileChange): boolean {
  return isSafeSnapshot(change.after) && (!change.before.exists || isSafeSnapshot(change.before))
}

function isSafeSnapshot(snapshot: FileSnapshotMeta): boolean {
  return !snapshot.binary && !snapshot.truncated && snapshot.contentAvailable
}

function unsafeReason(change: AgentFileChange): string {
  if (change.before.binary || change.after.binary) return '二进制快照不可审查或恢复。'
  if (change.before.truncated || change.after.truncated) return '快照内容已截断，不提供误导性差异。'
  if (!change.after.contentAvailable || (change.before.exists && !change.before.contentAvailable)) {
    return '完整正文不可用，无法安全审查或恢复。'
  }
  return ''
}

function statusLabel(status: AgentFileChange['status']): string {
  return { pending: '待确认', accepted: '已接受', rejected: '已拒绝', reverted: '已撤销' }[status]
}

function stepStatusLabel(status: 'running' | 'succeeded' | 'failed'): string {
  return { running: '执行中', succeeded: '已完成', failed: '失败' }[status]
}
</script>

<template>
  <section
    v-if="
      summary.total ||
      activeToolSteps.length ||
      recoveryRequiredRuns.length ||
      listError ||
      discoveryError ||
      integrationStatus === 'not_ready'
    "
    class="review-panel"
    aria-label="文件修改审查"
  >
    <header class="review-header">
      <button type="button" aria-label="展开或折叠文件修改审查" @click="isOpen = !isOpen">
        <ChevronDown v-if="isOpen" :size="15" />
        <ChevronRight v-else :size="15" />
      </button>
      <FileDiff :size="17" />
      <div>
        <strong>文件修改审查</strong>
        <span>{{ summary.total }} 个文件 · {{ summary.pending }} 个待确认</span>
      </div>
      <button
        type="button"
        aria-label="刷新文件修改记录"
        title="刷新文件修改记录"
        :disabled="isLoadingList"
        @click="refreshReview"
      >
        <LoaderCircle v-if="isLoadingList" class="spin" :size="15" />
        <RefreshCcw v-else :size="15" />
      </button>
    </header>

    <div v-if="isOpen" class="review-content">
      <p v-if="integrationStatus === 'not_ready'" class="review-warning" role="status">
        <AlertTriangle :size="15" />
        Business API 暂时无法提供文件修改审查，请稍后刷新重试。
      </p>
      <div v-if="discoveryError" class="review-error review-state-row" role="alert">
        <span>{{ discoveryError }}</span>
        <button type="button" :disabled="isLoadingList" @click="refreshReview">重试</button>
      </div>
      <p v-if="listError" class="review-error" role="alert">{{ listError }}</p>
      <div v-if="recoveryRequiredRuns.length" class="review-warning review-state-row" role="status">
        <span>{{ recoveryMessage }}</span>
        <button type="button" :disabled="isLoadingList" @click="refreshReview">重新检查</button>
      </div>

      <ol v-if="activeToolSteps.length" class="step-timeline" aria-label="工具步骤时间线">
        <li v-for="step in activeToolSteps" :key="step.id" :class="`status-${step.status}`">
          <span class="step-dot" />
          <div>
            <strong>{{ step.toolName }}</strong>
            <span v-if="step.relativePath">{{ step.relativePath }}</span>
            <small>{{ stepStatusLabel(step.status) }}</small>
            <p v-if="step.message">{{ step.message }}</p>
          </div>
        </li>
      </ol>

      <div v-for="group in changesByRun" :key="group.runId" class="run-group">
        <div class="run-summary">
          <span>本轮 {{ group.changes.length }} 个文件</span>
          <div>
            <button
              type="button"
              :disabled="isBulkUpdating"
              @click="decideRun(group.runId, group.changes, 'accepted')"
            >
              全部接受
            </button>
            <button
              type="button"
              :disabled="isBulkUpdating"
              @click="decideRun(group.runId, group.changes, 'rejected')"
            >
              全部拒绝
            </button>
            <button
              type="button"
              :disabled="isBulkUpdating"
              @click="decideRun(group.runId, group.changes, 'reverted')"
            >
              撤销已接受
            </button>
          </div>
        </div>

        <article
          v-for="change in group.changes"
          :id="`change-${change.id}`"
          :key="change.id"
          class="change-item"
        >
          <button class="change-heading" type="button" @click="toggleDetail(change)">
            <ChevronDown v-if="isExpanded(change.id)" :size="14" />
            <ChevronRight v-else :size="14" />
            <FilePlus2 v-if="!change.before.exists" :size="15" />
            <FileDiff v-else :size="15" />
            <span :title="change.relativePath">
              {{ change.projectTitle ? `${change.projectTitle} · ` : '' }}{{ change.relativePath }}
            </span>
            <small v-if="diffStats[change.id]" class="diff-count"
              ><b>+{{ diffStats[change.id].added }}</b> /
              <i>−{{ diffStats[change.id].removed }}</i></small
            >
            <small :class="`status-${change.status}`">{{ statusLabel(change.status) }}</small>
          </button>

          <p v-if="change.blockedByChangeId" class="blocked-note">
            存在更新的同路径修改，当前项不可操作。
          </p>
          <p v-if="unsafeReason(change)" class="blocked-note">{{ unsafeReason(change) }}</p>
          <p v-if="decisionErrors[change.id]" class="review-error">
            {{ decisionErrors[change.id] }}
          </p>

          <div class="change-actions">
            <button
              v-if="change.status === 'pending'"
              type="button"
              :disabled="!canDecide(change, 'accepted') || isBusy(change.id)"
              @click="decide(change, 'accepted')"
            >
              <Check :size="14" />接受
            </button>
            <button
              v-if="change.status === 'pending'"
              type="button"
              class="danger"
              :disabled="!canDecide(change, 'rejected') || isBusy(change.id)"
              @click="decide(change, 'rejected')"
            >
              <X :size="14" />拒绝
            </button>
            <button
              v-if="change.status === 'accepted'"
              type="button"
              :disabled="!canDecide(change, 'reverted') || isBusy(change.id)"
              @click="decide(change, 'reverted')"
            >
              <RotateCcw :size="14" />撤销
            </button>
          </div>

          <div v-if="isExpanded(change.id)" class="change-detail">
            <div v-if="detailLoadingIds.includes(change.id)" class="detail-state">
              <LoaderCircle class="spin" :size="18" />正在按需加载正文...
            </div>
            <p v-else-if="detailErrors[change.id]" class="review-error">
              {{ detailErrors[change.id] }}
            </p>
            <div v-else-if="unsafeReason(change)" class="safe-placeholder">
              <AlertTriangle :size="20" />
              <strong>无法安全展示差异</strong>
              <p>{{ unsafeReason(change) }}</p>
            </div>
            <LineDiffView
              v-else-if="detailsById[change.id]?.diffAvailable"
              :path="change.relativePath"
              :before="detailsById[change.id].beforeContent || ''"
              :after="detailsById[change.id].afterContent || ''"
            />
            <p v-else class="safe-placeholder">该版本没有完整差异正文。</p>
          </div>
        </article>
      </div>

      <p
        v-if="
          !isLoadingList &&
          !activeChanges.length &&
          !activeToolSteps.length &&
          !recoveryRequiredRuns.length &&
          integrationStatus !== 'not_ready'
        "
        class="review-empty"
      >
        当前会话暂无可审查的文件修改。
      </p>
    </div>
  </section>
</template>

<style scoped>
.diff-count {
  white-space: nowrap;
}
.diff-count b {
  color: var(--ui-success);
  font-weight: 500;
}
.diff-count i {
  color: var(--ui-danger);
  font-style: normal;
}
.review-panel {
  border: 1px solid rgba(var(--ui-info-rgb), 0.24);
  border-radius: 8px;
  background: rgba(var(--ui-info-rgb), 0.055);
}
.review-header {
  display: grid;
  min-width: 0;
  grid-template-columns: 30px 22px minmax(0, 1fr) 30px;
  align-items: center;
  gap: 6px;
  padding: 9px 10px;
}
.review-header button {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--ui-info);
  cursor: pointer;
  padding: 0;
}
.review-header button:hover {
  background: rgba(var(--ui-info-rgb), 0.12);
}
.review-header > div {
  display: grid;
  min-width: 0;
  gap: 2px;
}
.review-header strong,
.review-header span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.review-header strong {
  color: var(--ui-text);
  font-size: 13px;
}
.review-header span {
  color: var(--ui-muted);
  font-size: 10px;
}
.review-content {
  display: grid;
  gap: 9px;
  border-top: 1px solid rgba(var(--ui-info-rgb), 0.16);
  padding: 10px;
}
.review-warning,
.review-error,
.blocked-note {
  margin: 0;
  border-radius: 7px;
  font-size: 11px;
  line-height: 1.45;
  padding: 7px 9px;
}
.review-warning {
  display: flex;
  gap: 7px;
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
}
.review-error,
.blocked-note {
  background: rgba(var(--ui-danger-rgb), 0.09);
  color: var(--ui-danger);
}
.review-state-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.review-state-row span {
  min-width: 0;
}
.review-state-row button {
  min-width: max-content;
  min-height: 26px;
  border: 1px solid currentColor;
  border-radius: 7px;
  background: transparent;
  color: inherit;
  cursor: pointer;
  padding: 0 8px;
  font-size: 10px;
}
.review-state-row button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}
.step-timeline {
  display: grid;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.step-timeline li {
  display: grid;
  grid-template-columns: 14px minmax(0, 1fr);
  gap: 7px;
}
.step-dot {
  width: 8px;
  height: 8px;
  margin-top: 5px;
  border-radius: 50%;
  background: var(--ui-accent);
}
.status-succeeded .step-dot {
  background: var(--ui-success);
}
.status-failed .step-dot {
  background: var(--ui-danger);
}
.step-timeline li > div {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  gap: 4px 8px;
}
.step-timeline strong,
.step-timeline span,
.step-timeline small {
  overflow: hidden;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.step-timeline strong {
  color: var(--ui-text);
}
.step-timeline span,
.step-timeline small {
  color: var(--ui-subtle);
}
.step-timeline p {
  width: 100%;
  margin: 0;
  color: var(--ui-danger);
  font-size: 11px;
}
.run-group {
  display: grid;
  gap: 7px;
}
.run-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ui-muted);
  font-size: 11px;
}
.run-summary > div {
  display: flex;
  gap: 5px;
}
.run-summary button,
.change-actions button {
  min-height: 28px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.22);
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.035);
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 8px;
  font-size: 10px;
}
.run-summary button:disabled,
.change-actions button:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}
.change-item {
  display: grid;
  gap: 7px;
  border-top: 1px solid rgba(var(--ui-info-rgb), 0.14);
  padding-top: 7px;
}
.change-heading {
  display: grid;
  min-width: 0;
  min-height: 32px;
  grid-template-columns: 16px 18px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 5px;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 0;
  text-align: left;
}
.change-heading span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.change-heading small {
  white-space: nowrap;
  border-radius: 999px;
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
  padding: 3px 7px;
  font-size: 9px;
}
.change-heading small.status-accepted {
  color: var(--ui-success);
}
.change-heading small.status-rejected,
.change-heading small.status-reverted {
  color: var(--ui-danger);
}
.change-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.change-actions button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.change-actions button.danger {
  color: var(--ui-danger);
}
.change-detail {
  min-width: 0;
}
.detail-state {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--ui-subtle);
  font-size: 11px;
  padding: 12px;
}
.before-after {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}
.before-after section {
  min-width: 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  border-radius: 7px;
  overflow: hidden;
}
.before-after h4 {
  margin: 0;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-muted);
  font-size: 10px;
  padding: 6px 8px;
}
.before-after pre {
  overflow: auto;
  max-height: 300px;
  margin: 0;
  background: var(--ui-bg);
  color: var(--ui-text);
  padding: 9px;
  font:
    11px/1.5 ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace;
  white-space: pre;
  user-select: text;
}
.before-after section > p {
  margin: 0;
  color: var(--ui-subtle);
  font-size: 11px;
  padding: 12px;
}
.safe-placeholder {
  display: grid;
  justify-items: center;
  gap: 6px;
  border: 1px dashed rgba(var(--ui-accent-rgb), 0.3);
  border-radius: 7px;
  color: var(--ui-accent);
  padding: 14px;
  text-align: center;
}
.safe-placeholder strong {
  font-size: 12px;
}
.safe-placeholder p,
.review-empty {
  margin: 0;
  color: var(--ui-subtle);
  font-size: 11px;
  line-height: 1.5;
}
.review-empty {
  text-align: center;
  padding: 14px;
}
.spin {
  animation: spin 900ms linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (max-width: 0px) {
  .before-after {
    grid-template-columns: 1fr;
  }
}

.review-panel {
  container-type: inline-size;
  width: 100%;
  max-width: 880px;
  margin-inline: auto;
  border-color: var(--ui-border);
  border-radius: 10px;
  background: var(--ui-surface);
}
@container (max-width: 580px) {
  .before-after {
    grid-template-columns: 1fr;
  }
}
</style>
