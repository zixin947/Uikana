<script setup lang="ts">
import {
  ArrowUp,
  MoreHorizontal,
  Mic,
  Check,
  ChevronsUpDown,
  Database,
  FileText,
  Folder,
  Gauge,
  ImagePlus,
  List,
  Layers3,
  LoaderCircle,
  Paperclip,
  Shield,
  ShieldAlert,
  ShieldCheck,
  SearchX,
  Sparkles,
  SlidersHorizontal,
  Square,
  Target,
  X
} from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import type { ContextLength, ToolApprovalMode } from '../../stores/chat'
import { useServicesStore } from '../../stores/services'
import { useSettingsStore } from '../../stores/settings'
import { useRagStore } from '../../stores/rag'
import { useExtensionsStore } from '../../stores/extensions'
import { useContextCompressionStore } from '../../stores/contextCompression'
import type { ContextCompressionStrategy } from '../../stores/contextCompression'

import { useInterfaceStore } from '../../stores/interface'
import FloatingPanel from '../layout/FloatingPanel.vue'
import ComposerInput from './ComposerInput.vue'
import RunInputComposer from './RunInputComposer.vue'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import { useRunOptionsStore } from '../../stores/runOptions'

const ui = useInterfaceStore()
const emit = defineEmits<{ rewind: [] }>()
function openVoiceSettings(): void {
  ui.settingsPage = 'voice'
  settingsStore.openSettings()
}
const isToolbarMenuOpen = ref(false)
const composerInput = ref<InstanceType<typeof ComposerInput> | null>(null)
const toolbarMoreRef = ref<HTMLElement | null>(null)

type EffortLevel = 'auto' | 'low' | 'medium' | 'high'

const chatStore = useChatStore()
const composerDrafts = useComposerDraftsStore()
const runOptions = useRunOptionsStore()
const activeDraft = computed(() => composerDrafts.get(chatStore.activeConversationId))
const teamProjects = computed(() => {
  const available = new Map<string, (typeof chatStore.conversations)[number]>()
  const current = chatStore.conversations.find((item) => item.id === chatStore.activeConversationId)
  const selected = activeDraft.value.runChoice?.teamProjectIds ?? []
  for (const item of chatStore.conversations) {
    if (!item.workspaceId || !item.workspacePath || item.workspaceId === current?.workspaceId)
      continue
    if (!available.has(item.workspaceId) || selected.includes(item.id))
      available.set(item.workspaceId, item)
  }
  return [...available.values()]
})

function toggleTeamProject(id: string, enabled: boolean): void {
  const current = activeDraft.value.runChoice?.teamProjectIds ?? []
  void chatStore.setRunChoice(
    'teamProjectIds',
    enabled ? [...current, id] : current.filter((item) => item !== id)
  )
}
const isReadingAttachments = ref(false)
const settingsStore = useSettingsStore()
const servicesStore = useServicesStore()
const ragStore = useRagStore()
const extensionsStore = useExtensionsStore()
const contextCompressionStore = useContextCompressionStore()
const {
  businessReady,
  canUseAi,
  readyCycle,
  snapshot: servicesSnapshot
} = storeToRefs(servicesStore)

const {
  activeContextLength,
  activeConversationId,
  activePersistedConversationId,
  activeGoalStatus,
  activeGoalText,
  activeGoalState,
  activePlan,
  activeRagEnabled,
  activeToolApprovalMode,
  canClearContext,
  contextFileError,
  draft,
  generatedTokenCount,
  generationStartedAt,
  isGenerating,
  activeInputRuns,
  inputHistoryPending,
  hasPendingAgentRun,
  isSelectingContextFile,
  isPreparingAttachments,
  isSavingToolSettings,
  pendingWorkspaceReferences,
  toolSettingsError,
  selectedContextFiles
} = storeToRefs(chatStore)
const {
  conversationError: ragConversationError,
  disableNextRetrieval,
  isSavingConversationSetting,
  retrievalsByRequestId,
  settings: ragSettings
} = storeToRefs(ragStore)
const {
  disabledSkillIds,
  enabledSkills,
  integrationUnavailable: extensionsUnavailable,
  isLoading: isLoadingExtensions,
  isLoadingOverrides,
  isSavingOverrides,
  loadError: extensionsLoadError,
  overridesKnown
} = storeToRefs(extensionsStore)
const { availableModels, settings } = storeToRefs(settingsStore)
const {
  activeActivity: activeCompressionActivity,
  autoEnabled: compressionAutoEnabled,
  integrationUnavailable: compressionIntegrationUnavailable,
  isLoading: isLoadingCompression,
  isManualCompressing,
  isSavingSettings: isSavingCompressionSettings,
  loadError: compressionLoadError,
  manualError: compressionManualError,
  recoveryNotice: compressionRecoveryNotice,
  memoryNotice: compressionMemoryNotice,
  reconciliationError: compressionReconciliationError,
  pollingStopped: compressionPollingStopped,
  isReconciling: isReconcilingCompression,
  settings: compressionSettings,
  settingsError: compressionSettingsError,
  strategy: compressionStrategy,
  summarizerModel: compressionSummarizerModel
} = storeToRefs(contextCompressionStore)

const isCollaborationMenuOpen = ref(false)
const isContextMenuOpen = ref(false)
const summaryFrom = ref('')
const summaryThrough = ref('')
const summaryBoundaries = computed(() =>
  chatStore.activeMessages
    .filter((message) => message.role === 'user' || message.role === 'assistant')
    .map((message, index) => ({
      id: message.id,
      label: `${index + 1}. ${message.role === 'user' ? '你' : 'Uikana'} · ${message.content.replace(/\s+/g, ' ').slice(0, 36)}`
    }))
)
watch(isContextMenuOpen, (open) => {
  if (open) {
    summaryFrom.value = ''
    summaryThrough.value = ''
  }
})
const isPlanModeEnabled = ref(false)
const isGoalModeEnabled = ref(false)
const goalPlannerModel = ref('')
const isModelMenuOpen = ref(false)
const isEffortMenuOpen = ref(false)
const isSkillMenuOpen = ref(false)
const effortLevel = ref<EffortLevel>('high')
const effortLevels: EffortLevel[] = ['auto', 'low', 'medium', 'high']
const contextLengthOptions: ContextLength[] = [0, 5, 10, 15, 20, 'infinite']
const compressionStrategyOptions: ContextCompressionStrategy[] = [
  'hierarchical',
  'sliding_window',
  'hybrid'
]
const collaborationButtonRef = ref<HTMLElement | null>(null)
const collaborationPopoverRef = ref<HTMLElement | null>(null)
const contextMenuRef = ref<HTMLElement | null>(null)
const modelMenuRef = ref<HTMLElement | null>(null)
const effortMenuRef = ref<HTMLElement | null>(null)
const skillMenuRef = ref<HTMLElement | null>(null)
const generationNow = ref(Date.now())
let generationTimer: number | null = null

const modelLabel = computed(() => settings.value.model || 'deepseek-chat')
const modelOptions = computed(() => {
  return [...new Set([settings.value.model, ...availableModels.value].filter(Boolean))]
})
const compressionModelOptions = computed(() => [
  ...new Set(
    [compressionSummarizerModel.value, ...modelOptions.value].filter((model): model is string =>
      Boolean(model)
    )
  )
])
const canSend = computed(
  () =>
    Boolean(
      draft.value.trim() ||
      selectedContextFiles.value.length ||
      pendingWorkspaceReferences.value.length ||
      activeDraft.value.snapshots.length ||
      activeDraft.value.images.length ||
      activeDraft.value.tools.length
    ) &&
    Boolean(activePersistedConversationId.value) &&
    canUseAi.value &&
    !isReadingAttachments.value &&
    !isSelectingContextFile.value &&
    !isPreparingAttachments.value &&
    !hasPendingAgentRun.value &&
    !inputHistoryPending.value &&
    !isSavingToolSettings.value &&
    !isSavingConversationSetting.value &&
    !isSavingOverrides.value &&
    !isManualCompressing.value
)
const contextLengthLabel = computed(() => formatContextLength(activeContextLength.value))
const activeRagRetrieval = computed(() => {
  return Object.values(retrievalsByRequestId.value)
    .filter((item) => item.conversationId === activeConversationId.value)
    .at(-1)
})
const selectedSkillIds = computed(() => [
  ...new Set([
    ...extensionsStore.selectedSkillIds(activeConversationId.value),
    ...activeDraft.value.skillIds
  ])
])
const selectedSkills = computed(() =>
  selectedSkillIds.value.map(
    (id) =>
      enabledSkills.value.find((skill) => skill.id === id) || {
        id,
        name: '不可用的 Skill（可移除）'
      }
  )
)
const availableSkills = computed(() =>
  enabledSkills.value.filter((skill) => !disabledSkillIds.value.includes(skill.id))
)
const generationElapsedSeconds = computed(() => {
  if (!generationStartedAt.value) {
    return 0
  }

  return Math.max(0, Math.floor((generationNow.value - generationStartedAt.value) / 1000))
})

// 生成中启动计时器，结束后立即清理，避免后台一直刷新。
watch(
  isGenerating,
  (value) => {
    stopGenerationTimer()

    if (!value) {
      return
    }

    generationNow.value = Date.now()
    generationTimer = window.setInterval(() => {
      generationNow.value = Date.now()
    }, 1000)
  },
  {
    immediate: true
  }
)

watch(canUseAi, (ready) => {
  if (!ready) {
    isCollaborationMenuOpen.value = false
    isContextMenuOpen.value = false
    isModelMenuOpen.value = false
    isEffortMenuOpen.value = false
    isSkillMenuOpen.value = false
  }
})

