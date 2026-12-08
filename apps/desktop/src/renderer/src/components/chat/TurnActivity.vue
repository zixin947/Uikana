<script setup lang="ts">
import { computed, ref, type Component } from 'vue'
import {
  Brain,
  ChevronRight,
  CircleX,
  ClipboardCheck,
  FilePen,
  FilePlus,
  FileSearch,
  FileText,
  FolderOpen,
  Globe,
  ListTodo,
  LoaderCircle,
  Plug,
  Search,
  Sparkles,
  SquareTerminal,
  Users,
  Wrench
} from '@lucide/vue'
import {
  activityLabel,
  toolDetailLabel,
  toolKind,
  toolState,
  type ActivityBlock,
  type TurnStep
} from '../../lib/agentTurn'
import TurnThinking from './TurnThinking.vue'

// 一组连续的思考与工具调用。标题一行概括，展开后逐条查看。
const props = defineProps<{ blocks: ActivityBlock[]; active: boolean; live: boolean }>()

const open = ref(false)
const openTools = ref(new Set<string>())

const icons: Record<string, Component> = {
  bash: SquareTerminal,
  read_file: FileText,
  write_file: FilePlus,
  edit_file: FilePen,
  grep: Search,
  glob: FileSearch,
  ls: FolderOpen,
  web_search: Globe,
  web_fetch: Globe,
  todo_write: ListTodo,
  exit_plan_mode: ClipboardCheck,
  complete_step: ClipboardCheck,
  spawn_agents: Users,
  read_subagent_result: Users
}

function toolIcon(step: TurnStep): Component {
  const kind = toolKind(step)
  if (kind === 'mcp') return Plug
  if (kind === 'skill') return Sparkles
  return icons[step.toolName] ?? Wrench
}

type Thought = Extract<ActivityBlock, { type: 'thinking' }>
const thoughtOnly = computed(
  () => props.blocks.length > 0 && props.blocks.every((block) => block.type === 'thinking')
)
const previewThoughts = computed(() => {
  if (thoughtOnly.value)
    return props.blocks.filter((block): block is Thought => block.type === 'thinking')
  const last = props.blocks.at(-1)
  return !open.value && last?.type === 'thinking' ? [last] : []
})
const heading = computed(() =>
  activityLabel(props.blocks, props.active && !previewThoughts.value.length, props.live)
)
const count = computed(() => props.blocks.length)
const expandable = computed(() => props.blocks.length > 0)
const headingIcon = computed(() => (heading.value.tool ? toolIcon(heading.value.tool) : Brain))

function isThinking(block: Thought): boolean {
  return props.live && Boolean(block.timing && block.timing.finishedAt === undefined)
}

function argEntries(step: TurnStep): [string, string][] {
  const names: Record<string, string> = {
    path: '路径',
    plan: '计划',
    capabilityId: '能力'
  }
  return Object.entries(step.args)
    .filter(([key, value]) => key !== 'command' && typeof value === 'string' && value)
    .map(([key, value]) => [names[key] ?? key, String(value)])
}

function hasDetail(step: TurnStep): boolean {
  return Boolean(step.output || step.args.command || argEntries(step).length)
}

