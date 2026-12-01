<script setup lang="ts">
import { AlertTriangle, LoaderCircle, RefreshCcw, ScrollText } from '@lucide/vue'
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useServicesStore } from '../stores/services'

const servicesStore = useServicesStore()
const { actionError, actionPending, overall, readyLoaderError, snapshot, statusError } =
  storeToRefs(servicesStore)

const isVisible = computed(
  () => overall.value !== 'ready' || Boolean(statusError.value) || Boolean(readyLoaderError.value)
)
const statusCopy = computed(() => {
  if (actionError.value) return actionError.value
  if (readyLoaderError.value) return readyLoaderError.value
  if (statusError.value) return statusError.value
  const copy = {
    stopped: '本地服务尚未启动。',
    starting: '本地服务启动中，业务数据将在就绪后自动加载。',
    ready: '',
    recovering: '本地服务正在恢复，已保留当前页面状态。',
    degraded: 'AI 编排服务暂不可用，历史与设置仍可浏览。',
    failed: '本地业务服务启动失败，请使用恢复入口处理。'
  }
  return copy[overall.value]
})
const showAiActions = computed(
  () => snapshot.value?.businessApi.phase === 'ready' && snapshot.value.aiService.phase === 'failed'
)
</script>

<template>
  <section
    v-if="isVisible"
    class="service-banner"
    :class="[`status-${overall}`, { 'has-load-error': readyLoaderError }]"
    role="status"
  >
    <LoaderCircle
      v-if="overall === 'starting' || overall === 'recovering'"
      class="spin"
      :size="16"
    />
    <AlertTriangle v-else :size="16" />
    <span>{{ statusCopy }}</span>
    <div v-if="showAiActions" class="banner-actions">
      <button
        type="button"
        :disabled="actionPending"
        title="重新启动 AI 服务"
        @click="servicesStore.restart('ai_service')"
      >
        <RefreshCcw :size="14" />
        重新启动
      </button>
      <button
        type="button"
        :disabled="actionPending"
        title="打开 AI 服务日志"
        @click="servicesStore.openLogs('ai_service')"
      >
        <ScrollText :size="14" />
        打开日志
      </button>
    </div>
  </section>
</template>

<style scoped>
.service-banner {
  display: grid;
  min-width: 0;
  min-height: 38px;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  background: var(--ui-bg);
  color: var(--ui-accent);
  padding: 0 14px;
  font-size: 12px;
  line-height: 1.4;
}
.service-banner.status-degraded,
.service-banner.status-failed,
.service-banner.has-load-error {
  border-color: rgba(var(--ui-danger-rgb), 0.28);
  background: var(--ui-bg);
  color: var(--ui-danger);
}
.service-banner > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.banner-actions {
  display: flex;
  gap: 6px;
}
.banner-actions button {
  display: inline-flex;
  min-height: 28px;
  align-items: center;
  gap: 5px;
  border: 1px solid currentColor;
  border-radius: 7px;
  background: transparent;
  color: inherit;
  cursor: pointer;
  padding: 0 8px;
  font-size: 11px;
}
.banner-actions button:disabled {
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
@media (max-width: 760px) {
  .service-banner {
    grid-template-columns: 18px minmax(0, 1fr);
    padding: 7px 10px;
  }
  .service-banner > span {
    white-space: normal;
  }
  .banner-actions {
    grid-column: 1 / -1;
  }
}
</style>
