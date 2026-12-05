<script setup lang="ts">
import { computed } from 'vue'
import { ChevronRight, FileDiff, RefreshCw, Terminal } from '@lucide/vue'
import { useChatStore, type AgentRunStatus } from '../../stores/chat'
import RunInputComposer from './RunInputComposer.vue'

const emit = defineEmits<{ changes: [] }>()
const chat = useChatStore()
const rows = computed(() =>
  chat.activeAgentRuns
    .filter(
      (run) => run.steps?.length || run.status === 'running' || run.status === 'waiting_approval'
    )
    .slice(0, 20)
)
const labels: Record<AgentRunStatus, string> = {
  running: '正在执行',
  waiting_approval: '等待审批',
  waiting_host: '等待操作',
  completed: '已完成',
  paused: '已暂停',
  failed: '执行失败',
  cancelled: '已停止',
  interrupted: '已中断'
}
const toolLabels: Record<string, string> = {
  read_file: '读取文件',
  write_file: '写入文件',
  edit_file: '编辑文件',
  bash: '运行命令',
  spawn_agents: '委派子任务',
  read_subagent_result: '读取子任务结果',
  exit_plan_mode: '请求确认计划',
  run_skill: '使用 Skill',
  todo_write: '更新计划'
}
const steps = { running: '执行中', completed: '已完成', failed: '失败', interrupted: '中断' }

function toolLabel(toolName: string, capability: unknown): string {
  if (capability === 'task:subagent') return '并行委派'
  if (typeof capability === 'string' && capability.startsWith('mcp-tool:'))
    return 'MCP · ' + capability.slice('mcp-tool:'.length)
  return toolLabels[toolName] ?? toolName
}

function duration(start?: number, end?: number | null): string {
  return start && end ? ` · ${Math.max(1, Math.round((end - start) / 1000))} 秒` : ''
}
</script>

<template>
  <section
    v-if="rows.length || chat.agentRunsError"
    class="native-timeline"
    aria-label="本轮执行状态"
  >
    <p v-if="chat.agentRunsError" role="alert">
      {{ chat.agentRunsError }}
      <button type="button" aria-label="刷新回合" @click="chat.loadAgentRuns()">
        <RefreshCw :size="14" />
      </button>
    </p>
    <details
      v-for="run in rows"
      :key="run.id"
      :open="run.status === 'running' || run.status === 'waiting_approval'"
    >
      <summary>
        <ChevronRight :size="14" />
        {{ labels[run.status] }}{{ duration(run.createdAt, run.finishedAt) }} ·
        {{ run.steps?.length ?? 0 }} 步
      </summary>
      <ol>
        <li v-for="step in run.steps" :key="step.toolCallId">
          <Terminal v-if="step.toolName === 'bash'" :size="14" />
          <FileDiff v-else-if="typeof step.args.path === 'string'" :size="14" />
          <span>{{ toolLabel(step.toolName, step.args.capabilityId) }}</span>
          <code v-if="step.args.path || step.args.command">{{
            step.args.path || step.args.command
          }}</code>
          <small>{{ steps[step.status as keyof typeof steps] ?? step.status }}</small>
        </li>
      </ol>
      <button
        v-if="run.steps?.some((step) => ['write_file', 'edit_file'].includes(step.toolName))"
        type="button"
        @click="emit('changes')"
      >
        查看文件改动
      </button>
      <RunInputComposer v-if="run.status === 'running'" :run-id="run.id" />
    </details>
  </section>
</template>

<style scoped>
.native-timeline {
  align-self: center;
  width: min(100%, 860px);
  color: var(--text-secondary);
  font-size: 12px;
}
details {
  margin-block: 6px;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 7px;
}
summary,
li {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
summary {
  cursor: pointer;
  list-style: none;
}
details[open] summary svg {
  transform: rotate(90deg);
}
ol {
  margin: 6px 0;
  padding: 0 6px;
  list-style: none;
}
li {
  flex-wrap: wrap;
  padding-block: 4px;
}
code {
  overflow-wrap: anywhere;
  user-select: text;
}
small {
  margin-left: auto;
}
button {
  border: 1px solid var(--border);
  border-radius: 6px;
  background: transparent;
  color: inherit;
  padding: 4px 8px;
  cursor: pointer;
}
</style>
