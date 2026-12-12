<script lang="ts">
import type { AgentQuestion, QuestionDraft } from '../../lib/agentQuestions'

interface CardDraft {
  tab: number
  focused: number
  answers: Record<string, QuestionDraft>
}

// 切换会话会卸载卡片。只在本窗口暂存最近的未提交答案。
const savedDrafts = new Map<string, CardDraft>()
const draftKey = (question: AgentQuestion): string =>
  JSON.stringify([question.conversationId, question.runId, question.id])
</script>

<script setup lang="ts">
import { MessageCircleQuestionMark, Send, X } from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { useChatStore } from '../../stores/chat'
import {
  draftAnswered,
  initialDraft,
  questionAnswers,
  questionTabLabel,
  toggleCustom,
  toggleOption
} from '../../lib/agentQuestions'

const props = defineProps<{ question: AgentQuestion }>()
const chat = useChatStore()
const card = ref<HTMLElement | null>(null)
const customInput = ref<HTMLInputElement | null>(null)
const hintId = useId()
const draft = ref<CardDraft>({ tab: 0, focused: 0, answers: {} })
let advanceTimer: ReturnType<typeof setTimeout> | undefined

const items = computed(() => props.question.questions)
const current = computed(() => items.value[draft.value.tab] ?? items.value[0])
const currentDraft = computed(() => draft.value.answers[current.value.id])
const lastTab = computed(() => draft.value.tab >= items.value.length - 1)
const submitting = computed(() => chat.answeringQuestions.has(props.question.id))
const canSubmit = computed(() =>
  items.value.some((item) => draftAnswered(draft.value.answers[item.id]))
)

function focusOption(index: number): void {
  card.value?.querySelectorAll<HTMLButtonElement>('.question-options button')[index]?.focus()
}

function focusCurrent(): void {
  const root = card.value
  if (!root || !document.hasFocus() || !root.getClientRects().length) return
  if (document.activeElement !== document.body && !root.contains(document.activeElement)) return
  const dialogs = document.querySelectorAll('dialog[open], [aria-modal="true"]')
  for (const dialog of dialogs) {
    if (dialog.getClientRects().length && !dialog.contains(root)) return
  }
  focusOption(draft.value.focused)
}

function visit(tab: number): void {
  const item = items.value[tab]
  if (!item) return
  clearTimeout(advanceTimer)
  draft.value.tab = tab
  draft.value.answers[item.id] ??= initialDraft(item)
  const answer = draft.value.answers[item.id]
  draft.value.focused = answer.custom
    ? item.options.length
    : Math.max(
        0,
        item.options.findIndex((option) => answer.selected.includes(option.label))
      )
  void nextTick(focusCurrent)
}

watch(
  () => draftKey(props.question),
  (id) => {
    clearTimeout(advanceTimer)
    const saved = savedDrafts.get(id)
    savedDrafts.delete(id)
    draft.value = saved ?? { tab: 0, focused: 0, answers: {} }
    savedDrafts.set(id, draft.value)
    if (savedDrafts.size > 32) savedDrafts.delete(savedDrafts.keys().next().value!)
    if (saved) void nextTick(focusCurrent)
    else visit(0)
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
    if (draft.value.tab === tab && card.value?.contains(document.activeElement)) visit(tab + 1)
  }, 150)
}

function chooseCustom(): void {
  clearTimeout(advanceTimer)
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
  clearTimeout(advanceTimer)
  const question = props.question
  if (await chat.answerQuestion(question, questionAnswers(question, draft.value.answers)))
    savedDrafts.delete(draftKey(question))
}

