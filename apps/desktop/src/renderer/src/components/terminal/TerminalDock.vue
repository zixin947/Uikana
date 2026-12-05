<script setup lang="ts">
import { computed, ref } from 'vue'
import { X } from '@lucide/vue'
import { useInterfaceStore } from '../../stores/interface'
import { useChatStore } from '../../stores/chat'

const ui = useInterfaceStore()
const chat = useChatStore()
const filter = ref('')
const commands = computed(() =>
  chat.activeAgentRuns
    .flatMap((run) =>
      (run.steps ?? []).filter(
        (step) => step.toolName === 'bash' && typeof step.args.command === 'string'
      )
    )
    .filter((step) =>
      String(step.args.command).toLowerCase().includes(filter.value.trim().toLowerCase())
    )
)
const labels = { running: '运行中', completed: '已完成', failed: '失败', interrupted: '已中断' }

async function copy(): Promise<void> {
  await navigator.clipboard.writeText(commands.value.map((step) => step.args.command).join('\n'))
}
</script>

<template>
  <aside v-if="ui.commandActivityOpen" class="command-dock" aria-label="Kernel 命令记录">
    <header>
      <strong>命令记录</strong>
      <input v-model="filter" type="search" placeholder="搜索命令" aria-label="搜索命令" />
      <button type="button" :disabled="!commands.length" @click="copy">复制</button>
      <button type="button" aria-label="关闭命令记录" @click="ui.commandActivityOpen = false">
        <X :size="15" />
      </button>
    </header>
    <p v-if="!commands.length">当前会话暂无匹配的命令。</p>
    <ul v-else>
      <li v-for="step in commands" :key="step.toolCallId">
        <code>{{ step.args.command }}</code>
        <span>{{ labels[step.status as keyof typeof labels] ?? step.status }}</span>
      </li>
    </ul>
  </aside>
</template>

<style scoped>
.command-dock {
  position: absolute;
  z-index: 20;
  left: 12px;
  right: 12px;
  bottom: 10px;
  max-height: 36vh;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 10px;
  background: var(--surface, #222);
  color: var(--text);
}
header,
li {
  display: flex;
  align-items: center;
  gap: 8px;
}
header strong,
li code {
  flex: 1;
}
input,
button {
  padding: 5px 7px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: transparent;
  color: inherit;
}
ul {
  list-style: none;
  padding: 0;
  margin: 8px 0;
}
li,
p {
  font-size: 12px;
  padding: 4px;
}
code {
  user-select: text;
  overflow-wrap: anywhere;
}
</style>
