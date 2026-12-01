<script setup lang="ts">
import { Download, RefreshCw, RotateCcw } from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

type UpdaterPhase =
  | 'idle'
  | 'checking'
  | 'available'
  | 'not_available'
  | 'downloading'
  | 'downloaded'
  | 'error'
  | 'unsupported'

interface UikanaUpdateInfo {
  version: string
  releaseName: string | null
  releaseDate: string | null
  releaseNotes: string | null
}

interface UikanaUpdateProgress {
  percent: number
  bytesPerSecond: number
  transferred: number
  total: number
}

interface UikanaUpdaterSnapshot {
  phase: UpdaterPhase
  currentVersion: string
  updateInfo: UikanaUpdateInfo | null
  progress: UikanaUpdateProgress | null
  error: string | null
  updatedAt: number
}

const snapshot = ref<UikanaUpdaterSnapshot>({
  phase: 'idle',
  currentVersion: '',
  updateInfo: null,
  progress: null,
  error: null,
  updatedAt: Date.now()
})
const actionError = ref('')
let unsubscribe: (() => void) | null = null

const isBusy = computed(() => ['checking', 'downloading'].includes(snapshot.value.phase))
const canCheck = computed(() => !isBusy.value)
const canDownload = computed(() => snapshot.value.phase === 'available')
const canInstall = computed(() => snapshot.value.phase === 'downloaded')
const progressPercent = computed(() => Math.round(snapshot.value.progress?.percent ?? 0))
const statusText = computed(() => {
  switch (snapshot.value.phase) {
    case 'checking':
      return '正在检查 GitHub Releases 上的新版本...'
    case 'available':
      return `发现新版本 ${snapshot.value.updateInfo?.version ?? ''}。`
    case 'not_available':
      return '当前已经是最新版本。'
    case 'downloading':
      return `正在下载更新包 ${progressPercent.value}%...`
    case 'downloaded':
      return '更新包已下载完成，重启后会安装。'
    case 'unsupported':
      return snapshot.value.error ?? '当前运行环境不支持自动更新。'
    case 'error':
      return snapshot.value.error ?? '更新检查失败。'
    default:
      return '可手动检查 Uikana 新版本。'
  }
})

onMounted(async () => {
  const updater = getUpdaterApi()
  if (!updater) {
    actionError.value = '当前窗口尚未加载更新桥接，请重启 Uikana 后再试。'
    snapshot.value = {
      ...snapshot.value,
      phase: 'unsupported',
      error: actionError.value,
      updatedAt: Date.now()
    }
    return
  }
  unsubscribe = updater.onStatusChanged((next) => {
    snapshot.value = next
    actionError.value = next.error ?? ''
  })
  try {
    snapshot.value = await updater.getStatus()
  } catch (error) {
    actionError.value = getReadableError(error, '读取更新状态失败。')
  }
})

onBeforeUnmount(() => {
  unsubscribe?.()
  unsubscribe = null
})

async function checkForUpdates(): Promise<void> {
  await runUpdaterAction((updater) => updater.check())
}

async function downloadUpdate(): Promise<void> {
  await runUpdaterAction((updater) => updater.download())
}

async function installUpdate(): Promise<void> {
  await runUpdaterAction((updater) => updater.install())
}

async function runUpdaterAction(
  action: (
    updater: NonNullable<typeof window.api.updater>
  ) => Promise<{ ok: boolean; snapshot: UikanaUpdaterSnapshot; error: string | null }>
): Promise<void> {
  actionError.value = ''
  const updater = getUpdaterApi()
  if (!updater) {
    actionError.value = '当前窗口尚未加载更新桥接，请重启 Uikana 后再试。'
    snapshot.value = {
      ...snapshot.value,
      phase: 'unsupported',
      error: actionError.value,
      updatedAt: Date.now()
    }
    return
  }
  try {
    const result = await action(updater)
    snapshot.value = result.snapshot
    if (!result.ok && result.error) {
      actionError.value = result.error
    }
  } catch (error) {
    actionError.value = getReadableError(error, '更新操作失败。')
  }
}

function getReadableError(error: unknown, fallback: string): string {
  return error instanceof Error && error.message.trim() ? `${fallback}${error.message}` : fallback
}

