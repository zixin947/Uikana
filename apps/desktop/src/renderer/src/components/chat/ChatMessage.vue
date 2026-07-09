<script setup lang="ts">
import type { ChatMessage } from '../../stores/chat'

defineProps<{
  message: ChatMessage
}>()
</script>

<template>
  <article class="message" :class="[message.role, { empty: !message.content.trim() }]">
    <div class="message-role">
      {{ message.role }}
    </div>

    <p>{{ message.content || 'Thinking...' }}</p>
  </article>
</template>

<style scoped>
.message {
  box-sizing: border-box;
  width: fit-content;
  max-width: min(760px, 100%);
  border: 1px solid rgba(255, 255, 255, 0.06);
  border-radius: 10px;
  background: #1d2028;
  color: #ebe4d6;
  overflow-wrap: anywhere;
  padding: 14px 16px;
}

.message.user {
  align-self: flex-end;
  border-color: rgba(187, 153, 85, 0.28);
  background: rgba(187, 153, 85, 0.12);
}

.message-role {
  margin-bottom: 6px;
  color: #9d9483;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0;
  text-transform: uppercase;
}

.message p {
  margin: 0;
  line-height: 1.65;
  white-space: pre-wrap;
}

.message.empty p {
  color: #9d9483;
  font-style: italic;
}

@media (max-width: 640px) {
  .message {
    max-width: 100%;
  }
}
</style>
