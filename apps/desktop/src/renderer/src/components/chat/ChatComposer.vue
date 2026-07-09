<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'

const chatStore = useChatStore()

const { draft, isGenerating } = storeToRefs(chatStore)

// 发送当前输入框内容。
function handleSend(): void {
  chatStore.sendDraft()
}
</script>

<template>
  <footer class="composer">
    <textarea
      v-model="draft"
      placeholder="Ask Uikana anything..."
      @keydown.enter.exact.prevent="handleSend"
    />

    <button type="button" :disabled="isGenerating || !draft.trim()" @click="handleSend">
      Send
    </button>
  </footer>
</template>

<style scoped>
.composer {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 88px;
  gap: 12px;
  border-top: 1px solid rgba(187, 153, 85, 0.16);
  padding: clamp(14px, 2vw, 18px) clamp(16px, 2.4vw, 24px);
}

.composer textarea {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  min-height: 56px;
  resize: none;
  border: 1px solid rgba(187, 153, 85, 0.22);
  border-radius: 10px;
  background: #111318;
  color: #f5efe2;
  outline: none;
  padding: 12px;
}

.composer textarea:focus {
  border-color: rgba(187, 153, 85, 0.72);
}

.composer button {
  min-width: 0;
  border: 0;
  border-radius: 10px;
  background: #bb9955;
  color: #111318;
  cursor: pointer;
  font-weight: 800;
}

.composer button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

@media (max-width: 640px) {
  .composer {
    grid-template-columns: minmax(0, 1fr);
  }

  .composer button {
    min-height: 40px;
  }
}
</style>
