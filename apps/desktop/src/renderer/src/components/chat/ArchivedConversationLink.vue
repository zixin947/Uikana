<script setup lang="ts">
import { Archive } from '@lucide/vue'
import { useChatStore } from '../../stores/chat'
import { useConversationPreferencesStore } from '../../stores/conversationPreferences'
import { useInterfaceStore } from '../../stores/interface'

const chat = useChatStore()
const preferences = useConversationPreferencesStore()
const ui = useInterfaceStore()

function openArchive(): void {
  ui.archiveTab = preferences.has('archived', chat.activeConversationId)
    ? 'conversations'
    : 'projects'
  ui.showPage('archived')
}
</script>

<template>
  <button
    v-if="chat.activeConversationArchived"
    type="button"
    class="archived-conversation-link"
    aria-label="已归档，返回归档列表"
    title="返回归档列表"
    data-window-no-drag
    @click="openArchive"
  >
    <Archive :size="12" aria-hidden="true" />已归档
  </button>
</template>

<style scoped>
.archived-conversation-link {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 4px;
  padding: 2px 5px;
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  background: var(--ui-sidebar);
  color: var(--ui-muted);
  font: inherit;
  font-size: 11px;
  white-space: nowrap;
  cursor: pointer;
}
.archived-conversation-link:hover {
  color: var(--ui-text);
  background: var(--ui-hover);
}
</style>