watch(
  [businessReady, readyCycle, () => servicesSnapshot.value?.generation ?? 0],
  ([ready, cycle, serviceGeneration]) => {
    void extensionsStore.syncServiceState(ready, cycle, serviceGeneration)
  },
  { immediate: true }
)

watch(
  [activePersistedConversationId, businessReady],
  ([conversationId, ready]) => {
    if (ready) void extensionsStore.activateConversationOverrides(conversationId, true)
  },
  { immediate: true }
)

watch(
  activeConversationId,
  () => {
    ragStore.cancelConversationSetting()
    ragStore.setDisableNextRetrieval(false)
  },
  { flush: 'sync' }
)

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('keydown', handleDocumentKeydown)
})

onBeforeUnmount(() => {
  stopGenerationTimer()
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('keydown', handleDocumentKeydown)
})

// 发送当前输入框内容。
function handleSend(): void {
  if (draft.value.trim() === '/rewind' && !isGenerating.value && !hasPendingAgentRun.value) {
    draft.value = ''
    emit('rewind')
    return
  }
  if (
    !canUseAi.value ||
    !canSend.value ||
    isSavingToolSettings.value ||
    isSavingConversationSetting.value ||
    isSavingOverrides.value ||
    isManualCompressing.value
  ) {
    return
  }

  const collaborationMode = isPlanModeEnabled.value
    ? 'plan'
    : isGoalModeEnabled.value
      ? 'goal'
      : 'chat'
  chatStore.sendDraft({ collaborationMode, goalPlannerModel: goalPlannerModel.value || undefined })
  if (collaborationMode === 'plan') {
    isPlanModeEnabled.value = false
  }
  if (collaborationMode === 'goal') {
    isGoalModeEnabled.value = false
  }
}

// Plan 与 Goal 属于同一协作方式轴，切换时保持互斥。
function togglePlanMode(): void {
  isPlanModeEnabled.value = !isPlanModeEnabled.value
  if (isPlanModeEnabled.value) {
    isGoalModeEnabled.value = false
  }
}

function toggleGoalMode(): void {
  isGoalModeEnabled.value = !isGoalModeEnabled.value
  if (isGoalModeEnabled.value) {
    isPlanModeEnabled.value = false
  }
}

function clearGoal(): void {
  chatStore.clearGoal()
}

function confirmGoalCompleted(): void {
  chatStore.confirmGoalCompleted()
}

function resumeGoal(): void {
  chatStore.resumeGoal()
}

function goalStatusLabel(): string {
  if (activeGoalStatus.value === 'waiting_confirmation') return '待确认'
  if (activeGoalStatus.value === 'blocked') return '阻塞'
  if (activeGoalStatus.value === 'completed') return '已完成'
  return '进行中'
}

function evidenceKindLabel(kind: string): string {
  if (kind === 'verification') return '验证'
  if (kind === 'diff') return 'Diff'
  if (kind === 'files') return '文件'
  return '手动'
}

// 通过主进程打开系统文件选择器，并添加一个文本文件快照。
function handleSelectContextFile(): void {
  chatStore.selectContextFile()
}

// 移除待发送的文件快照，不会修改或删除磁盘原文件。
function handleRemoveContextFile(id?: string): void {
  chatStore.removeContextFile(id)
}

function handleRemoveWorkspaceReference(path: string, kind: 'file' | 'directory'): void {
  chatStore.removeWorkspaceReference(path, kind)
}

function toggleConversationRag(): void {
  if (
    !canUseAi.value ||
    ragSettings.value?.enabled === false ||
    isGenerating.value ||
    isSavingConversationSetting.value
  )
    return
  void chatStore.updateRagEnabled(!activeRagEnabled.value)
}

function toggleDisableNextRetrieval(): void {
  if (
    !canUseAi.value ||
    !activeRagEnabled.value ||
    ragSettings.value?.enabled === false ||
    isGenerating.value
  )
    return
  ragStore.setDisableNextRetrieval(!disableNextRetrieval.value)
}

// 使用紧凑格式展示文件大小。
function formatFileSize(size: number): string {
  return size < 1024 ? `${size} B` : `${(size / 1024).toFixed(1)} KB`
}

// 停止当前正在进行的流式生成。
function handleStopGeneration(): void {
  chatStore.stopGeneration()
}

// 切换询问 / 自动 / Yolo 模式的选中态。
async function setApprovalMode(mode: ToolApprovalMode): Promise<void> {
  if (
    !canUseAi.value ||
    mode === activeToolApprovalMode.value ||
    isSavingToolSettings.value ||
    isGenerating.value
  ) {
    return
  }

  await chatStore.updateToolApprovalMode(mode)
}

// 打开或关闭协作方式浮层。
function toggleCollaborationMenu(): void {
  isCollaborationMenuOpen.value = !isCollaborationMenuOpen.value

  if (isCollaborationMenuOpen.value) {
    isContextMenuOpen.value = false
    isModelMenuOpen.value = false
    isEffortMenuOpen.value = false
    isSkillMenuOpen.value = false
  }
}

// 打开或关闭上下文设置浮层。
function toggleContextMenu(): void {
  isContextMenuOpen.value = !isContextMenuOpen.value

  if (isContextMenuOpen.value) {
    isCollaborationMenuOpen.value = false
    isModelMenuOpen.value = false
    isEffortMenuOpen.value = false
    isSkillMenuOpen.value = false
  }
}

// 更新当前会话的上下文长度。
function setContextLength(length: ContextLength): void {
  chatStore.updateContextLength(length)
}

async function setCompressionStrategy(strategy: ContextCompressionStrategy): Promise<void> {
  if (
    !compressionSettings.value ||
    strategy === compressionStrategy.value ||
    isSavingCompressionSettings.value ||
    isManualCompressing.value
  ) {
    return
  }
  await contextCompressionStore.saveSettings({
    strategy,
    autoEnabled: compressionAutoEnabled.value,
    summarizerModel: compressionSummarizerModel.value
  })
}

async function toggleCompressionAuto(): Promise<void> {
  if (
    !compressionSettings.value ||
    isSavingCompressionSettings.value ||
    isManualCompressing.value
  ) {
    return
  }
  await contextCompressionStore.saveSettings({
    strategy: compressionStrategy.value,
    autoEnabled: !compressionAutoEnabled.value,
    summarizerModel: compressionSummarizerModel.value
  })
}

async function setCompressionModel(event: Event): Promise<void> {
  if (
    !compressionSettings.value ||
    isSavingCompressionSettings.value ||
    isManualCompressing.value
  ) {
    return
  }
  const value = (event.target as HTMLSelectElement).value || null
  if (value === compressionSummarizerModel.value) return
  await contextCompressionStore.saveSettings({
    strategy: compressionStrategy.value,
    autoEnabled: compressionAutoEnabled.value,
    summarizerModel: value
  })
}

// 在当前最后一条消息后切换上下文分隔线。
function handleClearContext(): void {
  chatStore.clearContextAfterLatestMessage()
  isContextMenuOpen.value = false
}

function formatContextLength(length: ContextLength): string {
  return length === 'infinite' ? '全部' : `${length} 条`
}

function formatCompressionStrategy(strategy: ContextCompressionStrategy): string {
  const labels: Record<ContextCompressionStrategy, string> = {
    hierarchical: '分层摘要',
    sliding_window: '滑动窗口',
    hybrid: '混合策略'
  }
  return labels[strategy]
}

// 打开或关闭模型选择浮层。
function toggleModelMenu(): void {
  isModelMenuOpen.value = !isModelMenuOpen.value

  if (isModelMenuOpen.value) {
    isCollaborationMenuOpen.value = false
    isContextMenuOpen.value = false
    isEffortMenuOpen.value = false
    isSkillMenuOpen.value = false
  }
}

// 切换当前模型并立即保存，确保下一条消息和下次启动都使用该模型。
function setModel(model: string): void {
  if (!canUseAi.value) return
  settingsStore.updateModel(model)
  isModelMenuOpen.value = false
  settingsStore.saveSettings()
}

// 打开或关闭推理力度浮层。
function toggleEffortMenu(): void {
  isEffortMenuOpen.value = !isEffortMenuOpen.value

  if (isEffortMenuOpen.value) {
    isCollaborationMenuOpen.value = false
    isContextMenuOpen.value = false
    isModelMenuOpen.value = false
    isSkillMenuOpen.value = false
  }
}

function toggleSkillMenu(): void {
  isSkillMenuOpen.value = !isSkillMenuOpen.value

  if (isSkillMenuOpen.value) {
    isCollaborationMenuOpen.value = false
    isContextMenuOpen.value = false
    isModelMenuOpen.value = false
    isEffortMenuOpen.value = false
  }
}

function toggleSkill(skillId: string): void {
  if (activeDraft.value.skillIds.includes(skillId))
    activeDraft.value.skillIds = activeDraft.value.skillIds.filter((id) => id !== skillId)
  else extensionsStore.toggleConversationSkill(activeConversationId.value, skillId)
}

// 选择 Demo 阶段的推理力度；后续接模型参数时再发送给主进程。
function setEffortLevel(level: EffortLevel): void {
  effortLevel.value = level
  isEffortMenuOpen.value = false
}

