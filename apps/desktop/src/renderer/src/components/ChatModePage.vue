<script setup lang="ts">
import { computed, useTemplateRef, watch } from 'vue'
import { ArrowUp, MessageCircle, Square } from '@lucide/vue'
import ChatMessage from './chat/ChatMessage.vue'
import { useChatStore } from '../stores/chat'
import { useInterfaceStore } from '../stores/interface'
import { useServicesStore } from '../stores/services'
import { useSettingsStore } from '../stores/settings'

const chat = useChatStore()
const ui = useInterfaceStore()
const services = useServicesStore()
const settings = useSettingsStore()
const routedChannel = computed(() => settings.routeFor('chat'))
const log = useTemplateRef<HTMLElement>('log')
const streaming = computed(() => chat.streamingConversationIds.has(chat.activeConversationId))
const messages = computed(() => chat.activeMessages.filter((message) => message.role !== 'system'))
const models = computed(() => [
  ...new Set([settings.settings.model, ...settings.availableModels].filter(Boolean))
])
const canSend = computed(
  () => !!chat.draft.trim() && !!chat.activePersistedConversationId && !chat.isGenerating
)
let followLatest = true

function syncScroll(): void {
  const element = log.value
  if (!element) return
  followLatest = element.scrollHeight - element.clientHeight - element.scrollTop < 48
}

watch(
  () => chat.activeConversationId,
  () => {
    followLatest = true
  }
)
watch(
  [
    () => messages.value.at(-1)?.content,
    () => messages.value.at(-1)?.thinking,
    () => messages.value.length
  ],
  () => {
    if (followLatest && log.value) log.value.scrollTop = log.value.scrollHeight
  },
  { flush: 'post' }
)
watch(
  [() => ui.messageTarget, () => messages.value.length],
  ([target]) => {
    if (!target || target.conversationId !== chat.activeConversationId) return
    const item = log.value?.querySelector(`[data-message-id="${CSS.escape(target.messageId)}"]`)
    if (!item) return
    item.scrollIntoView({ block: 'center' })
    ui.messageTarget = null
  },
  { immediate: true, flush: 'post' }
)

function submit(): void {
  if (!canSend.value) return
  followLatest = true
  void chat.sendDraft()
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  submit()
}

function setModel(event: Event): void {
  settings.updateModel((event.target as HTMLSelectElement).value)
  void settings.saveSettings()
}

function configureModels(): void {
  ui.settingsPage = 'model'
  settings.openSettings()
}
</script>

<template>
  <section class="chat-mode-page" aria-label="Chat 对话">
    <header class="chat-mode-header" data-window-drag>
      <MessageCircle :size="16" aria-hidden="true" />
      <h1>{{ chat.activeConversation?.title || '新对话' }}</h1>
      <span>Chat</span>
    </header>
    <div ref="log" class="chat-mode-log" @scroll.passive="syncScroll">
      <div v-if="!messages.length" class="chat-mode-empty">
        <MessageCircle :size="30" :stroke-width="1.4" aria-hidden="true" />
        <h2>开始对话</h2>
        <p>适合问答、写作和整理想法。</p>
      </div>
      <div v-else class="chat-mode-messages">
        <div v-for="(message, index) in messages" :key="message.id" :data-message-id="message.id">
          <ChatMessage
            :message="message"
            :conversation-id="chat.activeConversationId"
            :can-retry="false"
            :can-edit="false"
            :can-delete="false"
            :can-branch="false"
            :live="streaming && index === messages.length - 1"
          />
        </div>
      </div>
    </div>
    <form class="chat-mode-composer" @submit.prevent="submit">
      <p v-if="chat.runtimeError" class="chat-mode-error" role="alert">{{ chat.runtimeError }}</p>
      <div class="chat-mode-input">
        <textarea
          v-model="chat.draft"
          rows="1"
          placeholder="给 Uikana 发消息…"
          aria-label="对话消息"
          @keydown="onKeydown"
        />
        <div class="chat-mode-actions">
          <button
            v-if="routedChannel"
            type="button"
            :title="routedChannel.title"
            @click="settings.openSettings('channels')"
          >
            {{ routedChannel.model }}
          </button>
          <select
            v-else-if="models.length"
            :value="settings.settings.model"
            aria-label="选择模型"
            :disabled="chat.isGenerating || !services.canUseAi"
            @change="setModel"
          >
            <option v-for="model in models" :key="model" :value="model">{{ model }}</option>
          </select>
          <button v-else class="model-settings" type="button" @click="configureModels">
            配置模型
          </button>
          <button
            v-if="streaming"
            type="button"
            class="send-button"
            :disabled="chat.isStopRequested"
            aria-label="停止生成"
            title="停止生成"
            @click="chat.stopGeneration"
          >
            <Square :size="14" fill="currentColor" />
          </button>
          <button
            v-else
            type="submit"
            class="send-button"
            :disabled="!canSend"
            aria-label="发送消息"
            title="发送消息"
          >
            <ArrowUp :size="19" />
          </button>
        </div>
      </div>
    </form>
  </section>
</template>

<style scoped>
.chat-mode-page {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  min-width: 0;
  min-height: 0;
  color: var(--ui-text);
}
.chat-mode-header {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  height: var(--ui-header-height);
  padding: 0 14px 0
    calc(14px + var(--window-content-leading-inset, var(--window-leading-inset, 0px)));
  border-bottom: 1px solid var(--ui-border);
  color: var(--ui-muted);
}
.chat-mode-header h1 {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  color: var(--ui-text);
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
}
.chat-mode-header span {
  font-size: 12px;
}
.chat-mode-log {
  min-height: 0;
  overflow: auto;
}
.chat-mode-messages,
.chat-mode-composer {
  width: min(100%, 880px);
  margin-inline: auto;
}
.chat-mode-messages {
  display: grid;
  gap: 22px;
  padding: 22px clamp(12px, 3vw, 28px);
}
.chat-mode-empty {
  display: grid;
  place-content: center;
  justify-items: center;
  min-height: 100%;
  gap: 8px;
  padding: 14px;
  color: var(--ui-muted);
  text-align: center;
}
.chat-mode-empty h2 {
  margin: 0;
  color: var(--ui-text);
  font-size: clamp(17px, 3vw, 24px);
}
.chat-mode-empty p,
.chat-mode-error {
  margin: 0;
  font-size: 13px;
}
.chat-mode-composer {
  display: grid;
  gap: 7px;
  padding: 10px clamp(12px, 3vw, 28px) 16px;
}
.chat-mode-error {
  color: var(--ui-danger, #d45f66);
}
.chat-mode-input {
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--ui-border);
  border-radius: 12px;
  background: var(--ui-sidebar);
}
.chat-mode-input:focus-within {
  border-color: var(--ui-muted);
}
.chat-mode-input textarea {
  display: block;
  width: 100%;
  min-height: 46px;
  max-height: min(29dvh, 220px);
  padding: 12px;
  resize: none;
  field-sizing: content;
  border: 0;
  outline: none;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 14px;
  line-height: 1.5;
}
.chat-mode-actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 8px;
}
.chat-mode-actions select,
.model-settings {
  max-width: min(65%, 230px);
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  padding: 5px 7px;
  color: var(--ui-text);
  background: var(--ui-bg);
  font: inherit;
  font-size: 12px;
}
.send-button {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: 0;
  border-radius: 7px;
  background: var(--ui-text);
  color: var(--ui-bg);
  cursor: pointer;
}
.send-button:disabled {
  opacity: 0.4;
  cursor: default;
}
</style>
