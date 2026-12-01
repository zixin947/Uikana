<script setup lang="ts">
import { Check, Copy } from '@lucide/vue'
import { onBeforeUnmount, ref } from 'vue'

defineProps<{
  content: string
}>()

const isCopied = ref(false)
let copyResetTimer: number | null = null

onBeforeUnmount(() => {
  clearCopyResetTimer()
})

// 按 Proma 的交互：复制成功后短暂切换成勾选状态。
async function handleCopy(content: string): Promise<void> {
  if (!content.trim()) {
    return
  }

  try {
    await navigator.clipboard.writeText(content)
    isCopied.value = true
    clearCopyResetTimer()
    copyResetTimer = window.setTimeout(() => {
      isCopied.value = false
      copyResetTimer = null
    }, 2000)
  } catch (error) {
    console.error('复制失败:', error)
  }
}

// 清理复制状态计时器，避免组件卸载后继续回写状态。
function clearCopyResetTimer(): void {
  if (!copyResetTimer) {
    return
  }

  window.clearTimeout(copyResetTimer)
  copyResetTimer = null
}
</script>

<template>
  <button
    class="message-action copy-action"
    type="button"
    :aria-label="isCopied ? '已复制' : '复制'"
    :title="isCopied ? '已复制' : '复制'"
    @click="handleCopy(content)"
  >
    <Check v-if="isCopied" :size="14" />
    <Copy v-else :size="14" />
    <span v-if="isCopied" class="copy-action-label">已复制</span>
  </button>
</template>

<style scoped>
.message-action {
  display: inline-flex;
  width: auto;
  min-width: 24px;
  height: 28px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 0;
  background: transparent;
  color: currentColor;
  cursor: pointer;
  padding: 0;
  transition: color 140ms ease;
}

.message-action:hover {
  color: var(--ui-accent);
}

.copy-action-label {
  font-size: 12px;
  font-weight: 700;
  line-height: 1;
  white-space: nowrap;
}
</style>