// 点击浮层和对应触发按钮之外的区域时，关闭所有工具浮层。
function handleDocumentPointerDown(event: PointerEvent): void {
  const target = event.target
  if (target instanceof Element && target.closest('[data-composer-overlay]')) return
  if (!(target instanceof Node) || !toolbarMoreRef.value?.contains(target))
    isToolbarMenuOpen.value = false

  if (!(target instanceof Node)) {
    return
  }

  const isInsideCollaborationMenu =
    collaborationButtonRef.value?.contains(target) ||
    collaborationPopoverRef.value?.contains(target)
  const isInsideContextMenu = contextMenuRef.value?.contains(target)
  const isInsideEffortMenu = effortMenuRef.value?.contains(target)
  const isInsideModelMenu = modelMenuRef.value?.contains(target)
  const isInsideSkillMenu = skillMenuRef.value?.contains(target)

  if (!isInsideCollaborationMenu) {
    isCollaborationMenuOpen.value = false
  }

  if (!isInsideContextMenu) {
    isContextMenuOpen.value = false
  }

  if (!isInsideEffortMenu) {
    isEffortMenuOpen.value = false
  }

  if (!isInsideModelMenu) {
    isModelMenuOpen.value = false
  }

  if (!isInsideSkillMenu) {
    isSkillMenuOpen.value = false
  }
}

// Escape 键提供与桌面应用一致的快速关闭行为。
function handleDocumentKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') {
    return
  }

  isToolbarMenuOpen.value = false
  isCollaborationMenuOpen.value = false
  isContextMenuOpen.value = false
  isModelMenuOpen.value = false
  isEffortMenuOpen.value = false
  isSkillMenuOpen.value = false
}

// 清理生成计时器。
function stopGenerationTimer(): void {
  if (!generationTimer) {
    return
  }

  window.clearInterval(generationTimer)
  generationTimer = null
}
</script>

