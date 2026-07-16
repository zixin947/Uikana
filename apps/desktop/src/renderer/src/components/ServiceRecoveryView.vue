<script setup lang="ts">
import { AlertTriangle, LoaderCircle, RefreshCcw, ScrollText } from '@lucide/vue'
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useServicesStore } from '../stores/services'

const servicesStore = useServicesStore()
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
.recovery-view {
  display: grid;
  min-width: 0;
  min-height: 0;
  grid-column: 1 / -1;
  place-items: center;
  background: #15171d;
  padding: 24px;
}
.recovery-content {
  display: grid;
  width: min(520px, 100%);
  justify-items: center;
  gap: 12px;
  color: #d8d0c2;
  text-align: center;
}
.recovery-icon {
  display: grid;
  width: 48px;
  height: 48px;
  place-items: center;
  border: 1px solid rgba(230, 118, 101, 0.32);
  border-radius: 8px;
  background: rgba(230, 118, 101, 0.1);
  color: #ff9f91;
}
h1,
p {
  margin: 0;
}
h1 {
  color: #f4eee2;
  font-size: 20px;
  letter-spacing: 0;
}
p {
  color: #a9a092;
  font-size: 13px;
  line-height: 1.6;
}
.action-error {
  color: #ffb1a5;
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
  border: 1px solid rgba(187, 153, 85, 0.28);
  border-radius: 8px;
  background: rgba(187, 153, 85, 0.06);
  color: #d8d0c2;
  cursor: pointer;
  padding: 0 13px;
}
.recovery-actions button.primary {
  border-color: rgba(187, 153, 85, 0.5);
  background: rgba(187, 153, 85, 0.16);
  color: #f0d38d;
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