function getUpdaterApi(): typeof window.api.updater | null {
  return window.api?.updater ?? null
}
</script>

<template>
  <section class="update-panel">
    <div class="update-card" :class="snapshot.phase">
      <div>
        <span class="eyebrow">当前版本</span>
        <h3>{{ snapshot.currentVersion || '未知' }}</h3>
      </div>
      <p>{{ statusText }}</p>
    </div>

    <div v-if="snapshot.updateInfo" class="release-card">
      <div class="release-row">
        <span>线上版本</span>
        <strong>{{ snapshot.updateInfo.version }}</strong>
      </div>
      <div v-if="snapshot.updateInfo.releaseDate" class="release-row">
        <span>发布时间</span>
        <strong>{{ new Date(snapshot.updateInfo.releaseDate).toLocaleString() }}</strong>
      </div>
      <p v-if="snapshot.updateInfo.releaseNotes" class="release-notes">
        {{ snapshot.updateInfo.releaseNotes }}
      </p>
    </div>

    <div v-if="snapshot.phase === 'downloading'" class="progress-track">
      <div class="progress-bar" :style="{ width: `${progressPercent}%` }" />
    </div>

    <p class="hint">
      正式安装包会从 GitHub Releases 读取更新元数据并在应用内下载安装；开发模式只会提示不可用。
    </p>

    <p v-if="actionError" class="error-text" role="alert">
      {{ actionError }}
    </p>

    <div class="update-actions">
      <button type="button" class="ghost-button" :disabled="!canCheck" @click="checkForUpdates">
        <RefreshCw :class="{ spinning: snapshot.phase === 'checking' }" :size="14" />
        {{ snapshot.phase === 'checking' ? '检查中...' : '检查更新' }}
      </button>
      <button type="button" class="ghost-button" :disabled="!canDownload" @click="downloadUpdate">
        <Download :size="14" />
        下载更新
      </button>
      <button type="button" class="primary-button" :disabled="!canInstall" @click="installUpdate">
        <RotateCcw :size="14" />
        重启安装
      </button>
    </div>
  </section>
</template>

<style scoped>
.update-panel {
  display: flex;
  min-height: 0;
  flex-direction: column;
  gap: 16px;
  overflow: auto;
  padding: 22px;
}

.update-card,
.release-card {
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 12px;
  background: rgba(var(--ui-text-rgb), 0.04);
  padding: 14px;
}

.update-card.available,
.update-card.downloaded {
  border-color: rgba(var(--ui-accent-rgb), 0.42);
  background: rgba(var(--ui-accent-rgb), 0.1);
}

.update-card.error,
.update-card.unsupported {
  border-color: rgba(var(--ui-danger-rgb), 0.36);
  background: rgba(var(--ui-danger-rgb), 0.08);
}

.eyebrow,
.release-row span,
.hint {
  color: var(--ui-subtle);
  font-size: 12px;
}

.update-card h3 {
  margin: 5px 0 0;
  color: var(--ui-text);
  font-size: 20px;
}

.update-card p,
.release-notes {
  margin: 12px 0 0;
  color: var(--ui-text);
  font-size: 13px;
  line-height: 1.55;
  white-space: pre-wrap;
}

.release-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  min-height: 28px;
}

.release-row strong {
  color: var(--ui-accent);
  font-size: 13px;
}

.progress-track {
  height: 8px;
  overflow: hidden;
  border-radius: 999px;
  background: rgba(var(--ui-text-rgb), 0.08);
}

.progress-bar {
  height: 100%;
  border-radius: inherit;
  background: var(--ui-accent);
  transition: width 160ms ease;
}

.hint,
.error-text {
  margin: 0;
  line-height: 1.5;
}

.error-text {
  color: var(--ui-danger);
  font-size: 13px;
}

.update-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.ghost-button,
.primary-button {
  display: inline-flex;
  height: 38px;
  align-items: center;
  gap: 7px;
  border-radius: 8px;
  cursor: pointer;
  padding: 0 14px;
  font-weight: 750;
}

.ghost-button {
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  background: transparent;
  color: var(--ui-text);
}

.primary-button {
  border: 0;
  background: var(--ui-accent);
  color: var(--ui-bg);
}

.ghost-button:disabled,
.primary-button:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.spinning {
  animation: spin 800ms linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