<template>
  <footer class="composer">
    <section class="composer-panel">
      <div v-if="isGenerating" class="generation-control" role="status" aria-live="polite">
        <span class="singing-pill">
          <span class="singing-dot" />
          <span>正在处理 · {{ generationElapsedSeconds }}s</span>
          <span v-if="generatedTokenCount > 0" class="token-count">
            ~{{ generatedTokenCount }} tokens
          </span>
        </span>

        <button
          class="stop-button"
          type="button"
          aria-label="停止生成"
          @click="handleStopGeneration"
        >
          <Square class="stop-icon" :size="13" />
          停止
        </button>
      </div>

      <FloatingPanel :open="isCollaborationMenuOpen" :anchor="collaborationButtonRef"
        ><div ref="collaborationPopoverRef" class="collaboration-popover">
          <div class="popover-title">协作方式</div>

          <button class="collaboration-item" type="button" @click="togglePlanMode">
            <span class="collaboration-icon" aria-hidden="true">
              <List :size="20" />
            </span>
            <span class="collaboration-copy">
              <strong>计划</strong>
              <span>先只读产出计划，确认后再写。</span>
            </span>
            <span class="switch" :class="{ on: isPlanModeEnabled }" />
          </button>

          <button class="collaboration-item" type="button" @click="toggleGoalMode">
            <span class="collaboration-icon" aria-hidden="true">
              <Target :size="20" />
            </span>
            <span class="collaboration-copy">
              <strong>目标</strong>
              <span>先输入目标，再点目标启动。</span>
            </span>
            <span class="switch" :class="{ on: isGoalModeEnabled }" />
          </button>
          <fieldset
            class="run-options"
            :disabled="
              isGenerating || runOptions.occupied || !chatStore.activeWorkspace.workspacePath
            "
          >
            <legend>本次运行</legend>
            <label>
              <input
                type="checkbox"
                :checked="activeDraft.runChoice?.autoContinue"
                @change="
                  chatStore.setRunChoice(
                    'autoContinue',
                    ($event.target as HTMLInputElement).checked
                  )
                "
              />
              持续目标
            </label>
            <label v-if="activeDraft.runChoice?.autoContinue">
              规划模型
              <select v-model="goalPlannerModel">
                <option value="">跟随当前模型</option>
                <option v-for="model in modelOptions" :key="model" :value="model">
                  {{ model }}
                </option>
              </select>
            </label>
            <label>
              <input
                type="checkbox"
                :checked="activeDraft.runChoice?.projectChecks"
                @change="
                  chatStore.setRunChoice(
                    'projectChecks',
                    ($event.target as HTMLInputElement).checked
                  )
                "
              />
              项目验收
            </label>
            <label>
              <input
                type="checkbox"
                :checked="activeDraft.runChoice?.readOnlySubtasks"
                @change="
                  chatStore.setRunChoice(
                    'readOnlySubtasks',
                    ($event.target as HTMLInputElement).checked
                  )
                "
              />
              允许只读子任务
            </label>
            <label>
              并行子任务
              <select
                :value="activeDraft.runChoice?.teamMode ?? ''"
                @change="
                  chatStore.setRunChoice(
                    'teamMode',
                    ($event.target as HTMLSelectElement).value === 'write'
                      ? 'write'
                      : ($event.target as HTMLSelectElement).value === 'read'
                        ? 'read'
                        : undefined
                  )
                "
              >
                <option value="">关闭</option>
                <option value="read">只读分析</option>
                <option value="write">隔离编辑，合入时审批</option>
              </select>
            </label>
            <fieldset
              v-if="activeDraft.runChoice?.teamMode && teamProjects.length"
              class="team-projects"
            >
              <legend>本轮可委派的其他项目</legend>
              <label
                v-for="project in teamProjects"
                :key="project.id"
                :title="project.workspacePath ?? ''"
              >
                <input
                  type="checkbox"
                  :checked="activeDraft.runChoice?.teamProjectIds?.includes(project.id)"
                  :disabled="
                    !activeDraft.runChoice?.teamProjectIds?.includes(project.id) &&
                    (activeDraft.runChoice?.teamProjectIds?.length ?? 0) >= 4
                  "
                  @change="
                    toggleTeamProject(project.id, ($event.target as HTMLInputElement).checked)
                  "
                />
                {{ project.title }}
              </label>
            </fieldset>
          </fieldset>
        </div></FloatingPanel
      >

      <div
        v-if="
          selectedContextFiles.length ||
          pendingWorkspaceReferences.length ||
          selectedSkills.length ||
          contextFileError ||
          toolSettingsError ||
          ragConversationError ||
          isPlanModeEnabled ||
          isGoalModeEnabled ||
          activeDraft.runChoice ||
          runOptions.error ||
          runOptions.occupied ||
          activeGoalText ||
          activeGoalState ||
          activePlan ||
          compressionManualError ||
          compressionRecoveryNotice ||
          compressionMemoryNotice ||
          compressionReconciliationError ||
          compressionPollingStopped ||
          isManualCompressing ||
          activeRagRetrieval
        "
        class="context-file-area"
      >
        <div v-if="isPlanModeEnabled" class="context-file mode-chip" title="下一轮只读产出计划">
          <span class="context-file-icon" aria-hidden="true">
            <List :size="17" />
          </span>
          <span class="context-file-copy">
            <strong>计划模式</strong>
            <small>只读分析，确认后再执行</small>
          </span>
          <button
            type="button"
            class="context-file-remove"
            aria-label="关闭计划模式"
            @click="isPlanModeEnabled = false"
          >
            <X :size="14" />
          </button>
        </div>

        <div
          v-if="isGoalModeEnabled"
          class="context-file mode-chip"
          title="下一条消息将作为目标启动"
        >
          <span class="context-file-icon" aria-hidden="true">
            <Target :size="17" />
          </span>
          <span class="context-file-copy">
            <strong>目标草稿</strong>
            <small>发送后持续追踪这个目标</small>
          </span>
          <button
            type="button"
            class="context-file-remove"
            aria-label="关闭目标草稿"
            @click="isGoalModeEnabled = false"
          >
            <X :size="14" />
          </button>
        </div>

        <div v-if="activeGoalText" class="context-file mode-chip" title="当前会话目标">
          <span class="context-file-icon" aria-hidden="true">
            <Target :size="17" />
          </span>
          <span class="context-file-copy">
            <strong>目标 · {{ goalStatusLabel() }}</strong>
            <small>{{ activeGoalText }}</small>
          </span>
          <button
            type="button"
            class="context-file-remove"
            aria-label="结束目标"
            @click="clearGoal"
          >
            <X :size="14" />
          </button>
        </div>
        <div
          v-if="
            runOptions.occupied ||
            activeDraft.runChoice ||
            runOptions.error ||
            runOptions.current?.canRenew
          "
          class="mode-actions harness-options-status"
          aria-live="polite"
        >
          <span v-if="activeDraft.runChoice?.autoContinue">持续目标 · 描述目标或逐行输入命令</span>
          <span v-if="activeDraft.runChoice?.projectChecks">项目验收</span>
          <span v-if="activeDraft.runChoice?.readOnlySubtasks">只读子任务</span>
          <span v-if="activeDraft.runChoice?.teamMode">
            {{ activeDraft.runChoice.teamMode === 'write' ? '并行隔离编辑' : '并行只读任务' }}
          </span>
          <span v-if="activeDraft.runChoice?.teamProjectIds?.length">
            跨项目 · {{ activeDraft.runChoice.teamProjectIds.length }} 个项目
          </span>
          <button
            v-if="activeDraft.runChoice?.continueSubtaskId"
            type="button"
            aria-label="取消续接子会话"
            @click="chatStore.setRunChoice('teamSession', undefined)"
          >
            续接子会话 <X :size="12" />
          </button>
          <span v-if="runOptions.current?.remaining && runOptions.occupied">
            第 {{ runOptions.current.turnsUsed }} 轮 · 剩
            {{ runOptions.current.remaining.modelCalls }} 次模型调用
          </span>
          <span v-if="runOptions.error" role="alert">{{ runOptions.error }}</span>
          <span v-if="runOptions.current?.canRenew">
            当前额度已用完 · 已验证 {{ runOptions.current.turnsUsed }} /
            {{ runOptions.current.totalSteps }} 步
          </span>
          <button
            v-if="runOptions.current?.canRenew || runOptions.current?.pendingRenewal"
            type="button"
            :disabled="!chatStore.canRenewGoal"
            @click="chatStore.renewGoalBudget()"
          >
            {{ runOptions.current?.pendingRenewal ? '继续已登记目标' : '续额并继续目标' }}
          </button>
          <button
            v-if="runOptions.current?.autoContinue && runOptions.occupied"
            class="mode-action"
            type="button"
            @click="chatStore.revokeRunOptions()"
          >
            停止自动续轮
          </button>
          <button
            v-if="runOptions.error || runOptions.occupied"
            class="mode-action"
            type="button"
            @click="chatStore.refreshRunOptions()"
          >
            刷新运行状态
          </button>
        </div>
        <div v-if="activeGoalStatus === 'waiting_confirmation'" class="mode-actions">
          <button
            type="button"
            class="mode-action primary"
            :disabled="chatStore.managedGoal && !chatStore.managedConfirmation"
            @click="confirmGoalCompleted"
          >
            确认完成
          </button>
          <button
            v-if="!chatStore.managedGoal"
            type="button"
            class="mode-action"
            @click="resumeGoal"
          >
            继续推进
          </button>
        </div>

        <div v-if="activeGoalState" class="goal-state-panel" aria-label="目标进度">
          <div class="goal-state-header">
            <strong>目标进度</strong>
            <small>验证：{{ activeGoalState.verificationStatus }}</small>
          </div>
          <p v-if="activeGoalState.summary">{{ activeGoalState.summary }}</p>
          <ul v-if="activeGoalState.todos.length">
            <li v-for="todo in activeGoalState.todos" :key="todo.id" :class="`todo-${todo.status}`">
              <span>{{
                todo.status === 'completed' ? '✓' : todo.status === 'blocked' ? '!' : '•'
              }}</span>
              <span>{{ todo.text }}</span>
            </li>
          </ul>
          <details v-if="activeGoalState.evidenceDetails.length || activeGoalState.evidence.length">
            <summary>
              证据 · {{ activeGoalState.evidenceDetails.length || activeGoalState.evidence.length }}
            </summary>
            <ol v-if="activeGoalState.evidenceDetails.length" class="goal-evidence-list">
              <li v-for="item in activeGoalState.evidenceDetails" :key="item.id">
                <span class="goal-evidence-kind">{{ evidenceKindLabel(item.kind) }}</span>
                <span>{{ item.summary }}</span>
                <code v-if="item.command">{{ item.command }}</code>
                <small v-if="item.paths.length">{{ item.paths.join(', ') }}</small>
              </li>
            </ol>
            <ol v-else>
              <li v-for="item in activeGoalState.evidence" :key="item">{{ item }}</li>
            </ol>
          </details>
        </div>

        <div v-if="activePlan" class="context-file mode-chip" title="当前待确认计划">
          <span class="context-file-icon" aria-hidden="true">
            <List :size="17" />
          </span>
          <span class="context-file-copy">
            <strong>计划待确认</strong>
            <small>刷新后已恢复，可回到计划消息下方开始执行或退出。</small>
          </span>
        </div>

        <div
          v-for="file in selectedContextFiles"
          :key="file.id"
          class="context-file"
          :title="file.name"
        >
          <span class="context-file-icon" aria-hidden="true">
            <FileText :size="17" />
          </span>

          <span class="context-file-copy">
            <strong>{{ file.name }}</strong>
            <small>{{ formatFileSize(file.size) }} · 本地快照</small>
          </span>

          <button
            class="context-file-remove"
            type="button"
            aria-label="移除上下文文件"
            @click="handleRemoveContextFile(file.id)"
          >
            <X :size="15" />
          </button>
        </div>

        <div
          v-if="pendingWorkspaceReferences.length"
          class="workspace-reference-list"
          aria-label="待发送的工作区引用"
        >
          <div
            v-for="reference in pendingWorkspaceReferences"
            :key="`${reference.kind}:${reference.path}`"
            class="workspace-reference"
            :title="reference.path"
          >
            <Folder v-if="reference.kind === 'directory'" :size="14" />
            <FileText v-else :size="14" />
            <span>@{{ reference.path }}</span>
            <button
              type="button"
              :aria-label="`移除引用 ${reference.path}`"
              @click="handleRemoveWorkspaceReference(reference.path, reference.kind)"
            >
              <X :size="13" />
            </button>
          </div>
        </div>

        <div
          v-if="selectedSkills.length"
          class="selected-skill-list"
          aria-label="显式启用的 Skills"
        >
          <span
            v-for="skill in selectedSkills"
            :key="skill.id"
            class="selected-skill"
            :title="skill.name"
          >
            <Sparkles :size="13" />
            <span>{{ skill.name }}</span>
            <button
              type="button"
              :aria-label="`移除 Skill ${skill.name}`"
              @click="toggleSkill(skill.id)"
            >
              <X :size="12" />
            </button>
          </span>
        </div>

        <p v-if="contextFileError" class="context-file-error" role="alert">
          {{ contextFileError }}
        </p>

        <p v-if="toolSettingsError" class="context-file-error" role="alert">
          {{ toolSettingsError }}
        </p>

        <p v-if="ragConversationError" class="context-file-error" role="alert">
          {{ ragConversationError }}
        </p>

        <p
          v-if="compressionManualError || compressionRecoveryNotice"
          class="context-file-error"
          role="alert"
        >
          {{ compressionManualError || compressionRecoveryNotice }}
        </p>

        <p v-if="isManualCompressing" class="rag-retrieval-status" role="status">
          正在压缩当前会话上下文…
        </p>

        <p v-if="compressionMemoryNotice" class="rag-retrieval-status degraded" role="status">
          {{ compressionMemoryNotice }}
        </p>
        <p v-if="compressionReconciliationError" class="context-file-error" role="alert">
          {{ compressionReconciliationError }}
        </p>
        <p v-if="compressionPollingStopped" class="rag-retrieval-status" role="status">
          自动对账已达到两分钟上限，可手动刷新继续确认。
        </p>
        <button
          v-if="
            compressionPollingStopped || compressionReconciliationError || compressionMemoryNotice
          "
          class="compression-retry"
          type="button"
          :disabled="isLoadingCompression || isReconcilingCompression"
          @click="contextCompressionStore.retryLoad"
        >
          刷新压缩与记忆状态
        </button>

        <p
          v-if="activeRagRetrieval?.status === 'retrieving'"
          class="rag-retrieval-status"
          role="status"
        >
          正在检索知识库…
        </p>
        <p
          v-else-if="activeRagRetrieval?.status === 'degraded'"
          class="rag-retrieval-status degraded"
          role="status"
        >
          {{ activeRagRetrieval.message || '知识检索暂不可用，本次已继续普通聊天。' }}
        </p>
        <p
          v-else-if="activeRagRetrieval?.status === 'completed' && activeRagRetrieval.used"
          class="rag-retrieval-status"
          role="status"
        >
          已引用 {{ activeRagRetrieval.citations.length }} 个知识片段。
        </p>
        <p
          v-else-if="activeRagRetrieval?.status === 'completed' && !activeRagRetrieval.used"
          class="rag-retrieval-status"
          role="status"
        >
          未找到可用的知识引用，本次已按普通聊天回答。
        </p>
      </div>

      <RunInputComposer v-for="run in activeInputRuns" :key="run.id" :run="run" />
      <ComposerInput
        ref="composerInput"
        :disabled="!canUseAi"
        :placeholder="
          canUseAi
            ? hasPendingAgentRun
              ? '下一轮草稿…'
              : '给 Uikana 发消息…（@ 文件 · / Skill · # MCP）'
            : servicesStore.aiUnavailableMessage
        "
        @send="handleSend"
        @busy="isReadingAttachments = $event"
      />

      <div class="toolbar">
        <div class="toolbar-left">
          <button
            ref="collaborationButtonRef"
            class="tool-button icon-only"
            type="button"
            aria-label="协作方式"
            :class="{ active: isCollaborationMenuOpen }"
            :disabled="!canUseAi"
            @click="toggleCollaborationMenu"
          >
            <SlidersHorizontal :size="17" />
          </button>
          <button
            class="tool-button icon-only"
            title="语音输入（待接入后端）"
            aria-label="语音输入设置"
            @click="openVoiceSettings"
          >
            <Mic :size="16" />
          </button>
          <button
            class="tool-button icon-only"
            type="button"
            title="添加文本文件"
            aria-label="添加文本文件"
            :disabled="!canUseAi || isGenerating || isSelectingContextFile"
            @click="handleSelectContextFile"
          >
            <LoaderCircle v-if="isSelectingContextFile" class="loading-icon" :size="17" />
            <Paperclip v-else :size="17" />
          </button>
          <button
            class="tool-button icon-only"
            type="button"
            title="添加图片"
            aria-label="添加图片"
            :disabled="!canUseAi || isReadingAttachments"
            @click="composerInput?.selectImages()"
          >
            <ImagePlus :size="17" />
          </button>
          <button
            ref="toolbarMoreRef"
            class="tool-button toolbar-more"
            :aria-expanded="isToolbarMenuOpen"
            aria-label="更多对话选项"
            title="上下文、Skills、审批与知识检索"
            @click="isToolbarMenuOpen = !isToolbarMenuOpen"
          >
            <MoreHorizontal :size="18" />
          </button>
          <button
            class="tool-button current-approval"
            :class="{ danger: activeToolApprovalMode === 'yolo' }"
            :title="'当前审批模式 ' + activeToolApprovalMode"
            :aria-label="'当前审批模式 ' + activeToolApprovalMode + '，打开选项'"
            @pointerdown.stop
            @click="isToolbarMenuOpen = !isToolbarMenuOpen"
          >
            <ShieldAlert v-if="activeToolApprovalMode === 'yolo'" :size="15" /><ShieldCheck
              v-else
              :size="15"
            />
          </button>
          <div ref="modelMenuRef" class="tool-popover-anchor model-popover-anchor">
            <button
              class="tool-select"
              type="button"
              aria-haspopup="listbox"
              :aria-expanded="isModelMenuOpen"
              :class="{ active: isModelMenuOpen }"
              :disabled="!canUseAi || isGenerating"
              @click="toggleModelMenu"
            >
              <Gauge class="tool-icon" :size="14" />
              <span class="tool-label">{{ modelLabel }}</span>
              <ChevronsUpDown class="chevron" :size="12" />
            </button>

            <FloatingPanel :open="isModelMenuOpen" :anchor="modelMenuRef"
              ><div class="model-popover" role="listbox" aria-label="选择模型">
                <div class="model-popover-title">
                  <span>模型</span>
                  <small v-if="availableModels.length"
                    >{{ availableModels.length }} available</small
                  >
                </div>

                <div class="model-options">
                  <button
                    v-for="model in modelOptions"
                    :key="model"
                    class="model-item"
                    type="button"
                    role="option"
                    :aria-selected="model === settings.model"
                    :class="{ active: model === settings.model }"
                    @click="setModel(model)"
                  >
                    <Gauge :size="14" />
                    <span>{{ model }}</span>
                    <Check v-if="model === settings.model" :size="14" />
                  </button>
                </div>

                <p v-if="!availableModels.length" class="model-popover-empty">
                  在设置中获取模型后，可在这里快速切换。
                </p>
              </div></FloatingPanel
            >
          </div>
          <button
            v-if="!isGenerating"
            class="send-button"
            type="button"
            :disabled="!canSend"
            aria-label="发送消息"
            @click="handleSend"
          >
            <ArrowUp class="send-icon" :size="20" />
          </button>
        </div>
        <FloatingPanel :open="isToolbarMenuOpen" :anchor="toolbarMoreRef" :width="340"
          ><div class="toolbar-options">
            <p class="toolbar-options-title">对话选项</p>
            <div ref="contextMenuRef" class="tool-popover-anchor context-popover-anchor">
              <button
                class="tool-select compact"
                type="button"
                aria-haspopup="listbox"
                :aria-expanded="isContextMenuOpen"
                :class="{ active: isContextMenuOpen }"
                :disabled="!canUseAi"
                @click="toggleContextMenu"
              >
                <List class="tool-icon" :size="14" />
                {{ contextLengthLabel }}
                <ChevronsUpDown class="chevron" :size="12" />
              </button>

              <FloatingPanel :open="isContextMenuOpen" :anchor="contextMenuRef"
                ><div class="context-popover" role="dialog" aria-label="上下文设置">
                  <div class="context-title">上下文长度</div>

                  <button
                    v-for="length in contextLengthOptions"
                    :key="length"
                    class="context-item"
                    type="button"
                    :class="{ active: length === activeContextLength }"
                    @click="setContextLength(length)"
                  >
                    <span>{{ formatContextLength(length) }}</span>
                    <Check v-if="length === activeContextLength" :size="14" />
                  </button>

                  <button
                    class="context-clear-button"
                    type="button"
                    :disabled="!canClearContext"
                    @click="handleClearContext"
                  >
                    清除上下文
                  </button>

                  <div class="context-section-divider" />
                  <div class="context-title compression-title">
                    <span><Layers3 :size="14" />上下文压缩</span>
                    <small v-if="isSavingCompressionSettings">保存中</small>
                  </div>

                  <div class="compression-strategies" role="listbox" aria-label="上下文压缩策略">
                    <button
                      v-for="option in compressionStrategyOptions"
                      :key="option"
                      class="compression-strategy"
                      type="button"
                      role="option"
                      :aria-selected="compressionStrategy === option"
                      :class="{ active: compressionStrategy === option }"
                      :disabled="
                        !compressionSettings || isSavingCompressionSettings || isManualCompressing
                      "
                      @click="setCompressionStrategy(option)"
                    >
                      <span>{{ formatCompressionStrategy(option) }}</span>
                      <Check v-if="compressionStrategy === option" :size="13" />
                    </button>
                  </div>

                  <button
                    class="compression-toggle"
                    type="button"
                    role="switch"
                    :aria-checked="compressionAutoEnabled"
                    :disabled="
                      !compressionSettings || isSavingCompressionSettings || isManualCompressing
                    "
                    @click="toggleCompressionAuto"
                  >
                    <span><strong>自动压缩</strong><small>达到安全阈值时自动执行</small></span>
                    <span class="switch compact" :class="{ on: compressionAutoEnabled }" />
                  </button>

                  <label class="compression-model">
                    <span>摘要模型</span>
                    <select
                      :value="compressionSummarizerModel ?? ''"
                      :disabled="
                        !compressionSettings || isSavingCompressionSettings || isManualCompressing
                      "
                      @change="setCompressionModel"
                    >
                      <option value="">跟随当前模型</option>
                      <option v-for="model in compressionModelOptions" :key="model" :value="model">
                        {{ model }}
                      </option>
                    </select>
                  </label>

                  <details v-if="summaryBoundaries.length > 1" class="compression-range">
                    <summary>摘要指定范围</summary>
                    <label class="compression-model">
                      <span>起始消息</span>
                      <select v-model="summaryFrom" :disabled="isManualCompressing">
                        <option value="">上下文开头</option>
                        <option v-for="item in summaryBoundaries" :key="item.id" :value="item.id">
                          {{ item.label }}
                        </option>
                      </select>
                    </label>
                    <label class="compression-model">
                      <span>结束消息</span>
                      <select v-model="summaryThrough" :disabled="isManualCompressing">
                        <option value="">上下文末尾</option>
                        <option v-for="item in summaryBoundaries" :key="item.id" :value="item.id">
                          {{ item.label }}
                        </option>
                      </select>
                    </label>
                    <button
                      class="compression-retry"
                      type="button"
                      :disabled="
                        isManualCompressing || isGenerating || (!summaryFrom && !summaryThrough)
                      "
                      @click="
                        contextCompressionStore.requestManualCompression({
                          fromMessageId: summaryFrom || undefined,
                          throughMessageId: summaryThrough || undefined
                        })
                      "
                    >
                      生成范围摘要
                    </button>
                  </details>

                  <p v-if="isLoadingCompression" class="compression-state" role="status">
                    <LoaderCircle class="loading-icon" :size="13" />正在读取压缩设置
                  </p>
                  <p v-else-if="activeCompressionActivity" class="compression-state" role="status">
                    <LoaderCircle class="loading-icon" :size="13" />正在压缩当前会话上下文
                  </p>
                  <p
                    v-if="
                      compressionLoadError ||
                      compressionSettingsError ||
                      compressionManualError ||
                      compressionRecoveryNotice
                    "
                    class="compression-state error"
                    role="alert"
                  >
                    {{
                      compressionManualError ||
                      compressionSettingsError ||
                      compressionRecoveryNotice ||
                      compressionLoadError
                    }}
                  </p>
                  <button
                    v-if="compressionIntegrationUnavailable || compressionLoadError"
                    class="compression-retry"
                    type="button"
                    :disabled="isLoadingCompression"
                    @click="contextCompressionStore.retryLoad"
                  >
                    重试加载
                  </button>
                </div></FloatingPanel
              >
            </div>
            <div ref="skillMenuRef" class="tool-popover-anchor">
              <button
                class="tool-select compact"
                type="button"
                aria-haspopup="listbox"
                :aria-expanded="isSkillMenuOpen"
                :class="{ active: isSkillMenuOpen || selectedSkillIds.length > 0 }"
                :disabled="
                  !canUseAi ||
                  !activeConversationId ||
                  !overridesKnown ||
                  isLoadingOverrides ||
                  isSavingOverrides
                "
                @click="toggleSkillMenu"
              >
                <Sparkles class="tool-icon" :size="14" />
                {{ selectedSkillIds.length ? `${selectedSkillIds.length} Skills` : 'Skills' }}
                <ChevronsUpDown class="chevron" :size="12" />
              </button>

              <FloatingPanel :open="isSkillMenuOpen" :anchor="skillMenuRef"
                ><div class="skill-popover" role="listbox" aria-label="选择 Skills">
                  <div class="skill-popover-title">
                    <span>本轮显式启用</span>
                    <small>空选为自动发现</small>
                  </div>
                  <p v-if="isLoadingExtensions" class="skill-popover-state">
                    <LoaderCircle class="loading-icon" :size="14" /> 正在读取
                  </p>
                  <p
                    v-else-if="extensionsLoadError || extensionsUnavailable"
                    class="skill-popover-error"
                    role="alert"
                  >
                    {{ extensionsLoadError || '集成未就绪，请稍后手动重试。' }}
                  </p>
                  <p v-else-if="!availableSkills.length" class="skill-popover-state">
                    当前会话没有可用 Skill。
                  </p>
                  <button
                    v-for="skill in availableSkills"
                    :key="skill.id"
                    type="button"
                    role="option"
                    class="skill-option"
                    :aria-selected="selectedSkillIds.includes(skill.id)"
                    :class="{ active: selectedSkillIds.includes(skill.id) }"
                    @click="toggleSkill(skill.id)"
                  >
                    <Sparkles :size="14" />
                    <span
                      ><strong :title="skill.name">{{ skill.name }}</strong
                      ><small>{{ skill.description || '暂无描述' }}</small></span
                    >
                    <Check v-if="selectedSkillIds.includes(skill.id)" :size="14" />
                  </button></div
              ></FloatingPanel>
            </div>
            <button
              class="tool-button"
              type="button"
              :class="{ active: activeToolApprovalMode === 'ask' }"
              :disabled="!canUseAi || isGenerating || isSavingToolSettings"
              @click="setApprovalMode('ask')"
            >
              <Shield class="tool-icon" :size="14" />
              {{ isSavingToolSettings && activeToolApprovalMode === 'ask' ? '保存中' : '询问' }}
            </button>
            <button
              class="tool-button"
              type="button"
              :class="{ active: activeToolApprovalMode === 'auto' }"
              :disabled="!canUseAi || isGenerating || isSavingToolSettings"
              @click="setApprovalMode('auto')"
            >
              <ShieldCheck class="tool-icon" :size="14" />
              自动
            </button>
            <button
              class="tool-button danger"
              type="button"
              :class="{ active: activeToolApprovalMode === 'yolo' }"
              :disabled="!canUseAi || isGenerating || isSavingToolSettings"
              @click="setApprovalMode('yolo')"
            >
              <ShieldAlert class="tool-icon" :size="14" />
              YOLO
            </button>
            <button
              class="tool-button"
              type="button"
              :class="{ active: activeRagEnabled }"
              :disabled="
                !canUseAi ||
                ragSettings?.enabled === false ||
                isGenerating ||
                isSavingConversationSetting
              "
              :title="
                ragSettings?.enabled === false
                  ? '知识检索已在设置中关闭'
                  : activeRagEnabled
                    ? '关闭当前会话知识检索'
                    : '启用当前会话知识检索'
              "
              @click="toggleConversationRag"
            >
              <Database class="tool-icon" :size="14" />
              {{
                isSavingConversationSetting ? '保存中' : activeRagEnabled ? '知识库开' : '知识库关'
              }}
            </button>
            <button
              class="tool-button"
              type="button"
              :class="{ active: disableNextRetrieval }"
              :disabled="
                !canUseAi || !activeRagEnabled || ragSettings?.enabled === false || isGenerating
              "
              title="只让下一次发送跳过知识检索"
              @click="toggleDisableNextRetrieval"
            >
              <SearchX class="tool-icon" :size="14" />
              本次不检索
            </button>
            <div ref="effortMenuRef" class="tool-popover-anchor">
              <button
                class="tool-select compact"
                type="button"
                aria-haspopup="listbox"
                :aria-expanded="isEffortMenuOpen"
                :class="{ active: isEffortMenuOpen }"
                :disabled="!canUseAi"
                @click="toggleEffortMenu"
              >
                <Gauge class="tool-icon" :size="14" />
                {{ effortLevel }}
                <ChevronsUpDown class="chevron" :size="12" />
              </button>

              <FloatingPanel :open="isEffortMenuOpen" :anchor="effortMenuRef"
                ><div class="effort-popover" role="listbox" aria-label="推理力度">
                  <div class="effort-title">推理力度</div>

                  <button
                    v-for="level in effortLevels"
                    :key="level"
                    class="effort-item"
                    type="button"
                    role="option"
                    :aria-selected="level === effortLevel"
                    :class="{ active: level === effortLevel }"
                    @click="setEffortLevel(level)"
                  >
                    <Gauge class="effort-icon" :size="14" />
                    <span>{{ level }}</span>
                    <Check v-if="level === effortLevel" class="effort-check" :size="14" />
                  </button></div
              ></FloatingPanel>
            </div></div
        ></FloatingPanel>
      </div>
    </section>
  </footer>
