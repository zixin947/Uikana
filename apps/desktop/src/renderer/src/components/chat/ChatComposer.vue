<script setup lang="ts">
import {
  CornerDownLeft,
  MoreHorizontal,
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
  Map as MapIcon,
  Paperclip,
  SearchX,
  Sparkles,
  Square,
  Target,
  X,
  Zap
} from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { permissionModes } from '../../lib/agentPermissionMode'
import { useServicesStore } from '../../stores/services'
import { useSettingsStore } from '../../stores/settings'
import { useRagStore } from '../../stores/rag'
import { useExtensionsStore } from '../../stores/extensions'

import FloatingPanel from '../layout/FloatingPanel.vue'
import ComposerInput from './ComposerInput.vue'
import { useComposerDraftsStore } from '../../stores/composerDrafts'

const emit = defineEmits<{ rewind: [] }>()
const isToolbarMenuOpen = ref(false)
const composerInput = ref<InstanceType<typeof ComposerInput> | null>(null)
const toolbarMoreRef = ref<HTMLElement | null>(null)
const isAttachMenuOpen = ref(false)
const attachMenuRef = ref<HTMLElement | null>(null)

type EffortLevel = 'auto' | 'low' | 'medium' | 'high'

const chatStore = useChatStore()
const composerDrafts = useComposerDraftsStore()
const activeDraft = computed(() => composerDrafts.get(chatStore.activeConversationId))
const isReadingAttachments = ref(false)
const settingsStore = useSettingsStore()
const servicesStore = useServicesStore()
const ragStore = useRagStore()
const extensionsStore = useExtensionsStore()
const {
  businessReady,
  canUseAi,
  readyCycle,
  snapshot: servicesSnapshot
} = storeToRefs(servicesStore)

const {
  activeConversationId,
  activePersistedConversationId,
  activeRagEnabled,
  activeToolApprovalMode,
  canClearContext,
  contextFileError,
  draft,
  generatedTokenCount,
  generationStartedAt,
  isGenerating,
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
  isCompacting: isManualCompressing,
  nativeContextNotice,
  nativeContextUsage,
  nativeGoal,
  nativePlan
} = storeToRefs(chatStore)
const isContextMenuOpen = ref(false)

const isGoalModeEnabled = ref(false)
const isModelMenuOpen = ref(false)
const isEffortMenuOpen = ref(false)
const isSkillMenuOpen = ref(false)
const effortLevel = ref<EffortLevel>('high')
const effortLevels: EffortLevel[] = ['auto', 'low', 'medium', 'high']
const contextMenuRef = ref<HTMLElement | null>(null)
const modelMenuRef = ref<HTMLElement | null>(null)
const modelTrigger = ref<HTMLButtonElement | null>(null)
const modelList = ref<HTMLElement | null>(null)
const modelScroll = ref<HTMLElement | null>(null)
const modelMenuId = useId()
const modelCursor = ref(0)
const effortMenuRef = ref<HTMLElement | null>(null)
const skillMenuRef = ref<HTMLElement | null>(null)
const generationNow = ref(Date.now())
let generationTimer: number | null = null

const permissionMode = computed(() => permissionModes[activeToolApprovalMode.value])
watch(activeConversationId, () => {
  isGoalModeEnabled.value = false
})
watch(activeToolApprovalMode, (mode) => {
  if (mode === 'plan') isGoalModeEnabled.value = false
})

const routedChannel = computed(() => settingsStore.routeFor('agent'))
const modelLabel = computed(
  () => routedChannel.value?.model || settings.value.model || 'deepseek-chat'
)
const modelOptions = computed(() => {
  return [...new Set([settings.value.model, ...availableModels.value].filter(Boolean))]
})

function modelOptionId(index: number): string {
  return `${modelMenuId}-option-${index}`
}

