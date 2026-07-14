<script setup lang="ts">
import { X } from '@lucide/vue'

defineProps<{
  messageId: string
}>()

const emit = defineEmits<{
  remove: [messageId: string]
}>()
</script>

<template>
  <div class="context-divider" role="separator" aria-label="上下文分隔线">
    <span />
    <strong>之后的消息将作为新上下文</strong>
    <button type="button" aria-label="取消上下文分隔线" @click="emit('remove', messageId)">
      <X :size="14" />
    </button>
  </div>
</template>

<style scoped>
.context-divider {
  display: grid;
  grid-template-columns: minmax(24px, 1fr) auto 28px;
  align-items: center;
  gap: 10px;
  width: min(640px, 100%);
  align-self: center;
  color: #9d9483;
  font-size: 12px;
  font-weight: 800;
}

.context-divider span {
  height: 1px;
  background: rgba(187, 153, 85, 0.22);
}

.context-divider strong {
  overflow: hidden;
  color: #bb9955;
  font-size: 12px;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.context-divider button {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 1px solid rgba(187, 153, 85, 0.18);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.035);
  color: #9d9483;
  cursor: pointer;
  padding: 0;
}

.context-divider button:hover {
  border-color: rgba(187, 153, 85, 0.44);
  color: #f5efe2;
}
</style>