</template>

<style scoped>
.run-options {
  display: grid;
  gap: 0.55rem;
  margin: 0.55rem 0 0;
  padding: 0.65rem 0.75rem;
  border: 1px solid var(--border-color, #ffffff24);
  border-radius: 8px;
}

.run-options label,
.harness-options-status {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.run-options input {
  accent-color: var(--accent-color, #7c8ee0);
}

.composer {
  position: relative;
  z-index: 8;
  overflow: visible;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  padding: clamp(14px, 2vw, 18px) clamp(16px, 2.4vw, 24px);
}

.composer-panel {
  box-sizing: border-box;
  position: relative;
  display: grid;
  width: 100%;
  min-width: 0;
  overflow: visible;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.26);
  border-radius: 18px;
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.07), transparent 64px), var(--ui-bg);
  box-shadow:
    0 18px 48px rgba(0, 0, 0, 0.28),
    inset 0 1px 0 rgba(var(--ui-text-rgb), 0.04);
}

.collaboration-popover {
  position: absolute;
  bottom: 64px;
  left: 14px;
  z-index: 20;
  box-sizing: border-box;
  display: grid;
  width: min(360px, calc(100% - 28px));
  gap: 12px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 16px;
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.08), transparent 120px), var(--ui-bg);
  box-shadow: 0 20px 58px rgba(0, 0, 0, 0.34);
  padding: 16px;
}

