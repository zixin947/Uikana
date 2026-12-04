<script setup lang="ts">
import { computed } from 'vue'
import { ArchiveRestore, ArrowLeft, MessageSquare } from '@lucide/vue'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useConversationPreferencesStore } from '../../stores/conversationPreferences'

const chat = useChatStore()
const ui = useInterfaceStore()
const preferences = useConversationPreferencesStore()
const archived = computed(() =>
  chat.conversations.filter((item) => preferences.has('archived', item.id))
)

function open(id: string): void {
  chat.selectConversation(id)
  ui.showPage('chat')
}

function restore(id: string): void {
  preferences.toggle('archived', id)
  ui.notify('会话已恢复到侧栏')
}
</script>

<template>
  <section class="archive" aria-label="已归档会话">
    <header data-window-drag>
      <button aria-label="返回会话" @click="ui.showPage('chat')"><ArrowLeft :size="17" /></button>
      <h1>已归档</h1>
    </header>
    <div class="archive-list">
      <p v-if="!archived.length">暂无归档会话</p>
      <article v-for="item in archived" :key="item.id">
        <button class="archive-open" @click="open(item.id)">
          <MessageSquare :size="16" />{{ item.title }}
        </button>
        <button @click="restore(item.id)"><ArchiveRestore :size="16" />恢复到侧栏</button>
      </article>
    </div>
  </section>
</template>

<style scoped>
.archive {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
}
.archive header,
.archive article,
.archive button {
  display: flex;
  align-items: center;
  gap: 10px;
}
.archive header {
  min-height: var(--ui-header-height);
  padding: 0 16px;
  border-bottom: 1px solid var(--ui-border);
}
.archive h1 {
  font-size: 14px;
}
.archive-list {
  overflow: auto;
  padding: 16px;
}
.archive-list p {
  color: var(--ui-muted);
}
.archive article {
  padding: 6px;
  border-bottom: 1px solid var(--ui-border);
}
.archive button {
  padding: 6px 8px;
  border-radius: 6px;
  color: var(--ui-text);
  text-align: left;
}
.archive button:hover {
  background: var(--ui-hover);
}
.archive-open {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
