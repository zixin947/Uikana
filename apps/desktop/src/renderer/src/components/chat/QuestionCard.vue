<script setup lang="ts">
import { MessageCircleQuestionMark, Send, X } from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useChatStore } from '../../stores/chat'
import {
  draftAnswered,
  initialDraft,
  questionAnswers,
  questionTabLabel,
  toggleCustom,
  toggleOption
} from '../../lib/agentQuestions'
import type { AgentQuestion, QuestionDraft } from '../../lib/agentQuestions'

// 草稿按提问保存，切换会话再回来仍保留已选内容。
interface CardDraft {
  tab: number
  focused: number
  answers: Record<string, QuestionDraft>
}
const savedDrafts = new Map<string, CardDraft>()

const props = defineProps<{ question: AgentQuestion }>()
const chat = useChatStore()
const card = ref<HTMLElement | null>(null)
const customInput = ref<HTMLInputElement | null>(null)
const draft = ref<CardDraft>({ tab: 0, focused: -1, answers: {} })
let advanceTimer: ReturnType<typeof setTimeout> | undefined

const items = computed(() => props.question.questions)
const current = computed(() => items.value[draft.value.tab] ?? items.value[0])
const currentDraft = computed(() => draft.value.answers[current.value.id])
const lastTab = computed(() => draft.value.tab >= items.value.length - 1)
const submitting = computed(() => chat.answeringQuestions.has(props.question.id))
const canSubmit = computed(() =>
  items.value.some((item) => draftAnswered(draft.value.answers[item.id]))
)

// 每题第一次显示时默认选中第一个选项。
function visit(tab: number): void {
  const item = items.value[tab]
  if (!item) return
  draft.value.tab = tab
  draft.value.focused = -1
  draft.value.answers[item.id] ??= initialDraft(item)
}

watch(
  () => props.question.id,
  (id) => {
    clearTimeout(advanceTimer)
    const saved = savedDrafts.get(id)
    draft.value = saved ?? { tab: 0, focused: -1, answers: {} }
    savedDrafts.set(id, draft.value)
    if (!saved) visit(0)
    void nextTick(() => card.value?.focus({ preventScroll: true }))
  },
  { immediate: true }
)

onBeforeUnmount(() => clearTimeout(advanceTimer))

function choose(label: string): void {
  const item = current.value
  draft.value.answers[item.id] = toggleOption(item, currentDraft.value ?? initialDraft(item), label)
  if (item.multiSelect || lastTab.value) return
  clearTimeout(advanceTimer)
  const tab = draft.value.tab
  advanceTimer = setTimeout(() => {
    if (draft.value.tab === tab) visit(tab + 1)
  }, 150)
}

function chooseCustom(): void {
  const item = current.value
  const next = toggleCustom(currentDraft.value ?? initialDraft(item))
  draft.value.answers[item.id] = next
  if (next.custom) void nextTick(() => customInput.value?.focus())
}

function setCustomText(event: Event): void {
  const item = current.value
  const value = (event.target as HTMLInputElement).value
  draft.value.answers[item.id] = { ...(currentDraft.value ?? initialDraft(item)), text: value }
}

function advance(): void {
  if (lastTab.value) void submit()
  else visit(draft.value.tab + 1)
}

async function submit(): Promise<void> {
  if (!canSubmit.value || submitting.value) return
  if (
    await chat.answerQuestion(props.question, questionAnswers(props.question, draft.value.answers))
  )
    savedDrafts.delete(props.question.id)
}

async function skip(): Promise<void> {
  if (submitting.value) return
  if (await chat.answerQuestion(props.question, [])) savedDrafts.delete(props.question.id)
}

// ↑↓ 移动并选中，Enter 下一题或提交；自由回答框内只响应 Enter。
function handleKeydown(event: KeyboardEvent): void {
  if (event.isComposing) return
  const inInput = event.target instanceof HTMLInputElement
  if (event.key === 'Escape') {
    event.preventDefault()
    void skip()
    return
  }
  if (event.key === 'Enter' && !event.shiftKey) {
    // 底部按钮和题目切换保留按钮自身的 Enter，选项上的 Enter 与卡片一致。
    const target = event.target as HTMLElement
    if (target instanceof HTMLButtonElement && !target.closest('.question-options')) return
    event.preventDefault()
    advance()
    return
  }
  if (inInput || (event.key !== 'ArrowDown' && event.key !== 'ArrowUp')) return
  event.preventDefault()
  const count = current.value.options.length + 1
  const focused = draft.value.focused
  const next =
    focused === -1
      ? event.key === 'ArrowDown'
        ? 0
        : count - 1
      : (focused + (event.key === 'ArrowDown' ? 1 : count - 1)) % count
  draft.value.focused = next
  const option = current.value.options[next]
  if (option) {
    clearTimeout(advanceTimer)
    draft.value.answers[current.value.id] = toggleOption(
      current.value,
      currentDraft.value ?? initialDraft(current.value),
      option.label
    )
  } else if (!currentDraft.value?.custom) chooseCustom()
}
</script>

