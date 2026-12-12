<script setup lang="ts">
import { X } from '@lucide/vue'
import MarkdownRenderer from '../chat/MarkdownRenderer.vue'
import WorkspaceImagePreview from './WorkspaceImagePreview.vue'
import { defineAsyncComponent } from 'vue'
const WorkspacePdfPreview = defineAsyncComponent(() => import('./WorkspacePdfPreview.vue'))
defineProps<{ path: string; content: string; kind: string; sourceUrl: string; html: string }>()
const emit = defineEmits<{ close: [] }>()
</script>
<template>
  <section class="pinned-preview" aria-label="固定的文件快照">
    <header>
      <span :title="path">{{ path }}<small>固定快照 · 只读</small></span
      ><button aria-label="关闭对照" @click="emit('close')"><X :size="14" /></button>
    </header>
    <div class="snapshot-body">
      <WorkspaceImagePreview
        v-if="kind === 'image'"
        :path="path"
        :source-url="sourceUrl"
        :loading="false"
        error=""
      />
      <WorkspacePdfPreview
        v-else-if="kind === 'pdf'"
        :source-url="sourceUrl"
        :loading="false"
        error=""
      />
      <iframe
        v-else-if="html"
        :srcdoc="html"
        sandbox=""
        referrerpolicy="no-referrer"
        title="固定文档快照"
      />
      <div
        v-else-if="/\.md(?:own)?$/i.test(path)"
        data-quote-source="file"
        :data-quote-label="path"
      >
        <MarkdownRenderer :content="content" />
      </div>
      <pre v-else data-quote-source="file" :data-quote-label="path">{{
        content || '此文件没有可显示的文本快照。'
      }}</pre>
    </div>
  </section>
</template>
<style scoped>
.pinned-preview {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--ui-surface);
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px;
  border-bottom: 1px solid var(--ui-border);
  font-size: 12px;
}
header span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
small {
  display: block;
  color: var(--ui-muted);
  font-size: 10px;
}
button {
  color: var(--ui-muted);
  background: transparent;
  border: 0;
  padding: 5px;
}
.snapshot-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.snapshot-body > :deep(.media-preview) {
  height: 100%;
}
.snapshot-body > :deep(.markdown-body) {
  padding: 16px;
}
pre {
  margin: 0;
  padding: 15px;
  font-size: 12px;
  white-space: pre;
  overflow: auto;
}
iframe {
  width: 100%;
  height: 100%;
  border: 0;
}
</style>