async function skip(): Promise<void> {
  if (submitting.value) return
  clearTimeout(advanceTimer)
  const question = props.question
  if (await chat.answerQuestion(question, [])) savedDrafts.delete(draftKey(question))
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || submitting.value)
    return
  if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return
  if (event.repeat && (event.key === 'Enter' || event.key === 'Escape')) {
    event.preventDefault()
    return
  }
  if (event.key === 'Escape') {
    event.preventDefault()
    void skip()
    return
  }
  const target = event.target as HTMLElement
  if (target instanceof HTMLButtonElement && !target.closest('.question-options')) return
  if (event.key === 'Enter') {
    event.preventDefault()
    advance()
    return
  }
  if (target instanceof HTMLInputElement) return
  const item = current.value
  const count = item.options.length + 1
  let next = draft.value.focused
  switch (event.key) {
    case 'ArrowDown':
      next = (next + 1) % count
      break
    case 'ArrowUp':
      next = (next + count - 1) % count
      break
    case 'Home':
      next = 0
      break
    case 'End':
      next = count - 1
      break
    default:
      return
  }
  event.preventDefault()
  clearTimeout(advanceTimer)
  focusOption(next)
  if (item.multiSelect) return
  const option = item.options[next]
  const answer = currentDraft.value ?? initialDraft(item)
  if (option) draft.value.answers[item.id] = toggleOption(item, answer, option.label)
  else if (!answer.custom) chooseCustom()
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
        title="跳过，让 Agent 停下来等你的消息（Esc）"
        aria-keyshortcuts="Escape"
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
        :disabled="submitting"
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
      <div
        class="question-options"
        :role="current.multiSelect ? 'group' : 'radiogroup'"
        :aria-label="current.question"
        :aria-describedby="hintId"
      >
        <button
          v-for="(option, index) in current.options"
          :key="option.label"
          type="button"
          :role="current.multiSelect ? 'checkbox' : 'radio'"
          :aria-checked="currentDraft?.selected.includes(option.label) ?? false"
          :tabindex="draft.focused === index ? 0 : -1"
          :disabled="submitting"
          @focus="draft.focused = index"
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
          :tabindex="draft.focused === current.options.length ? 0 : -1"
          :disabled="submitting"
          @focus="draft.focused = current.options.length"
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
        :disabled="submitting"
        @input="setCustomText"
      />
    </div>

    <footer class="question-foot">
      <span :id="hintId" class="question-hint">
        {{ current.multiSelect ? '多选 · ↑↓ 移动 · 空格切换勾选' : '单选 · ↑↓ 选择' }} · Enter
        {{ lastTab ? '确认' : '下一个' }} · Esc 跳过
      </span>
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
  overflow-wrap: anywhere;
  overscroll-behavior: contain;
  border: 1px solid color-mix(in srgb, var(--ui-border) 70%, var(--ui-accent));
  border-radius: var(--ui-radius);
  background: var(--ui-surface);
  box-shadow: 0 6px 20px rgba(var(--ui-text-rgb), 0.06);
  outline: none;
}

.question-card:focus-visible,
.question-card :is(button, input):focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 2px;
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
  color: var(--ui-on-accent);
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
  position: relative;
  display: flex;
  align-items: baseline;
  gap: 8px;
  border: 0;
  border-radius: 8px;
  padding: 8px 30px 8px 12px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.question-options button:hover {
  background: var(--ui-hover);
}

.question-options button[aria-checked='true'] {
  background: var(--ui-accent);
  color: var(--ui-on-accent);
}

.question-options button[aria-checked='true']::after {
  position: absolute;
  top: 50%;
  right: 12px;
  width: 6px;
  height: 10px;
  border: solid currentColor;
  border-width: 0 2px 2px 0;
  content: '';
  transform: translateY(-60%) rotate(45deg);
}

.option-index {
  flex: 0 0 auto;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.option-label {
  font-weight: 600;
}

.option-description {
  font-size: 12px;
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
}

.question-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.question-hint {
  flex: 1 1 16rem;
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.5;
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
  color: var(--ui-on-accent);
}

.question-foot button:disabled {
  cursor: default;
  opacity: 0.5;
}

@media (any-pointer: coarse) {
  .question-card :is(button, input) {
    min-width: 44px;
    min-height: 44px;
  }
}
</style>