<template>
  <section
    ref="card"
    class="question-card"
    tabindex="-1"
    role="group"
    aria-label="Agent 需要你的输入"
    @keydown="handleKeydown"
  >
    <header class="question-head">
      <MessageCircleQuestionMark :size="15" aria-hidden="true" />
      <strong>Agent 需要你的输入</strong>
      <button
        type="button"
        class="icon-button"
        title="跳过，让 Agent 停下来等你的消息"
        aria-label="跳过提问"
        :disabled="submitting"
        @click="skip"
      >
        <X :size="15" />
      </button>
    </header>

    <nav v-if="items.length > 1" class="question-tabs" aria-label="问题">
      <button
        v-for="(item, index) in items"
        :key="item.id"
        type="button"
        :class="{
          active: index === draft.tab,
          answered: draftAnswered(draft.answers[item.id])
        }"
        :aria-current="index === draft.tab ? 'step' : undefined"
        @click="visit(index)"
      >
        {{ questionTabLabel(item, index) }}
      </button>
    </nav>

    <div class="question-body">
      <span v-if="items.length === 1" class="question-badge">
        {{ questionTabLabel(current, 0) }}
      </span>
      <p class="question-text">{{ current.question }}</p>
      <div class="question-options" :role="current.multiSelect ? 'group' : 'radiogroup'">
        <button
          v-for="(option, index) in current.options"
          :key="option.label"
          type="button"
          :role="current.multiSelect ? 'checkbox' : 'radio'"
          :aria-checked="currentDraft?.selected.includes(option.label) ?? false"
          :class="{
            selected: currentDraft?.selected.includes(option.label),
            focused: draft.focused === index
          }"
          @click="choose(option.label)"
        >
          <span class="option-index">{{ index + 1 }}</span>
          <span class="option-label">{{ option.label }}</span>
          <span v-if="option.description" class="option-description">
            {{ option.description }}
          </span>
        </button>
        <button
          type="button"
          :role="current.multiSelect ? 'checkbox' : 'radio'"
          :aria-checked="currentDraft?.custom ?? false"
          :class="{
            selected: currentDraft?.custom,
            focused: draft.focused === current.options.length
          }"
          @click="chooseCustom"
        >
          <span class="option-index">{{ current.options.length + 1 }}</span>
          <span class="option-label">其他...</span>
        </button>
      </div>
      <input
        v-if="currentDraft?.custom"
        ref="customInput"
        class="custom-answer"
        type="text"
        maxlength="4096"
        placeholder="输入你的回答"
        aria-label="其他回答"
        :value="currentDraft.text"
        @input="setCustomText"
      />
    </div>

    <footer class="question-foot">
      <span class="question-hint">↑↓ 选择 · Enter {{ lastTab ? '确认' : '下一个' }}</span>
      <button type="button" class="ghost" :disabled="submitting" @click="skip">跳过</button>
      <button
        v-if="!lastTab"
        type="button"
        class="ghost"
        :disabled="submitting"
        @click="visit(draft.tab + 1)"
      >
        下一个
      </button>
      <button
        v-else
        type="button"
        class="primary"
        :disabled="submitting || !canSubmit"
        @click="submit"
      >
        <Send :size="13" aria-hidden="true" />
        确认
      </button>
    </footer>
  </section>
</template>

<style scoped>
.question-card {
  display: flex;
  width: calc(100% - 2 * clamp(10px, 3cqw, 18px));
  max-width: 960px;
  max-height: 46dvh;
  flex-direction: column;
  gap: 10px;
  margin: 8px auto 0;
  padding: 12px 14px;
  overflow: auto;
  border: 1px solid color-mix(in srgb, var(--ui-border) 70%, var(--ui-accent));
  border-radius: var(--ui-radius);
  background: var(--ui-surface);
  box-shadow: 0 6px 20px rgba(var(--ui-text-rgb), 0.06);
  outline: none;
}

.question-card:focus-visible {
  box-shadow: 0 0 0 2px rgba(var(--ui-accent-rgb), 0.35);
}

.question-head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--ui-text);
  font-size: 13px;
}

.question-head svg {
  color: var(--ui-accent);
}

.question-head strong {
  flex: 1;
  font-weight: 700;
}

.icon-button {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
}

.icon-button:hover {
  background: var(--ui-hover);
  color: var(--ui-text);
}

.question-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.question-tabs button,
.question-badge {
  border: 0;
  border-radius: 8px;
  padding: 4px 10px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.question-tabs button.answered {
  background: rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-accent);
}

.question-tabs button.active,
.question-badge {
  background: var(--ui-accent);
  color: #fff;
}

.question-badge {
  align-self: flex-start;
  cursor: default;
}

.question-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.question-text {
  margin: 0;
  color: var(--ui-text);
  font-size: 14px;
  line-height: 1.5;
  white-space: pre-wrap;
}

.question-options {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.question-options button {
  display: flex;
  align-items: baseline;
  gap: 8px;
  border: 0;
  border-radius: 8px;
  padding: 8px 12px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.question-options button:hover {
  background: var(--ui-hover);
}

.question-options button.selected {
  background: var(--ui-accent);
  color: #fff;
}

.question-options button.focused {
  box-shadow: 0 0 0 2px rgba(var(--ui-accent-rgb), 0.45);
}

.option-index {
  flex: 0 0 auto;
  font-size: 11px;
  opacity: 0.55;
}

.option-label {
  font-weight: 600;
}

.option-description {
  color: inherit;
  font-size: 12px;
  opacity: 0.72;
}

.custom-answer {
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  padding: 8px 10px;
  background: transparent;
  color: var(--ui-text);
  font-size: 13px;
}

.custom-answer:focus {
  border-color: var(--ui-accent);
  outline: none;
}

.question-foot {
  display: flex;
  align-items: center;
  gap: 6px;
}

.question-hint {
  flex: 1;
  color: var(--ui-subtle);
  font-size: 11px;
}

.question-foot button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border-radius: 7px;
  padding: 5px 12px;
  font-size: 12px;
  cursor: pointer;
}

.question-foot .ghost {
  border: 1px solid var(--ui-border);
  background: transparent;
  color: var(--ui-text);
}

.question-foot .primary {
  border: 1px solid var(--ui-accent);
  background: var(--ui-accent);
  color: #fff;
}

.question-foot button:disabled {
  cursor: default;
  opacity: 0.5;
}
</style>
