<script setup lang="ts">
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { acceptsRunInput, clarificationTicket } from '../../stores/agentHarness'
import { useChatStore } from '../../stores/chat'
import type { AgentRun } from '../../stores/chat'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import { useServicesStore } from '../../stores/services'

const props = defineProps<{ run: AgentRun }>()
const chat = useChatStore()
const drafts = useComposerDraftsStore()
const { inputErrors } = storeToRefs(chat)
const { canLoadBusinessData } = storeToRefs(useServicesStore())
const ticket = computed(() => clarificationTicket(props.run))
const entries = computed(() => {
  const entries = drafts
    .get(props.run.conversationId)
    .runInputs.filter((d) => d.runId === props.run.id)
  if (acceptsRunInput(props.run) && !entries.some((d) => d.replyToCheckpointId === ticket.value))
    entries.push({
      runId: props.run.id,
      replyToCheckpointId: ticket.value,
      text: '',
      inputId: null
    })
  return entries
})

function submitOnEnter(event: KeyboardEvent, target: string | null): void {
  if (
    event.isComposing ||
    event.keyCode === 229 ||
    event.shiftKey ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey
  )
    return
  event.preventDefault()
  void chat.submitRunInput(props.run.id, target)
}
</script>

<template>
  <form
    v-for="entry in entries"
    :key="entry.replyToCheckpointId ?? 'general'"
    class="run-input"
    :aria-label="`运行 ${run.id} 的文字补充`"
    @submit.prevent="chat.submitRunInput(run.id, entry.replyToCheckpointId)"
  >
    <label>
      <span>{{
        entry.replyToCheckpointId
          ? entry.replyToCheckpointId === ticket
            ? '只需说明，还是要实际执行？'
            : '回复之前的澄清问题'
          : run.parentRunId
            ? '补充给子任务'
            : '补充给本轮'
      }}</span>
      <small :title="run.id">
        {{ run.teamProjectTitle || run.subtaskProfile || '运行' }} {{ run.id.slice(0, 8) }}
      </small>
      <textarea
        rows="2"
        :aria-label="entry.replyToCheckpointId ? '澄清答复' : '运行中补充'"
        :value="entry.text"
        :readonly="Boolean(entry.inputId)"
        @input="
          chat.setRunInputText(
            run.id,
            entry.replyToCheckpointId,
            ($event.target as HTMLTextAreaElement).value
          )
        "
        @keydown.enter="submitOnEnter($event, entry.replyToCheckpointId)"
      />
    </label>
    <div class="run-input-actions">
      <span v-if="inputErrors.get(`${run.id}/${entry.replyToCheckpointId ?? ''}`)" role="alert">{{
        inputErrors.get(`${run.id}/${entry.replyToCheckpointId ?? ''}`)
      }}</span>
      <button
        type="submit"
        :disabled="
          !canLoadBusinessData ||
          !entry.text.trim() ||
          chat.isPostingRunInput(run.id, entry.inputId)
        "
      >
        {{
          chat.isPostingRunInput(run.id, entry.inputId)
            ? '正在提交…'
            : entry.inputId
              ? '重试原请求'
              : entry.replyToCheckpointId
                ? '提交答复'
                : '提交补充'
        }}
      </button>
    </div>
  </form>
</template>

<style scoped>
.run-input {
  display: grid;
  gap: 4px;
  margin: 5px 10px;
  min-width: 0;
}
.run-input label {
  color: var(--ui-text);
  font-size: 12px;
}
.run-input small {
  margin-inline-start: 8px;
  color: var(--ui-subtle);
}
.run-input textarea {
  display: block;
  width: 100%;
  box-sizing: border-box;
  margin-top: 4px;
  padding: 6px 8px;
  min-height: 36px;
  resize: vertical;
  color: var(--ui-text);
  background: var(--ui-elevated);
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  font: inherit;
}
.run-input-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: flex-end;
  font-size: 12px;
}
.run-input-actions span {
  color: var(--ui-danger);
}
.run-input button {
  color: var(--ui-text);
  background: var(--ui-hover);
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  padding: 4px 9px;
  cursor: pointer;
}
.run-input button:disabled {
  opacity: 0.5;
  cursor: default;
}
</style>