function toggleTool(id: string): void {
  const next = new Set(openTools.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  openTools.value = next
}

function resultMeta(step: TurnStep): string {
  if (step.status === 'failed') return '失败'
  if (step.status !== 'completed') return ''
  if (step.toolName === 'bash') return '已完成'
  if (step.toolName === 'write_file' || step.toolName === 'edit_file') return '已更新'
  return ''
}

function isStderr(line: string): boolean {
  const value = line.toLowerCase()
  return (
    /^(error|fatal|warning|stderr):/.test(value) ||
    value.startsWith('error ') ||
    value.includes('traceback') ||
    value.includes('exception')
  )
}
</script>

<template>
  <div class="turn-activity">
    <button
      v-if="!thoughtOnly"
      type="button"
      class="activity-head"
      :class="{ open }"
      :aria-expanded="open"
      :disabled="!expandable"
      @click="open = !open"
    >
      <span class="activity-icon" :class="{ active }"><component :is="headingIcon" /></span>
      <span class="activity-text">
        <span class="activity-label">{{ heading.label }}</span>
        <template v-if="heading.summary">
          <span class="activity-dot">·</span>
          <span class="activity-summary" :class="{ streaming: active }">{{ heading.summary }}</span>
        </template>
        <span v-if="!active && count > 1" class="activity-count">· {{ count }} 步</span>
      </span>
      <ChevronRight v-if="expandable" class="activity-chevron" :size="14" />
    </button>
    <TurnThinking
      v-for="(block, index) in previewThoughts"
      :key="index"
      :text="block.text"
      :timing="block.timing"
      :active="isThinking(block)"
    />
    <div v-if="open && expandable && !thoughtOnly" class="activity-body">
      <template v-for="(block, index) in blocks" :key="index">
        <TurnThinking
          v-if="block.type === 'thinking'"
          :text="block.text"
          :timing="block.timing"
          :active="isThinking(block)"
        />
        <div v-else class="tool-row">
          <button
            type="button"
            class="tool-head"
            :aria-expanded="openTools.has(block.step.toolCallId)"
            :disabled="!hasDetail(block.step)"
            @click="toggleTool(block.step.toolCallId)"
          >
            <LoaderCircle
              v-if="toolState(block.step, live) === 'running'"
              class="tool-spinner"
              :size="16"
            />
            <CircleX v-else-if="block.step.status === 'failed'" class="tool-failed" :size="16" />
            <component :is="toolIcon(block.step)" class="tool-icon" :size="16" />
            <span class="tool-label">{{
              toolDetailLabel(block.step, toolState(block.step, live))
            }}</span>
            <span
              v-if="resultMeta(block.step)"
              class="tool-meta"
              :class="{ failed: block.step.status === 'failed' }"
              >{{ resultMeta(block.step) }}</span
            >
            <ChevronRight
              v-if="hasDetail(block.step)"
              class="tool-chevron"
              :class="{ open: openTools.has(block.step.toolCallId) }"
              :size="12"
            />
          </button>
          <div v-if="openTools.has(block.step.toolCallId)" class="tool-detail">
            <div v-if="block.step.toolName === 'bash'" class="terminal">
              <template v-if="block.step.args.command">
                <div class="terminal-caption">命令</div>
                <pre class="terminal-command"><code>{{ block.step.args.command }}</code></pre>
              </template>
              <div
                v-if="block.step.output"
                class="terminal-output"
                :class="{ divided: block.step.args.command }"
              >
                <div
                  v-for="(line, lineIndex) in block.step.output.split('\n')"
                  :key="lineIndex"
                  :class="{ stderr: block.step.status === 'failed' || isStderr(line) }"
                  v-text="line"
                />
              </div>
            </div>
            <template v-else>
              <table v-if="argEntries(block.step).length" class="tool-args">
                <tbody>
                  <tr v-for="[key, value] in argEntries(block.step)" :key="key">
                    <td>{{ key }}</td>
                    <td>{{ value }}</td>
                  </tr>
                </tbody>
              </table>
              <pre
                v-if="block.step.output"
                class="tool-output"
                :class="{ failed: block.step.status === 'failed' }"
                >{{ block.step.output }}</pre>
            </template>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.turn-activity {
  min-width: 0;
}
.activity-head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: calc(100% + 12px);
  max-width: calc(100% + 12px);
  min-width: 0;
  height: 25px;
  margin: 0 -6px;
  padding: 0 6px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  font: inherit;
  font-size: 15px;
  text-align: left;
  cursor: pointer;
  transition: background-color 150ms ease;
}
.activity-head:disabled {
  cursor: default;
}
.activity-head:not(:disabled):hover {
  background: rgba(var(--ui-text-rgb), 0.05);
}
.activity-head.open {
  background: rgba(var(--ui-text-rgb), 0.03);
}
.activity-icon {
  display: flex;
  flex-shrink: 0;
  width: 16px;
  height: 16px;
  align-items: center;
  justify-content: center;
  color: rgba(var(--ui-text-rgb), 0.4);
}
.activity-icon.active {
  color: rgba(var(--ui-text-rgb), 0.6);
}
.activity-icon :deep(svg) {
  width: 16px;
  height: 16px;
}
.activity-text {
  display: flex;
  flex: 1;
  min-width: 0;
  align-items: baseline;
  gap: 6px;
}
.activity-label {
  flex-shrink: 0;
}
.activity-dot {
  flex-shrink: 0;
  color: rgba(var(--ui-text-rgb), 0.25);
}
.activity-summary {
  min-width: 0;
  overflow: hidden;
  color: rgba(var(--ui-text-rgb), 0.45);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.activity-summary.streaming {
  animation: summary-pulse 1.6s ease-in-out infinite;
}
@keyframes summary-pulse {
  50% {
    opacity: 0.55;
  }
}
.activity-count {
  flex-shrink: 0;
  color: rgba(var(--ui-text-rgb), 0.3);
  font-variant-numeric: tabular-nums;
}
.activity-chevron {
  flex-shrink: 0;
  color: rgba(var(--ui-text-rgb), 0.3);
  opacity: 0;
  transition:
    opacity 150ms ease,
    transform 150ms ease;
}
.activity-head:hover .activity-chevron,
.activity-head:focus-visible .activity-chevron,
.activity-head.open .activity-chevron {
  opacity: 1;
}
.activity-head.open .activity-chevron {
  transform: rotate(90deg);
}
.activity-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 4px 0 6px 24px;
  padding: 10px 12px;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.025);
}
.activity-body > .turn-thinking:last-child {
  margin-bottom: 0;
}
.tool-head {
  display: inline-flex;
  max-width: 100%;
  min-width: 0;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.55);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.tool-head:disabled {
  cursor: default;
}
.tool-head:not(:disabled):hover {
  opacity: 0.9;
}
.tool-icon,
.tool-spinner,
.tool-failed {
  flex-shrink: 0;
}
.tool-spinner {
  color: rgba(var(--ui-accent-rgb), 0.6);
  animation: tool-spin 1s linear infinite;
}
@keyframes tool-spin {
  to {
    transform: rotate(360deg);
  }
}
.tool-failed {
  color: var(--ui-danger);
  opacity: 0.7;
}
.tool-label {
  min-width: 0;
  max-width: 60vw;
  overflow: hidden;
  font-size: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tool-meta {
  flex-shrink: 0;
  color: rgba(var(--ui-text-rgb), 0.45);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.tool-meta.failed {
  color: var(--ui-danger);
}
.tool-chevron {
  flex-shrink: 0;
  color: rgba(var(--ui-text-rgb), 0.4);
  transition: transform 150ms ease;
}
.tool-chevron.open {
  transform: rotate(90deg);
}
.tool-detail {
  margin: 4px 0 8px 22px;
  padding-left: 12px;
  border-left: 2px solid rgba(var(--ui-text-rgb), 0.08);
}
.terminal {
  min-width: 0;
  padding: 12px;
  border-radius: 6px;
  background: #18181b;
  color: #f4f4f5;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  line-height: 1.625;
}
.terminal-caption {
  margin-bottom: 4px;
  color: #a1a1aa;
  font-size: 11px;
}
.terminal-command {
  max-height: 320px;
  margin: 0;
  overflow: auto;
  font: inherit;
  white-space: pre;
  user-select: text;
}
.terminal-output {
  max-height: 400px;
  overflow: auto;
  user-select: text;
}
.terminal-output.divided {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid rgba(63, 63, 70, 0.6);
}
.terminal-output > div {
  min-height: 1.25em;
  white-space: pre-wrap;
  word-break: break-all;
}
.terminal-output .stderr {
  color: #f87171;
}
.tool-args {
  width: 100%;
  margin-bottom: 8px;
  border-collapse: collapse;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.03);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
.tool-args td {
  padding: 6px 12px;
  vertical-align: top;
  user-select: text;
}
.tool-args td:first-child {
  color: rgba(var(--ui-text-rgb), 0.5);
  white-space: nowrap;
}
.tool-args td:last-child {
  color: rgba(var(--ui-text-rgb), 0.7);
  white-space: pre-wrap;
  word-break: break-all;
}
.tool-args tr + tr td {
  border-top: 1px solid rgba(var(--ui-text-rgb), 0.06);
}
.tool-output {
  max-height: 400px;
  margin: 0;
  padding: 12px;
  overflow: auto;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: rgba(var(--ui-text-rgb), 0.6);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  user-select: text;
}
.tool-output.failed {
  background: rgba(239, 68, 68, 0.05);
  color: var(--ui-danger);
}
</style>
