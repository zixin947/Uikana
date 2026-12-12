<script setup lang="ts">
import { AlertTriangle, LoaderCircle, RefreshCcw, ScrollText } from '@lucide/vue'
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useServicesStore } from '../stores/services'
import { useChatStore } from '../stores/chat'
import { useComposerDraftsStore } from '../stores/composerDrafts'

const servicesStore = useServicesStore()
const chat = useChatStore()
const drafts = useComposerDraftsStore()
const current = computed(() =>
  chat.activeConversation && chat.activeConversationId
    ? drafts.get(chat.activeConversationId)
    : null
)
const {
  actionError,
  actionPending,
  businessReady,
  overall,
  readyLoaderError,
  readyLoaderPending,
  statusError
} = storeToRefs(servicesStore)

const isDataLoadRecovery = computed(() => businessReady.value && Boolean(readyLoaderError.value))
const title = computed(() => {
  if (isDataLoadRecovery.value) return '本地数据加载失败'
  return overall.value === 'failed' ? '本地业务服务启动失败' : '本地服务仍在准备中'
})
const description = computed(() => {
  if (readyLoaderError.value) return readyLoaderError.value
  if (statusError.value) return statusError.value
  if (overall.value === 'recovering')
    return '服务正在恢复。当前内容会保留，就绪后只重新加载可安全读取的数据。'
  return '可以重新启动本地服务，或打开日志查看详细原因。'
})
</script>

<template>
  <section class="recovery-view" role="alert" aria-live="polite">
    <div class="recovery-content">
      <span class="recovery-icon" aria-hidden="true"><AlertTriangle :size="24" /></span>
      <h1>{{ title }}</h1>
      <p>{{ description }}</p>
      <p v-if="actionError" class="action-error">{{ actionError }}</p>
      <label v-if="current" class="draft">
        {{ chat.activeConversation?.title }} · 离线草稿
        <textarea v-model="current.text" placeholder="恢复连接后可以继续编辑和发送" rows="4" />
        <small v-if="drafts.persistenceError">{{ drafts.persistenceError }}</small>
      </label>
      <div class="recovery-actions">
        <button
          class="primary"
          type="button"
          :disabled="actionPending || readyLoaderPending"
          @click="
            isDataLoadRecovery
              ? servicesStore.retryBusinessReadyLoader()
              : servicesStore.restart('all')
          "
        >
          <LoaderCircle v-if="actionPending || readyLoaderPending" class="spin" :size="16" />
          <RefreshCcw v-else :size="16" />
          {{ isDataLoadRecovery ? '重新加载' : '重新启动' }}
        </button>
        <button
          type="button"
          :disabled="actionPending || readyLoaderPending"
          @click="servicesStore.openLogs('all')"
        >
          <ScrollText :size="16" />
          打开日志
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.draft {
  display: grid;
  gap: 8px;
  color: var(--ui-muted);
  text-align: left;
  font-size: 13px;
}
.draft textarea {
  resize: vertical;
  color: var(--ui-text);
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  padding: 10px;
  border-radius: 8px;
  font: inherit;
}
.recovery-view {
  overflow: auto;
  display: grid;
  min-width: 0;
  min-height: 0;
  grid-column: 1 / -1;
  place-items: center;
  background: var(--ui-bg);
  padding: 24px;
}
.recovery-content {
  display: grid;
  width: min(520px, 100%);
  justify-items: center;
  gap: 12px;
  color: var(--ui-text);
  text-align: center;
}
.recovery-icon {
  display: grid;
  width: 48px;
  height: 48px;
  place-items: center;
  border: 1px solid rgba(var(--ui-danger-rgb), 0.32);
  border-radius: 8px;
  background: rgba(var(--ui-danger-rgb), 0.1);
  color: var(--ui-danger);
}
h1,
p {
  margin: 0;
}
h1 {
  color: var(--ui-text);
  font-size: 20px;
  letter-spacing: 0;
}
p {
  color: var(--ui-muted);
  font-size: 13px;
  line-height: 1.6;
}
.action-error {
  color: var(--ui-danger);
}
.recovery-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}
.recovery-actions button {
  display: inline-flex;
  min-height: 38px;
  align-items: center;
  gap: 7px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.28);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.06);
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 13px;
}
.recovery-actions button.primary {
  border-color: rgba(var(--ui-accent-rgb), 0.5);
  background: rgba(var(--ui-accent-rgb), 0.16);
  color: var(--ui-accent);
}
.recovery-actions button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}
.spin {
  animation: spin 900ms linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
