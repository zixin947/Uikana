<script setup lang="ts">
import { ref, watch } from 'vue'
import { FileDiff, Terminal } from '@lucide/vue'
import type { AgentRun, AgentRunStatus } from '../../stores/chat'
import RunInputComposer from './RunInputComposer.vue'

const props = defineProps<{ run: AgentRun }>()
const emit = defineEmits<{ changes: [] }>()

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

const live = (run: AgentRun): boolean =>
  run.status === 'running' || run.status === 'waiting_approval'
const open = ref(live(props.run))
watch(
  () => live(props.run),
  (value) => {
    if (value) open.value = true
  }
)

function toolLabel(toolName: string, capability: unknown): string {
  if (capability === 'task:subagent') return '并行委派'
  if (typeof capability === 'string' && capability.startsWith('mcp-tool:'))
    return 'MCP · ' + capability.slice('mcp-tool:'.length)
  return toolLabels[toolName] ?? toolName
}

function elapsed(start?: number, end?: number | null): string {
  if (!start || !end) return ''
  const total = Math.max(1, Math.round((end - start) / 1000))
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return minutes
    ? `，用时 ${minutes} 分 ${String(seconds).padStart(2, '0')} 秒`
    : `，用时 ${seconds} 秒`
}
</script>

<template>
  <section class="run-summary" :class="`status-${run.status}`" aria-label="本轮执行状态">
    <button type="button" class="run-summary-head" :aria-expanded="open" @click="open = !open">
      <span class="run-summary-label"
        >{{ labels[run.status] }}{{ elapsed(run.createdAt, run.finishedAt) }}</span
      >
      <span class="run-summary-steps">· {{ run.steps?.length ?? 0 }} 步</span>
    </button>
    <div v-if="open" class="run-summary-body">
      <ol v-if="run.steps?.length">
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
        class="run-summary-changes"
        @click="emit('changes')"
      >
        查看文件改动
      </button>
      <RunInputComposer v-if="run.status === 'running'" :run-id="run.id" />
    </div>
  </section>
</template>

<style scoped>
.run-summary {
  align-self: center;
  width: min(100%, 900px);
  padding: 10px 4px 0;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 15px;
  line-height: 22px;
}
.run-summary-head {
  display: flex;
  align-items: baseline;
  gap: 6px;
  width: 100%;
  padding: 0 0 8px;
  border: 0;
  border-bottom: 1px solid var(--ui-border);
  border-radius: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.run-summary-head:hover .run-summary-label {
  color: rgba(var(--ui-text-rgb), 0.85);
}
.run-summary-steps {
  color: rgba(var(--ui-text-rgb), 0.4);
}
.status-failed .run-summary-label {
  color: var(--ui-danger);
}
.run-summary-body {
  padding: 8px 0 2px;
  font-size: 13px;
}
ol {
  margin: 0;
  padding: 0;
  list-style: none;
}
li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding-block: 4px;
}
code {
  overflow-wrap: anywhere;
  user-select: text;
}
small {
  margin-left: auto;
}
.run-summary-changes {
  margin-top: 6px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: transparent;
  color: inherit;
  padding: 4px 8px;
  font-size: 12px;
  cursor: pointer;
}
</style>