.popover-title {
  color: var(--ui-muted);
  font-size: 13px;
  font-weight: 800;
}

.collaboration-item {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr) 50px;
  gap: 12px;
  align-items: center;
  border: 0;
  border-radius: 12px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 4px;
  text-align: left;
}

.collaboration-item:hover {
  background: rgba(var(--ui-accent-rgb), 0.08);
}

.collaboration-icon {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  border-radius: 10px;
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
}

.collaboration-copy {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.collaboration-copy strong {
  color: var(--ui-text);
  font-size: 15px;
}

.collaboration-copy span {
  overflow: hidden;
  color: var(--ui-subtle);
  font-size: 13px;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.switch {
  position: relative;
  width: 46px;
  height: 28px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  border-radius: 999px;
  background: rgba(var(--ui-text-rgb), 0.08);
  box-shadow: inset 0 1px 4px rgba(0, 0, 0, 0.24);
}

.switch::after {
  position: absolute;
  top: 3px;
  left: 3px;
  width: 20px;
  height: 20px;
  border-radius: 999px;
  background: var(--ui-text);
  content: '';
  transition:
    background 160ms ease,
    transform 160ms ease;
}

.switch.on {
  border-color: rgba(var(--ui-accent-rgb), 0.54);
  background: rgba(var(--ui-accent-rgb), 0.36);
}

.switch.on::after {
  background: var(--ui-accent);
  transform: translateX(18px);
}

.input-row {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 12px;
  min-width: 0;
  padding: 16px;
}

.context-file-area {
  display: grid;
  gap: 8px;
  min-width: 0;
  padding: 12px 16px 0;
}

.workspace-reference-list {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  gap: 7px;
}

.selected-skill-list {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  gap: 7px;
}

.selected-skill {
  display: inline-grid;
  max-width: min(300px, 100%);
  min-width: 0;
  min-height: 28px;
  grid-template-columns: 15px minmax(0, 1fr) 22px;
  align-items: center;
  gap: 5px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.28);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-accent);
  padding: 0 3px 0 8px;
}

.selected-skill > span {
  overflow: hidden;
  font-size: 11px;
  font-weight: 750;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.selected-skill button {
  display: grid;
  width: 22px;
  height: 22px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-subtle);
  cursor: pointer;
  padding: 0;
}

.workspace-reference {
  display: inline-grid;
  max-width: min(420px, 100%);
  min-width: 0;
  min-height: 30px;
  grid-template-columns: 16px minmax(0, 1fr) 24px;
  align-items: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-info-rgb), 0.32);
  border-radius: 8px;
  background: rgba(var(--ui-info-rgb), 0.08);
  color: var(--ui-info);
  padding: 0 4px 0 8px;
}

.workspace-reference > span {
  overflow: hidden;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.workspace-reference > button {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-info);
  cursor: pointer;
  padding: 0;
}

.workspace-reference > button:hover {
  background: rgba(var(--ui-danger-rgb), 0.12);
  color: var(--ui-danger);
}

.context-file {
  display: grid;
  width: min(360px, 100%);
  min-width: 0;
  grid-template-columns: 34px minmax(0, 1fr) 30px;
  align-items: center;
  gap: 10px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  padding: 8px 9px;
}

.context-file-icon {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  border-radius: 7px;
  background: rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-accent);
}

.context-file-copy {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.context-file-copy strong,
.context-file-copy small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.context-file-copy strong {
  color: var(--ui-text);
  font-size: 13px;
}

.context-file-copy small {
  color: var(--ui-subtle);
  font-size: 11px;
}

.context-file-remove {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--ui-subtle);
  cursor: pointer;
  padding: 0;
}

.context-file-remove:hover {
  background: rgba(var(--ui-danger-rgb), 0.12);
  color: var(--ui-danger);
}

.mode-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.mode-action {
  min-height: 30px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 12px;
  font-weight: 800;
  padding: 0 10px;
}

.mode-action:hover {
  border-color: rgba(var(--ui-accent-rgb), 0.44);
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-text);
}

