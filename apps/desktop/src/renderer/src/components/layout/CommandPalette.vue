<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { Search, MessageSquare, Plus, Settings, Terminal, X } from '@lucide/vue'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'
import { useTerminalJobsStore } from '../../stores/terminalJobs'
import { useDialogFocus } from '../../lib/useDialogFocus'

const ui = useInterfaceStore()
const chat = useChatStore()
const settings = useSettingsStore()
const terminal = useTerminalJobsStore()
const { paletteOpen } = storeToRefs(ui)
const dialog = ref<HTMLElement | null>(null)
const query = ref('')
const results = computed(() =>
  chat.conversations
    .filter((item) =>
      item.title.toLocaleLowerCase().includes(query.value.trim().toLocaleLowerCase())
    )
    .slice(0, 40)
)
watch(paletteOpen, () => {
  query.value = ''
})
function close(): void {
  ui.paletteOpen = false
}
function open(id: string): void {
  ui.showPage('chat')
  chat.selectConversation(id)
  close()
}
function create(): void {
  ui.showPage('chat')
  chat.createConversation()
  close()
}
function configure(): void {
  close()
  settings.openSettings()
}
function showTerminal(): void {
  ui.showPage('chat')
  terminal.openPanel()
  close()
}
useDialogFocus(dialog, paletteOpen, close)
</script>

<template>
  <Teleport to="body">
    <div v-if="paletteOpen" class="palette-layer" @click.self="close">
      <section
        ref="dialog"
        class="palette"
        role="dialog"
        aria-modal="true"
        aria-label="搜索与命令"
        tabindex="-1"
      >
        <div class="search-field">
          <Search :size="19" /><input
            v-model="query"
            placeholder="搜索会话…"
            aria-label="搜索会话"
          /><button aria-label="关闭搜索" @click="close"><X :size="17" /></button>
        </div>
        <div class="palette-content">
          <div v-if="!query" class="quick-actions">
            <button @click="create"><Plus :size="16" />新建会话<kbd>⌘ N</kbd></button>
            <button @click="configure"><Settings :size="16" />打开设置<kbd>⌘ ,</kbd></button>
            <button @click="showTerminal"><Terminal :size="16" />终端任务<kbd>⌘ J</kbd></button>
          </div>
          <p class="results-label">已加载的会话 · {{ results.length }}</p>
          <button v-for="item in results" :key="item.id" class="result" @click="open(item.id)">
            <MessageSquare :size="16" /><span>{{ item.title }}</span>
          </button>
          <p v-if="!results.length" class="empty-search">没有找到匹配的会话</p>
        </div>
        <footer>使用 Tab 选择，Enter 打开，Esc 关闭</footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.palette-layer {
  position: fixed;
  inset: 0;
  z-index: 400;
  background: var(--ui-overlay);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: min(16vh, 120px) 16px 16px;
}
.palette {
  width: min(580px, 100%);
  max-height: 75dvh;
  background: var(--ui-elevated);
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 14px;
  box-shadow: var(--ui-shadow);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.search-field {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 17px;
  border-bottom: 1px solid var(--ui-border);
}
.search-field input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  outline: none;
}
.search-field button {
  border: 0;
  background: transparent;
  color: var(--ui-muted);
}
.palette-content {
  overflow: auto;
  padding: 10px;
}
.quick-actions button,
.result {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  border-radius: 8px;
  padding: 11px;
  text-align: left;
}
.quick-actions button:hover,
.result:hover {
  background: var(--ui-hover);
}
.result span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
kbd {
  margin-left: auto;
  font-size: 11px;
  color: var(--ui-muted);
}
.results-label,
.empty-search {
  margin: 10px;
  color: var(--ui-muted);
  font-size: 12px;
}
footer {
  border-top: 1px solid var(--ui-border);
  padding: 10px 18px;
  color: var(--ui-muted);
  font-size: 11px;
}
</style>