watch(
  modelCursor,
  (index) => {
    const list = modelScroll.value
    const option = document.getElementById(modelOptionId(index))
    if (!list || !option) return
    const top = option.offsetTop
    const bottom = top + option.offsetHeight
    if (top < list.scrollTop) list.scrollTop = top
    else if (bottom > list.scrollTop + list.clientHeight)
      list.scrollTop = bottom - list.clientHeight
  },
  { flush: 'post' }
)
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
    !isSavingToolSettings.value &&
    !isSavingConversationSetting.value &&
    !isSavingOverrides.value &&
    !isManualCompressing.value
)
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

  const collaborationMode = isGoalModeEnabled.value ? 'goal' : 'chat'
  void chatStore.sendDraft({ collaborationMode })
  isGoalModeEnabled.value = false
}

function toggleGoalMode(): void {
  isGoalModeEnabled.value = !isGoalModeEnabled.value
}

// 通过主进程打开系统文件选择器，并添加一个文本文件快照。
function attachTextFile(): void {
  isAttachMenuOpen.value = false
  void chatStore.selectContextFile()
}

function attachImages(): void {
  isAttachMenuOpen.value = false
  void composerInput.value?.selectImages()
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

function cyclePermissionMode(): void {
  const next = activeToolApprovalMode.value === 'plan' ? 'auto' : 'plan'
  void chatStore.updateToolApprovalMode(next)
}

// 打开或关闭上下文设置浮层。
function toggleContextMenu(): void {
  isContextMenuOpen.value = !isContextMenuOpen.value

  if (isContextMenuOpen.value) {
    isModelMenuOpen.value = false
    isEffortMenuOpen.value = false
    isSkillMenuOpen.value = false
  }
}

// 更新当前会话的上下文长度。

// 在当前最后一条消息后切换上下文分隔线。
function handleClearContext(): void {
  chatStore.clearContextAfterLatestMessage()
  isContextMenuOpen.value = false
}

// 打开或关闭模型选择浮层。
function toggleModelMenu(): void {
  if (isModelMenuOpen.value) {
    closeModelMenu()
    return
  }
  isContextMenuOpen.value = false
  isEffortMenuOpen.value = false
  isSkillMenuOpen.value = false
  modelCursor.value = Math.max(0, modelOptions.value.indexOf(settings.value.model))
  isModelMenuOpen.value = true
  void nextTick(() => modelList.value?.focus({ preventScroll: true }))
}

function closeModelMenu(restoreFocus = false): void {
  isModelMenuOpen.value = false
  if (restoreFocus) modelTrigger.value?.focus({ preventScroll: true })
}

function handleModelTriggerKey(event: KeyboardEvent): void {
  if (routedChannel.value || (event.key !== 'ArrowDown' && event.key !== 'ArrowUp')) return
  event.preventDefault()
  if (!isModelMenuOpen.value) toggleModelMenu()
}

function handleModelListKey(event: KeyboardEvent): void {
  if (event.key === 'Tab') {
    closeModelMenu(true)
    return
  }
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeModelMenu(true)
    return
  }
  const count = modelOptions.value.length
  if (!count || event.isComposing) return
  switch (event.key) {
    case 'ArrowDown':
      modelCursor.value = (modelCursor.value + 1) % count
      break
    case 'ArrowUp':
      modelCursor.value = (modelCursor.value + count - 1) % count
      break
    case 'Home':
      modelCursor.value = 0
      break
    case 'End':
      modelCursor.value = count - 1
      break
    case 'Enter':
    case ' ':
      setModel(modelOptions.value[modelCursor.value])
      break
    default:
      return
  }
  event.preventDefault()
}

// 切换当前模型并立即保存，确保下一条消息和下次启动都使用该模型。
function setModel(model: string): void {
  if (!canUseAi.value) return
  settingsStore.updateModel(model)
  closeModelMenu(true)
  settingsStore.saveSettings()
}