.mode-action.primary {
  border-color: rgba(var(--ui-success-rgb), 0.42);
  background: rgba(var(--ui-success-rgb), 0.12);
  color: var(--ui-success);
}

.goal-state-panel {
  display: grid;
  width: min(520px, 100%);
  gap: 8px;
  border: 1px solid rgba(var(--ui-success-rgb), 0.2);
  border-radius: 10px;
  background: rgba(var(--ui-success-rgb), 0.07);
  color: var(--ui-text);
  padding: 10px 12px;
}

.goal-state-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.goal-state-header strong {
  color: var(--ui-text);
  font-size: 13px;
}

.goal-state-header small,
.goal-state-panel p,
.goal-state-panel summary,
.goal-state-panel li {
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.5;
}

.goal-state-panel p,
.goal-state-panel ul,
.goal-state-panel ol {
  margin: 0;
}

.goal-state-panel ul,
.goal-state-panel ol {
  display: grid;
  gap: 4px;
  padding-left: 18px;
}

.goal-state-panel li {
  padding-left: 2px;
}

.goal-state-panel li.todo-completed {
  color: var(--ui-success);
}

.goal-state-panel li.todo-blocked {
  color: var(--ui-danger);
}

.goal-evidence-list li {
  display: grid;
  gap: 3px;
}

.goal-evidence-kind {
  width: fit-content;
  border-radius: 999px;
  background: rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-accent);
  font-size: 11px;
  font-weight: 800;
  padding: 1px 6px;
}

.goal-evidence-list code {
  width: fit-content;
  max-width: 100%;
  overflow: hidden;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.24);
  color: var(--ui-text);
  font-size: 11px;
  padding: 2px 5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.goal-evidence-list small {
  color: var(--ui-subtle);
  font-size: 11px;
}

.context-file-error {
  margin: 0;
  color: var(--ui-danger);
  font-size: 12px;
  line-height: 1.5;
}

.rag-retrieval-status {
  margin: 0;
  color: var(--ui-accent);
  font-size: 12px;
  line-height: 1.5;
}

.rag-retrieval-status.degraded {
  color: var(--ui-accent);
}

.input-row textarea {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  min-height: 70px;
  max-height: 180px;
  resize: none;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  outline: none;
  padding: 2px 0;
  font-size: 16px;
  line-height: 1.6;
}

.input-row textarea::placeholder {
  color: var(--ui-subtle);
}
.input-row textarea:disabled {
  cursor: not-allowed;
  opacity: 0.64;
}

.send-button {
  display: grid;
  width: 52px;
  height: 52px;
  align-self: start;
  place-items: center;
  border: 0;
  border-radius: 14px;
  background: var(--ui-accent);
  color: var(--ui-bg);
  cursor: pointer;
  transition:
    opacity 160ms ease,
    transform 160ms ease,
    background 160ms ease;
}

.send-icon {
  display: block;
  stroke-width: 2.7;
}

.loading-icon {
  animation: spin 900ms linear infinite;
}

.send-button:not(:disabled):hover {
  background: var(--ui-accent);
  transform: translateY(-1px);
}

.send-button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.generation-control {
  position: absolute;
  top: -38px;
  right: 12px;
  z-index: 28;
  display: inline-flex;
  gap: 8px;
  min-width: 0;
}

.singing-pill,
.stop-button {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  gap: 8px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 800;
  white-space: nowrap;
}

.singing-pill {
  min-width: 0;
  border: 1px solid rgba(var(--ui-info-rgb), 0.62);
  background: rgba(var(--ui-info-rgb), 0.1);
  color: var(--ui-info);
  padding: 0 12px;
}

.singing-dot {
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
  border-radius: 999px;
  background: var(--ui-info);
  box-shadow: 0 0 0 4px rgba(var(--ui-info-rgb), 0.12);
}

.token-count {
  overflow: hidden;
  max-width: 116px;
  color: var(--ui-info);
  font-size: 12px;
  text-overflow: ellipsis;
}

.stop-button {
  border: 1px solid rgba(var(--ui-danger-rgb), 0.58);
  background: rgba(var(--ui-danger-rgb), 0.12);
  color: var(--ui-danger);
  cursor: pointer;
  padding: 0 14px;
  transition:
    border-color 160ms ease,
    background 160ms ease,
    color 160ms ease;
}

.stop-button:hover {
  border-color: rgba(var(--ui-danger-rgb), 0.78);
  background: rgba(var(--ui-danger-rgb), 0.2);
  color: var(--ui-danger);
}

.stop-icon {
  fill: currentColor;
  stroke-width: 0;
}

.toolbar {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  background: rgba(var(--ui-text-rgb), 0.018);
  padding: 10px 14px 12px;
}

.toolbar-left {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  gap: 10px;
}

.tool-button,
.tool-select {
  display: inline-flex;
  min-height: 38px;
  min-width: 0;
  align-items: center;
  gap: 8px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  border-radius: 10px;
  background: rgba(var(--ui-text-rgb), 0.035);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 14px;
  font-weight: 750;
  padding: 0 14px;
  white-space: nowrap;
  transition:
    border-color 160ms ease,
    background 160ms ease,
    color 160ms ease;
}

.tool-select:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.tool-button:hover,
.tool-select:hover {
  border-color: rgba(var(--ui-accent-rgb), 0.44);
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-text);
}

.tool-button.active,
.tool-select.active {
  border-color: rgba(var(--ui-accent-rgb), 0.5);
  background: rgba(var(--ui-accent-rgb), 0.16);
  color: var(--ui-text);
}

.tool-button.icon-only {
  width: 42px;
  justify-content: center;
  padding: 0;
  color: var(--ui-accent);
}

.tool-button.danger {
  border-color: rgba(var(--ui-danger-rgb), 0.38);
  background: rgba(var(--ui-danger-rgb), 0.1);
  color: var(--ui-danger);
}

.tool-button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.tool-button.danger:hover {
  border-color: rgba(var(--ui-danger-rgb), 0.65);
  background: rgba(var(--ui-danger-rgb), 0.18);
}

.tool-button.danger.active {
  border-color: rgba(var(--ui-danger-rgb), 0.72);
  background: var(--ui-danger);
  color: var(--ui-text);
  box-shadow: 0 8px 22px rgba(var(--ui-danger-rgb), 0.2);
}

.tool-select {
  max-width: min(280px, 100%);
  overflow: hidden;
}

.tool-label {
  overflow: hidden;
  text-overflow: ellipsis;
}

.tool-select.compact {
  max-width: 150px;
}

.tool-popover-anchor {
  position: relative;
  display: inline-flex;
  min-width: 0;
}

.context-popover,
.effort-popover,
.model-popover,
.skill-popover {
  position: absolute;
  right: 0;
  bottom: calc(100% + 10px);
  z-index: 24;
  box-sizing: border-box;
  display: grid;
  width: 168px;
  gap: 4px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 14px;
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.08), transparent 96px), var(--ui-bg);
  box-shadow: 0 20px 58px rgba(0, 0, 0, 0.34);
  padding: 10px;
}

.skill-popover {
  right: auto;
  left: 0;
  width: min(320px, calc(100vw - 48px));
  max-height: 320px;
  overflow: auto;
}

.slash-skill-picker {
  position: absolute;
  bottom: calc(100% + 6px);
  left: 0;
  z-index: 25;
  box-sizing: border-box;
  display: grid;
  width: min(360px, calc(100vw - 48px));
  max-height: 300px;
  gap: 4px;
  overflow: auto;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 14px;
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.08), transparent 96px), var(--ui-bg);
  box-shadow: 0 20px 58px rgba(0, 0, 0, 0.34);
  padding: 10px;
}

.skill-popover-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 800;
  padding: 2px 8px 6px;
}

.skill-popover-title small {
  color: var(--ui-subtle);
  font-size: 9px;
}

.skill-option {
  display: grid;
  width: 100%;
  min-width: 0;
  min-height: 44px;
  grid-template-columns: 18px minmax(0, 1fr) 18px;
  align-items: center;
  gap: 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 6px 8px;
  text-align: left;
}

.skill-option:hover,
.skill-option.active {
  background: rgba(var(--ui-accent-rgb), 0.11);
  color: var(--ui-accent);
}

.skill-option > span {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.skill-option strong,
.skill-option small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.skill-option strong {
  font-size: 11px;
}

.skill-option small,
.skill-popover-state,
.skill-popover-error {
  color: var(--ui-subtle);
  font-size: 10px;
}

.skill-popover-state,
.skill-popover-error {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 4px 8px;
  line-height: 1.5;
}

.skill-popover-error {
  color: var(--ui-danger);
}

.context-popover {
  width: min(320px, calc(100vw - 48px));
  max-height: min(620px, calc(100vh - 150px));
  overflow: auto;
}

.context-title {
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 800;
  padding: 2px 8px 6px;
}

.context-item {
  display: grid;
  min-height: 34px;
  grid-template-columns: minmax(0, 1fr) 18px;
  align-items: center;
  gap: 8px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  font-size: 13px;
  font-weight: 750;
  padding: 0 8px;
  text-align: left;
}

.context-item:hover,
.context-item.active {
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-text);
}

.context-item.active,
.context-item svg {
  color: var(--ui-accent);
}

.context-clear-button {
  min-height: 34px;
  margin-top: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 9px;
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
  cursor: pointer;
  font-size: 13px;
  font-weight: 800;
  padding: 0 10px;
}

.context-clear-button:hover:not(:disabled) {
  border-color: rgba(var(--ui-accent-rgb), 0.48);
  background: rgba(var(--ui-accent-rgb), 0.16);
}

