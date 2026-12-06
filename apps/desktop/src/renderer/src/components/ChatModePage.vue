<script setup lang="ts">
import { Bot, MessageCircle } from '@lucide/vue'
import { useInterfaceStore } from '../stores/interface'

const ui = useInterfaceStore()
</script>

<template>
  <main class="chat-mode-page" data-window-drag>
    <section class="placeholder" aria-labelledby="chat-mode-title">
      <span class="icon" aria-hidden="true"><MessageCircle :size="22" /></span>
      <h1 id="chat-mode-title">Chat 模式即将推出</h1>
      <p>
        Chat 用于不调用工具的轻量对话，回复更快，不读写本机文件。当前版本请先使用 Agent
        完成对话与任务。
      </p>
      <button type="button" @click="ui.setAppMode('agent')"><Bot :size="15" />切换到 Agent</button>
    </section>
  </main>
</template>

<style scoped>
.chat-mode-page {
  display: grid;
  height: 100%;
  min-height: 0;
  place-items: center;
  background: var(--ui-bg);
  padding: 24px;
}
.placeholder {
  display: flex;
  max-width: 380px;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  text-align: center;
}
.icon {
  display: grid;
  width: 44px;
  height: 44px;
  place-items: center;
  margin-bottom: 4px;
  border-radius: 12px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: rgba(var(--ui-text-rgb), 0.6);
}
h1 {
  margin: 0;
  color: var(--ui-text);
  font-size: 16px;
  font-weight: 600;
}
p {
  margin: 0;
  color: var(--ui-muted);
  font-size: 13px;
  line-height: 1.6;
}
button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  border: 0.5px solid rgba(var(--ui-text-rgb), 0.1);
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 13px;
  padding: 7px 14px;
}
button:hover {
  background: rgba(var(--ui-text-rgb), 0.1);
}
</style>