// 打开或关闭推理力度浮层。
function toggleEffortMenu(): void {
  isEffortMenuOpen.value = !isEffortMenuOpen.value

  if (isEffortMenuOpen.value) {
    isContextMenuOpen.value = false
    isModelMenuOpen.value = false
    isSkillMenuOpen.value = false
  }
}

function toggleSkillMenu(): void {
  isSkillMenuOpen.value = !isSkillMenuOpen.value

  if (isSkillMenuOpen.value) {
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
  if (!(target instanceof Node) || !attachMenuRef.value?.contains(target))
    isAttachMenuOpen.value = false

  if (!(target instanceof Node)) {
    return
  }

  const isInsideContextMenu = contextMenuRef.value?.contains(target)
  const isInsideEffortMenu = effortMenuRef.value?.contains(target)
  const isInsideModelMenu = modelMenuRef.value?.contains(target)
  const isInsideSkillMenu = skillMenuRef.value?.contains(target)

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
  isAttachMenuOpen.value = false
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
      <div v-if="isGenerating" class="generation-control">
        <span class="generation-dot" aria-hidden="true" />
        <span>正在处理</span>
        <span class="generation-elapsed" role="timer">· {{ generationElapsedSeconds }}s</span>
        <span v-if="generatedTokenCount > 0" class="token-count">
          约 {{ generatedTokenCount.toLocaleString() }} tokens
        </span>
      </div>

      <div
        v-if="
          selectedContextFiles.length ||
          pendingWorkspaceReferences.length ||
          selectedSkills.length ||
          contextFileError ||
          toolSettingsError ||
          ragConversationError ||
          isGoalModeEnabled ||
          nativeGoal ||
          nativePlan.length ||
          nativeContextNotice ||
          isManualCompressing ||
          activeRagRetrieval
        "
        class="context-file-area"
      >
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

        <div v-if="nativeGoal?.objective" class="goal-state-panel" aria-label="Agent 目标">
          <strong
            >目标 ·
            {{
              {
                running: '运行中',
                paused: '已暂停',
                stopped: '已停止',
                blocked: '阻塞',
                completed: '已完成',
                failed: '失败'
              }[nativeGoal.stopCause === 'manual' ? 'paused' : nativeGoal.status] ??
              nativeGoal.status
            }}</strong
          >
          <p>{{ nativeGoal.objective }}</p>
          <div class="mode-actions">
            <button
              v-if="
                nativeGoal.status === 'running' &&
                chatStore.activeAgentRuns[0]?.status === 'running'
              "
              class="mode-action"
              type="button"
              @click="chatStore.pauseGoal(chatStore.activeAgentRuns[0].id)"
            >
              暂停目标
            </button>
            <button
              v-if="['paused', 'stopped', 'blocked', 'cancelled'].includes(nativeGoal.status)"
              class="mode-action"
              type="button"
              :disabled="isGenerating || hasPendingAgentRun"
              @click="chatStore.resumeGoal()"
            >
              继续目标
            </button>
          </div>
        </div>
        <details v-if="nativePlan.length" class="goal-state-panel">
          <summary>
            计划 · {{ nativePlan.filter((step) => step.status === 'completed').length }} /
            {{ nativePlan.length }}
          </summary>
          <ul>
            <li v-for="(step, index) in nativePlan" :key="index">{{ step.content }}</li>
          </ul>
        </details>
        <p v-if="nativeContextNotice" class="rag-retrieval-status" role="status">
          {{ nativeContextNotice }}
        </p>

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

      <ComposerInput
        ref="composerInput"
        class="composer-editor"
        :disabled="!canUseAi"
        :placeholder="
          canUseAi
            ? hasPendingAgentRun
              ? '下一轮草稿…'
              : '输入消息…（@ 引用文件，/ 调用 Skill，# 使用 MCP；Enter 发送）'
            : servicesStore.aiUnavailableMessage
        "
        @send="handleSend"
        @busy="isReadingAttachments = $event"
      />

      <div class="toolbar">
        <div class="toolbar-left">
          <button
            ref="attachMenuRef"
            class="tool-button icon-only"
            type="button"
            title="附加文件或图片"
            aria-label="附加文件或图片"
            :class="{ active: isAttachMenuOpen }"
            :aria-expanded="isAttachMenuOpen"
            :disabled="!canUseAi"
            @click="isAttachMenuOpen = !isAttachMenuOpen"
          >
            <LoaderCircle
              v-if="isSelectingContextFile || isReadingAttachments"
              class="loading-icon"
              :size="16"
            />
            <Paperclip v-else :size="16" />
          </button>
          <FloatingPanel :open="isAttachMenuOpen" :anchor="attachMenuRef" :width="180"
            ><div class="attach-options" role="menu" aria-label="附加内容">
              <button
                type="button"
                role="menuitem"
                :disabled="isGenerating || isSelectingContextFile"
                @click="attachTextFile"
              >
                <FileText :size="15" />文本文件
              </button>
              <button
                type="button"
                role="menuitem"
                :disabled="isReadingAttachments"
                @click="attachImages"
              >
                <ImagePlus :size="15" />图片
              </button>
            </div></FloatingPanel
          >
          <button
            ref="toolbarMoreRef"
            class="tool-button icon-only"
            type="button"
            :class="{ active: isToolbarMenuOpen || isGoalModeEnabled }"
            :aria-expanded="isToolbarMenuOpen"
            aria-label="更多对话选项"
            title="目标推进、上下文、Skills 与知识检索"
            @click="isToolbarMenuOpen = !isToolbarMenuOpen"
          >
            <MoreHorizontal :size="16" />
          </button>
        </div>

        <div class="toolbar-right">
          <button
            class="tool-button icon-only permission-button"
            type="button"
            :aria-label="`权限模式：${permissionMode.label}，点击切换`"
            :aria-pressed="activeToolApprovalMode === 'plan'"
            :title="`${permissionMode.label} · ${permissionMode.description}`"
            :class="{ active: activeToolApprovalMode === 'plan' }"
            :disabled="!businessReady || !activePersistedConversationId || isSavingToolSettings"
            @click="cyclePermissionMode"
          >
            <MapIcon v-if="activeToolApprovalMode === 'plan'" :size="15" />
            <Zap v-else :size="15" />
          </button>
          <div ref="modelMenuRef" class="tool-popover-anchor model-popover-anchor">
            <button
              ref="modelTrigger"
              class="tool-select"
              type="button"
              aria-haspopup="listbox"
              :aria-label="`选择模型，当前模型 ${modelLabel}`"
              :title="routedChannel ? routedChannel.title + ' · ' + modelLabel : modelLabel"
              :aria-expanded="isModelMenuOpen"
              :aria-controls="isModelMenuOpen ? modelMenuId : undefined"
              :class="{ active: isModelMenuOpen }"
              :disabled="!canUseAi || isGenerating"
              @click="routedChannel ? settingsStore.openSettings('channels') : toggleModelMenu()"
              @keydown="handleModelTriggerKey"
            >
              <Gauge class="tool-icon" :size="14" />
              <span class="tool-label">{{ modelLabel }}</span>
              <ChevronsUpDown class="chevron" :size="12" />
            </button>

            <FloatingPanel :open="isModelMenuOpen" :anchor="modelMenuRef" from-corner>
              <div
                :id="modelMenuId"
                ref="modelList"
                class="model-popover"
                role="listbox"
                tabindex="-1"
                aria-label="选择模型"
                :aria-activedescendant="
                  modelOptions.length ? modelOptionId(modelCursor) : undefined
                "
                @keydown="handleModelListKey"
              >
                <div class="model-popover-title">
                  <span>模型</span>
                  <small v-if="availableModels.length">{{ availableModels.length }} 个可用</small>
                </div>

                <div ref="modelScroll" class="model-options">
                  <span
                    v-if="modelOptions.length"
                    class="model-highlight"
                    aria-hidden="true"
                    :style="{ '--model-row-index': modelCursor }"
                  />
                  <button
                    v-for="(model, index) in modelOptions"
                    :id="modelOptionId(index)"
                    :key="model"
                    class="model-item"
                    type="button"
                    role="option"
                    tabindex="-1"
                    :aria-selected="model === settings.model"
                    :class="{ active: model === settings.model }"
                    @pointermove="modelCursor = index"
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
              </div>
            </FloatingPanel>
          </div>
          <button
            class="send-button"
            type="button"
            :class="{ stopping: isGenerating }"
            :disabled="!isGenerating && !canSend"
            :aria-label="isGenerating ? '停止生成' : '发送消息'"
            :title="isGenerating ? '停止生成' : '发送消息 · Enter'"
            @click="isGenerating ? handleStopGeneration() : handleSend()"
          >
            <Square v-if="isGenerating" class="stop-icon" :size="13" aria-hidden="true" />
            <CornerDownLeft v-else :size="17" aria-hidden="true" />
          </button>
        </div>
        <FloatingPanel :open="isToolbarMenuOpen" :anchor="toolbarMoreRef" :width="340"
          ><div class="toolbar-options">
            <p class="toolbar-options-title">对话选项</p>
            <button
              class="tool-button"
              type="button"
              :aria-pressed="isGoalModeEnabled"
              :class="{ active: isGoalModeEnabled }"
              :disabled="!canUseAi || activeToolApprovalMode === 'plan'"
              title="持续推进直到目标完成"
              @click="toggleGoalMode"
            >
              <Target class="tool-icon" :size="14" />
              {{ isGoalModeEnabled ? '目标推进开' : '目标推进' }}
            </button>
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
                上下文
                <ChevronsUpDown class="chevron" :size="12" />
              </button>

              <FloatingPanel :open="isContextMenuOpen" :anchor="contextMenuRef"
                ><div class="context-popover" role="dialog" aria-label="上下文设置">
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
                    <span><Layers3 :size="14" />会话上下文</span>
                  </div>
                  <p v-if="nativeContextUsage" class="compression-state">
                    {{ nativeContextUsage.used.toLocaleString() }} /
                    {{ nativeContextUsage.size.toLocaleString() }} tokens
                  </p>
                  <button
                    class="context-clear-button"
                    type="button"
                    :disabled="isGenerating || hasPendingAgentRun || isManualCompressing"
                    @click="chatStore.requestManualContextCompression()"
                  >
                    {{ isManualCompressing ? '正在压缩…' : '立即压缩' }}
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
  --composer-padding-start: 8px;
  --composer-padding-end: 16px;
  position: relative;
  z-index: 8;
  display: flex;
  align-self: end;
  align-items: flex-end;
  padding: var(--composer-padding-start) clamp(10px, 3cqw, 18px) var(--composer-padding-end);
}

.composer-panel {
  --composer-gutter: 12px;
  --composer-attachments-max-height: min(96px, 18dvh);
  --composer-chip-border: color-mix(in srgb, var(--ui-border) 89%, var(--ui-text));
  --composer-chip-bg: rgba(var(--ui-text-rgb), 0.035);
  container-type: inline-size;
  display: flex;
  width: 100%;
  min-width: 0;
  max-width: 960px;
  min-height: 0;
  max-height: calc(58dvh - var(--composer-padding-start) - var(--composer-padding-end));
  flex-direction: column;
  margin-inline: auto;
  border: 1px solid var(--composer-chip-border);
  border-radius: var(--ui-radius);
  background: var(--ui-surface);
}

.composer-panel:focus-within {
  border-color: color-mix(in srgb, var(--ui-border) 74%, var(--ui-text));
}

.composer-editor {
  flex: 0 1 auto;
}

.popover-title {
  color: var(--ui-muted);
  font-size: 13px;
  font-weight: 800;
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

.context-file-area,
.workspace-reference-list,
.selected-skill-list {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-content: flex-start;
  align-items: center;
  gap: 6px;
}

/* 大量引用可单独滚动，编辑区和底部操作仍有空间。 */
.context-file-area {
  min-height: 0;
  max-height: var(--composer-attachments-max-height);
  flex: 0 1 auto;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 10px var(--composer-gutter) 0;
}

.context-file,
.workspace-reference,
.selected-skill {
  display: inline-flex;
  max-width: min(320px, 100%);
  min-width: 0;
  min-height: 28px;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--composer-chip-border);
  border-radius: 6px;
  background: var(--composer-chip-bg);
  color: var(--ui-secondary);
  padding: 2px 4px 2px 7px;
  font-size: 12px;
  line-height: 1.3;
}

.context-file {
  min-height: 38px;
}

.context-file-icon,
.workspace-reference > svg,
.selected-skill > svg {
  flex: 0 0 auto;
  color: var(--ui-muted);
}

.context-file-icon {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border-radius: 4px;
  background: var(--ui-hover);
}

.mode-chip .context-file-icon {
  color: var(--ui-info);
}

.context-file-copy {
  display: grid;
  min-width: 0;
}

.context-file-copy strong,
.context-file-copy small,
.workspace-reference > span,
.selected-skill > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.context-file-copy strong {
  font-weight: 600;
}

.context-file-copy small {
  color: var(--ui-muted);
  font-size: 10px;
}

.context-file-remove,
.workspace-reference button,
.selected-skill button {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  place-items: center;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
  padding: 0;
}

.context-file-remove:hover,
.workspace-reference button:hover,
.selected-skill button:hover {
  background: var(--ui-hover);
  color: var(--ui-text);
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
  width: 100%;
  min-width: 0;
  gap: 8px;
  border: 1px solid rgba(var(--ui-success-rgb), 0.2);
  border-radius: 10px;
  background: rgba(var(--ui-success-rgb), 0.07);
  color: var(--ui-text);
  padding: 10px 12px;
  overflow-wrap: anywhere;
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
  width: 100%;
  margin: 0;
  color: var(--ui-danger);
  font-size: 12px;
  line-height: 1.5;
}

.rag-retrieval-status {
  width: 100%;
  margin: 0;
  color: var(--ui-accent);
  font-size: 12px;
  line-height: 1.5;
}

.rag-retrieval-status.degraded {
  color: var(--ui-accent);
}

.generation-control {
  display: flex;
  min-width: 0;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  padding: 9px var(--composer-gutter) 0;
  color: var(--ui-secondary);
  font-size: 12px;
  line-height: 1.4;
}

.generation-dot {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: var(--ui-info);
  animation: generation-pulse 1.6s ease-in-out infinite;
}

.generation-elapsed,
.token-count {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.token-count {
  margin-inline-start: 3px;
  padding-inline-start: 8px;
  border-inline-start: 1px solid var(--composer-chip-border);
  color: var(--ui-muted);
}

@keyframes generation-pulse {
  50% {
    opacity: 0.42;
  }
}

@media (prefers-reduced-motion: reduce) {
  .generation-dot {
    animation: none;
  }
}

.loading-icon {
  animation: spin 900ms linear infinite;
}

.toolbar {
  display: flex;
  min-width: 0;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 8px 8px;
}

.toolbar-left,
.toolbar-right {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 4px;
}

.toolbar-left {
  flex: 0 0 auto;
}

.toolbar-right {
  justify-content: flex-end;
  margin-inline-start: auto;
}

.toolbar-left .tool-button,
.toolbar-right .tool-select,
.send-button {
  height: 32px;
  min-height: 32px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-muted);
  transition:
    background-color 140ms ease-out,
    color 140ms ease-out;
}

.toolbar-left .tool-button,
.send-button {
  display: grid;
  width: 32px;
  flex: 0 0 32px;
  place-items: center;
  padding: 0;
}

.toolbar :is(.tool-button, .tool-select, .send-button):not(:disabled):hover,
.toolbar :is(.tool-button, .tool-select).active {
  background: var(--ui-hover);
  color: var(--ui-text);
}

.toolbar :is(.tool-button, .tool-select, .send-button):focus-visible {
  outline: 2px solid var(--ui-info);
  outline-offset: 1px;
}

.toolbar-right .model-popover-anchor {
  max-width: 224px;
  min-width: 0;
  flex: 0 1 auto;
}

.toolbar-right .tool-select {
  width: 100%;
  justify-content: flex-start;
  gap: 5px;
  padding: 0 7px;
  font-size: 12px;
  font-weight: 500;
}

.toolbar-right .tool-icon {
  color: inherit;
}

.send-button {
  cursor: pointer;
  transition-property: background-color;
}

.send-button:not(:disabled) {
  background: var(--ui-accent-soft);
  color: var(--ui-text);
}

.send-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.send-button.stopping {
  background: rgba(var(--ui-danger-rgb), 0.13);
  color: var(--ui-danger);
}

.toolbar .send-button.stopping:hover {
  background: rgba(var(--ui-danger-rgb), 0.22);
  color: var(--ui-danger);
}

.stop-icon {
  fill: currentColor;
  stroke-width: 0;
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

.tool-button:not(:disabled):hover,
.tool-select:not(:disabled):hover {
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
  --model-row-height: 36px;
  --model-row-gap: 4px;
  position: relative;
  display: grid;
  max-height: 260px;
  gap: var(--model-row-gap);
  overflow: auto;
}

.model-highlight {
  position: absolute;
  inset: 0 0 auto;
  height: var(--model-row-height);
  border-radius: 9px;
  background: var(--ui-hover);
  transform: translateY(
    calc(var(--model-row-index) * (var(--model-row-height) + var(--model-row-gap)))
  );
  transition: transform 180ms cubic-bezier(0.77, 0, 0.175, 1);
  pointer-events: none;
}

.model-item {
  position: relative;
  display: grid;
  height: var(--model-row-height);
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

.model-item.active,
.model-item svg {
  color: var(--ui-accent);
}
@media (prefers-reduced-motion: reduce) {
  .model-highlight {
    transition: none;
  }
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

@media (max-height: 639px) {
  .composer {
    --composer-padding-start: 6px;
    --composer-padding-end: 10px;
  }
}

@container (max-width: 360px) {
  .toolbar-left {
    gap: 1px;
  }

  .toolbar-left .tool-button {
    width: 28px;
    flex-basis: 28px;
  }
}

@container (max-width: 284px) {
  .toolbar {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 4px;
    padding-block-start: 0;
  }

  .toolbar-left {
    flex-wrap: wrap;
  }

  .toolbar-right {
    margin-inline-start: 0;
  }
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
/* 三行高输入区、6px 圆角、与正文同宽。 */
.composer-panel {
  max-width: 948px;
  border-radius: 6px;
  border-color: rgba(var(--ui-text-rgb), 0.08);
  background: var(--ui-surface);
}
.composer-panel :deep(.composer-input) {
  font-size: 15px;
  line-height: 25px;
}
.composer-panel :deep(textarea) {
  min-height: calc(3 * 25px + 2 * var(--composer-input-padding) + 8px);
  padding-top: 12px;
}
.toolbar-right .permission-button {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
}
.toolbar-right .permission-button:hover:enabled,
.toolbar-right .permission-button.active {
  background: var(--ui-hover);
  color: var(--ui-text);
}
.attach-options {
  display: grid;
  padding: 4px;
}
.attach-options button {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.attach-options button:hover:enabled {
  background: var(--ui-hover);
}
.attach-options button:disabled {
  opacity: 0.45;
  cursor: default;
}
.composer-panel :deep(textarea::placeholder) {
  color: rgba(var(--ui-text-rgb), 0.35);
}
</style>