.context-clear-button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.context-section-divider {
  height: 1px;
  margin: 8px 4px 6px;
  background: rgba(var(--ui-accent-rgb), 0.16);
}

.compression-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.compression-title > span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.compression-title small {
  color: var(--ui-subtle);
  font-size: 9px;
}

.compression-strategies {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 5px;
}

.compression-strategy {
  display: grid;
  min-width: 0;
  min-height: 34px;
  grid-template-columns: minmax(0, 1fr) 13px;
  align-items: center;
  gap: 3px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  border-radius: 8px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
  padding: 0 6px;
}

.compression-strategy span {
  overflow: hidden;
  font-size: 10px;
  font-weight: 750;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.compression-strategy.active {
  border-color: rgba(var(--ui-accent-rgb), 0.4);
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-accent);
}

.compression-strategy:disabled,
.compression-toggle:disabled,
.compression-model select:disabled {
  cursor: not-allowed;
  opacity: 0.48;
}

.compression-toggle {
  display: grid;
  min-width: 0;
  min-height: 48px;
  grid-template-columns: minmax(0, 1fr) 38px;
  align-items: center;
  gap: 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 5px 7px;
  text-align: left;
}

.compression-toggle:hover:not(:disabled) {
  background: rgba(var(--ui-accent-rgb), 0.08);
}

.compression-toggle > span:first-child {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.compression-toggle strong {
  font-size: 11px;
}

.compression-toggle small {
  color: var(--ui-subtle);
  font-size: 9px;
}

.switch.compact {
  width: 38px;
  height: 24px;
  pointer-events: none;
}

.switch.compact::after {
  width: 16px;
  height: 16px;
}

.switch.compact.on::after {
  transform: translateX(14px);
}

.compression-model {
  display: grid;
  gap: 5px;
  color: var(--ui-muted);
  font-size: 10px;
  font-weight: 750;
  padding: 2px 7px;
}

.compression-model select {
  width: 100%;
  min-width: 0;
  height: 32px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: var(--ui-bg);
  color: var(--ui-text);
  font: inherit;
  padding: 0 8px;
}

.compression-state {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 2px 7px;
  color: var(--ui-info);
  font-size: 10px;
  line-height: 1.45;
}

.compression-state.error {
  color: var(--ui-danger);
}

.compression-retry {
  min-height: 30px;
  border: 1px solid rgba(var(--ui-info-rgb), 0.28);
  border-radius: 8px;
  background: rgba(var(--ui-info-rgb), 0.08);
  color: var(--ui-info);
  cursor: pointer;
  font-size: 10px;
  font-weight: 750;
}

.compression-retry:disabled {
  cursor: not-allowed;
  opacity: 0.48;
}

.model-popover {
  right: auto;
  left: 0;
  width: min(300px, calc(100vw - 48px));
}

.model-popover-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 800;
  padding: 2px 8px 6px;
}

.model-popover-title small {
  color: var(--ui-subtle);
  font-size: 10px;
  font-weight: 700;
}

.model-options {
  display: grid;
  max-height: 260px;
  gap: 4px;
  overflow: auto;
}

.model-item {
  display: grid;
  min-height: 36px;
  min-width: 0;
  grid-template-columns: 18px minmax(0, 1fr) 18px;
  align-items: center;
  gap: 8px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 8px;
  text-align: left;
}

.model-item:hover,
.model-item.active {
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-text);
}

.model-item.active,
.model-item svg {
  color: var(--ui-accent);
}

.model-item span {
  overflow: hidden;
  font-size: 12px;
  font-weight: 750;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-popover-empty {
  margin: 6px 8px 2px;
  color: var(--ui-subtle);
  font-size: 11px;
  line-height: 1.5;
}

.effort-title {
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 800;
  padding: 2px 8px 6px;
}

.effort-item {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) 18px;
  gap: 8px;
  align-items: center;
  min-height: 34px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  font-size: 13px;
  font-weight: 750;
  padding: 0 8px;
  text-align: left;
}

.effort-item:hover,
.effort-item.active {
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-text);
}

.effort-item.active {
  color: var(--ui-accent);
}

.effort-icon,
.effort-check {
  color: var(--ui-accent);
  stroke-width: 2.2;
}

.tool-icon,
.chevron {
  flex: 0 0 auto;
  color: var(--ui-accent);
  stroke-width: 2.2;
}

.chevron {
  margin-left: auto;
  color: var(--ui-subtle);
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .collaboration-popover {
    right: 14px;
    left: 14px;
    width: auto;
  }

  .input-row {
    grid-template-columns: minmax(0, 1fr);
    padding: 14px;
  }

  .send-button {
    width: 46px;
    height: 46px;
    justify-self: end;
  }

  .generation-control {
    top: -38px;
    right: 8px;
    left: auto;
  }

  .singing-pill {
    flex: 1 1 auto;
  }

  .token-count {
    display: none;
  }

  .tool-select {
    width: 100%;
    max-width: none;
    justify-content: flex-start;
  }

  .tool-popover-anchor {
    width: 100%;
  }

  .effort-popover {
    right: 0;
    left: auto;
    width: min(220px, 100%);
  }

  .model-popover {
    right: 0;
    left: auto;
    width: min(300px, 100%);
  }

  .skill-popover {
    right: 0;
    left: auto;
    width: min(320px, 100%);
  }

  .slash-skill-picker {
    right: 0;
    left: auto;
    width: min(360px, 100%);
  }
}

@media (max-width: 520px) {
  .collaboration-item {
    grid-template-columns: 28px minmax(0, 1fr) 46px;
  }

  .collaboration-copy span {
    white-space: normal;
  }

  .toolbar-left {
    gap: 8px;
  }

  .tool-button,
  .tool-select {
    min-height: 34px;
    font-size: 13px;
    padding: 0 10px;
  }
}

/* 主行使用容器宽度分配，次要控制保留在可滚动浮层中。 */
.composer {
  padding: 12px clamp(12px, 3cqw, 28px) 18px;
  max-height: 58dvh;
  overflow-y: auto;
}
.composer-panel {
  max-width: 920px;
  margin-inline: auto;
  border-radius: 15px;
  border: 1px solid var(--ui-border);
  background: var(--ui-surface);
  box-shadow: 0 3px 18px rgba(var(--ui-text-rgb), 0.04);
}
.input-row {
  grid-template-columns: minmax(0, 1fr) 38px;
  align-items: end;
  gap: 8px;
  padding: 15px 15px 8px;
}
.input-row textarea {
  min-height: 64px;
  max-height: 180px;
  font-family: var(--ui-font);
  font-size: 14px;
  line-height: 1.6;
}
.send-button {
  width: 34px;
  height: 34px;
  grid-column: auto;
  justify-self: end;
  border-radius: 10px;
  background: var(--ui-accent);
  color: var(--ui-on-accent);
}
.toolbar {
  display: flex;
  gap: 8px;
  padding: 6px 10px 10px;
  border-top: 0;
}
.toolbar-left {
  display: flex;
  flex: 1;
  flex-wrap: nowrap;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.toolbar-left .model-popover-anchor {
  flex: 1;
  min-width: 0;
  max-width: 240px;
  width: auto;
}
.toolbar-left .model-popover-anchor .tool-select {
  width: 100%;
  min-width: 0;
  justify-content: flex-start;
}
.toolbar-left .model-popover-anchor .tool-select span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.toolbar-left .tool-button {
  flex: 0 0 30px;
  padding: 6px;
  height: 30px;
  border: 0;
  background: transparent;
}
.toolbar-left .tool-select {
  border: 0;
  background: transparent;
  height: 30px;
}
.toolbar-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  padding: 14px;
}
.toolbar-options-title {
  grid-column: 1 / -1;
  color: var(--ui-muted);
  font-size: 12px;
  margin: 0 0 4px;
}
.toolbar-options .tool-button,
.toolbar-options .tool-select {
  width: 100%;
  justify-content: center;
}
.toolbar-options .tool-popover-anchor {
  min-width: 0;
  width: auto;
}
.drag-over .composer-panel {
  outline: 2px solid var(--ui-accent);
}
.drop-hint {
  color: var(--ui-warning);
  font-size: 12px;
}

.composer {
  padding: 12px 18px 16px;
}
.composer-panel {
  border-radius: 7px;
  background: var(--ui-bg);
  box-shadow: none;
  max-width: 960px;
}
.input-row {
  grid-template-columns: minmax(0, 1fr);
  padding: 12px 14px 4px;
}
.input-row textarea {
  min-height: 72px;
  font-size: 13px;
}
.toolbar {
  padding: 10px 12px;
}
.toolbar-left {
  width: 100%;
}
.toolbar-left .model-popover-anchor {
  margin-left: auto;
  max-width: 220px;
}
.toolbar-left .tool-button {
  height: 29px;
  min-height: 29px;
  flex-basis: 28px;
  color: var(--ui-muted);
}
.toolbar-left .model-popover-anchor .tool-select {
  font-size: 11px;
  min-height: 29px;
  height: 29px;
}
.toolbar-left .send-button {
  flex: 0 0 30px;
  width: 30px;
  height: 30px;
  margin-left: 3px;
  background: var(--ui-text);
  color: var(--ui-bg);
  border-radius: 6px;
}
@container (max-width: 420px) {
  .toolbar-left {
    gap: 1px;
  }
  .toolbar-left .model-popover-anchor {
    max-width: 145px;
  }
  .toolbar-left .current-approval {
    display: none;
  }
}
</style>
