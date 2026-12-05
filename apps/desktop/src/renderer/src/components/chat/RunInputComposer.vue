<script setup lang="ts">
import { ref, watch } from 'vue'
import { useChatStore } from '../../stores/chat'

const props = defineProps<{ runId: string }>()
const chat = useChatStore()
const text = ref('')
const sending = ref(false)
const sent = ref(false)

watch(
  () => props.runId,
  () => {
    text.value = ''
    sent.value = false
  }
)

async function submit(): Promise<void> {
  if (!text.value.trim() || sending.value) return
  const run = props.runId
  sending.value = true
  sent.value = false
  try {
    if ((await chat.steerRun(run, text.value)) && run === props.runId) {
      text.value = ''
      sent.value = true
    }
  } finally {
    sending.value = false
  }
}
</script>

<template>
  <form class="steer" @submit.prevent="submit">
    <textarea
      v-model="text"
      maxlength="16384"
      rows="2"
      aria-label="补充运行指引"
      placeholder="给本轮追加指引"
    />
    <button type="submit" :disabled="!text.trim() || sending">发送指引</button>
    <small v-if="sent" role="status">Kernel 已接收。</small>
  </form>
</template>

<style scoped>
.steer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 0;
}
textarea {
  flex: 1 1 180px;
  resize: vertical;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: transparent;
  padding: 7px;
  color: inherit;
}
button {
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface);
  color: inherit;
  padding: 6px 10px;
}
button:disabled {
  opacity: 0.5;
}
</style>
