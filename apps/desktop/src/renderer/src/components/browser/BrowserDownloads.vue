<script setup lang="ts">
import { ArrowUpRight, FileDown, FolderOpen, X } from '@lucide/vue'
import type { BrowserDownload } from '../../../../preload/browserTypes'

defineProps<{ downloads: BrowserDownload[] }>()
const emit = defineEmits<{
  cancel: [id: string]
  open: [id: string]
  show: [id: string]
  close: []
}>()

const statusLabel: Record<BrowserDownload['status'], string> = {
  downloading: '下载中',
  saving: '正在保存',
  completed: '已下载',
  cancelled: '已取消',
  failed: '下载失败'
}
const byteFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 })
const isMac = /Mac/.test(navigator.platform)
const revealLabel = isMac ? '在 Finder 中显示' : '在文件夹中显示'

function bytes(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1048576) return `${byteFormat.format(size / 1024)} KB`
  return `${byteFormat.format(size / 1048576)} MB`
}
</script>

<template>
  <section id="browser-downloads" class="downloads" aria-labelledby="downloads-title">
    <header>
      <h2 id="downloads-title">下载</h2>
      <button type="button" aria-label="收起下载列表" title="收起" @click="emit('close')">
        <X :size="15" />
      </button>
    </header>
    <p v-if="!downloads.length" class="empty">暂无下载。</p>
    <ul v-else>
      <li v-for="item in downloads" :key="item.id" :data-download-status="item.status">
        <FileDown class="file-icon" :size="18" aria-hidden="true" />
        <div class="details">
          <span class="filename" :title="item.name">{{ item.name }}</span>
          <span class="status">
            {{ statusLabel[item.status] }}
            <template v-if="item.status === 'completed' && item.revealOnly">
              · 仅在{{ isMac ? ' Finder ' : '文件夹' }}中显示
            </template>
            <template v-if="item.status === 'downloading'">
              · {{ bytes(item.receivedBytes) }}
              <template v-if="item.totalBytes">/ {{ bytes(item.totalBytes) }}</template>
            </template>
          </span>
          <progress
            v-if="item.status === 'downloading'"
            :aria-label="`${item.name}下载进度`"
            :value="item.totalBytes ? item.receivedBytes : undefined"
            :max="item.totalBytes || 1"
          />
        </div>
        <div v-if="item.status === 'completed'" class="actions">
          <button
            v-if="!item.revealOnly"
            type="button"
            :aria-label="`打开 ${item.name}`"
            title="打开文件"
            @click="emit('open', item.id)"
          >
            <ArrowUpRight :size="16" />
          </button>
          <button
            type="button"
            :aria-label="`${revealLabel} ${item.name}`"
            :title="revealLabel"
            @click="emit('show', item.id)"
          >
            <FolderOpen :size="16" />
          </button>
        </div>
        <button
          v-else-if="item.status === 'downloading'"
          type="button"
          :aria-label="`取消下载 ${item.name}`"
          title="取消下载"
          @click="emit('cancel', item.id)"
        >
          <X :size="16" />
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.downloads {
  flex: 0 1 auto;
  min-height: 0;
  padding: 6px 10px 8px;
  border-bottom: 1px solid var(--ui-border);
  background: var(--ui-panel);
  color: var(--ui-text);
  font-size: 12px;
  overflow: auto;
  max-height: min(236px, 37vh);
}
.downloads header,
.downloads li,
.actions {
  display: flex;
  align-items: center;
  gap: 6px;
}
.downloads header {
  justify-content: space-between;
  padding-left: 5px;
}
.downloads h2 {
  margin: 0;
  font-size: inherit;
  font-weight: 600;
}
.downloads button {
  display: grid;
  flex: 0 0 26px;
  width: 26px;
  height: 26px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
}
.downloads button:hover {
  background: var(--ui-hover);
  color: var(--ui-text);
}
.downloads button:focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 1px;
}
.downloads ul {
  display: grid;
  gap: 4px;
  margin: 2px 0 0;
  padding: 0;
  list-style: none;
}
.downloads li {
  padding: 6px;
  border: 1px solid var(--ui-border);
  border-radius: 7px;
  background: var(--ui-surface);
}
.file-icon {
  flex-shrink: 0;
  color: var(--ui-muted);
}
.details {
  display: grid;
  flex: 1;
  min-width: 0;
  gap: 2px;
}
.filename {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.status,
.empty {
  color: var(--ui-muted);
}
.empty {
  margin: 3px 5px;
}
[data-download-status='failed'] .status {
  color: var(--ui-danger);
}
progress {
  width: 100%;
  height: 4px;
  margin: 2px 0;
  accent-color: var(--ui-accent);
}
</style>
