<script setup lang="ts">
import { ref } from 'vue'
import { Trash2 } from '@lucide/vue'
import HoldConfirm from '../layout/HoldConfirm.vue'
import { ProjectTeamError, teamApi, type TaskCheckout } from '../../lib/projectTeams'
import { useInterfaceStore } from '../../stores/interface'
import { useTerminalsStore } from '../../stores/terminals'

const props = defineProps<{ task: TaskCheckout; disabled?: boolean }>()
const emit = defineEmits<{ removed: [id: string] }>()
const ui = useInterfaceStore()
const terminals = useTerminalsStore()
const step = ref<'idle' | 'confirm' | 'discard'>('idle')
const busy = ref(false)
const reason = ref('')
const error = ref('')

function ask(): void {
  error.value = ''
  step.value = 'confirm'
}
async function remove(): Promise<void> {
  if (busy.value || props.disabled || step.value === 'idle') return
  const { id, conversationId } = props.task
  busy.value = true
  error.value = ''
  try {
    await teamApi.remove(id, step.value === 'discard')
    if (conversationId) await terminals.remove(conversationId)
    ui.notify('已删除任务工作树')
    emit('removed', id)
  } catch (cause) {
    if (cause instanceof ProjectTeamError && cause.code === 'worktree_discard_required') {
      reason.value = cause.message
      step.value = 'discard'
    } else {
      error.value = cause instanceof Error ? cause.message : '工作树未能删除。'
      step.value = 'idle'
    }
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="worktree-remove">
    <p v-if="error" class="remove-error" role="alert">{{ error }}</p>
    <div v-if="step !== 'idle'" class="remove-confirm" role="group" aria-label="删除任务工作树">
      <span v-if="step === 'discard'" role="alert"
        >{{ reason }}继续删除会永久丢弃这些内容，无法恢复。</span
      >
      <span v-else>删除“{{ task.project }}”的任务工作树和目录？会话记录会保留。</span>
      <button type="button" :disabled="busy" @click="step = 'idle'">取消</button>
      <HoldConfirm :key="step" :disabled="busy || disabled" @confirm="remove">
        {{ busy ? '删除中' : step === 'discard' ? '按住放弃改动并删除' : '按住删除' }}
      </HoldConfirm>
    </div>
    <button v-else type="button" :disabled="disabled" @click="ask">
      <Trash2 :size="14" />删除工作树
    </button>
  </div>
</template>
<style scoped>
.worktree-remove {
  display: grid;
  gap: 7px;
  font-size: 12px;
}
.remove-confirm {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
}
.remove-confirm span {
  flex: 1;
  overflow-wrap: anywhere;
}
p {
  margin: 0;
}
.remove-error {
  color: var(--ui-danger);
}
button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  width: fit-content;
  padding: 5px 7px;
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  color: var(--ui-text);
  font: inherit;
  background: var(--ui-surface);
  cursor: pointer;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
</style>
