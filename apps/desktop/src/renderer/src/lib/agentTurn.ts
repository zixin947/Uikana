// 按发生顺序排列一轮回复中的思考、正文与工具调用，
// 连续的思考和工具调用合并成一个“活动”。

export interface TurnStep {
  toolCallId: string
  toolName: string
  args: Record<string, unknown>
  status: string
  output?: string
  exitCode?: number
  jobId?: string
  commandState?: string
  startedAt?: number
  finishedAt?: number
  thinkingOffset?: number
  contentOffset?: number
}

export interface ThoughtTiming {
  offset: number
  startedAt: number
  finishedAt?: number
}

export type ActivityBlock =
  { type: 'thinking'; text: string; timing?: ThoughtTiming } | { type: 'tool'; step: TurnStep }
export type TurnBlock = ActivityBlock | { type: 'text'; text: string }
export type TurnItem =
  { type: 'activity'; blocks: ActivityBlock[] } | { type: 'text'; text: string }
export type ToolState = 'running' | 'completed' | 'failed' | 'incomplete'

function clamp(value: number | undefined, min: number, max: number, fallback: number): number {
  const number = typeof value === 'number' && Number.isFinite(value) ? value : fallback
  return Math.min(max, Math.max(min, number))
}

// 偏移由后端按 UTF-16 计数，与 JS 字符串下标一致。旧记录没有偏移时，
// 思考排在所有工具之前，正文排在所有工具之后。
export function buildTurnBlocks(
  thinking: string,
  content: string,
  steps: TurnStep[],
  timings: readonly ThoughtTiming[] = []
): TurnBlock[] {
  const blocks: TurnBlock[] = []
  let thought = 0
  let written = 0
  const pushText = (text: string): void => {
    if (text.trim()) blocks.push({ type: 'text', text })
  }
  const pushThought = (end: number): void => {
    const boundaries = timings.filter(({ offset }) => thought < offset && offset < end)
    let from = thought
    let timing = timings.findLast(({ offset }) => offset <= from)
    for (const next of [...boundaries, { offset: end }]) {
      const text = thinking.slice(from, next.offset)
      if (text.trim()) blocks.push({ type: 'thinking', text, ...(timing ? { timing } : {}) })
      from = next.offset
      timing = 'startedAt' in next ? next : undefined
    }
  }
  for (const step of steps) {
    const nextThought = clamp(step.thinkingOffset, thought, thinking.length, thinking.length)
    const nextWritten = clamp(step.contentOffset, written, content.length, written)
    pushThought(nextThought)
    pushText(content.slice(written, nextWritten))
    blocks.push({ type: 'tool', step })
    thought = nextThought
    written = nextWritten
  }
  pushThought(thinking.length)
  pushText(content.slice(written))
  return blocks
}

export function groupTurnItems(blocks: TurnBlock[]): TurnItem[] {
  const items: TurnItem[] = []
  for (const block of blocks) {
    if (block.type === 'text') {
      items.push({ type: 'text', text: block.text })
      continue
    }
    const last = items[items.length - 1]
    if (last?.type === 'activity') last.blocks.push(block)
    else items.push({ type: 'activity', blocks: [block] })
  }
  return items
}

// 完成后的过程区只收起最后一段正文之前的内容，最后一段正文始终显示在下方。
export function splitTurn(items: TurnItem[]): { process: TurnItem[]; final: string } {
  const last = items[items.length - 1]
  if (last?.type === 'text') return { process: items.slice(0, -1), final: last.text }
  return { process: items, final: '' }
}

export function countSteps(items: TurnItem[]): number {
  return items.reduce(
    (total, item) => total + (item.type === 'activity' ? item.blocks.length : 0),
    0
  )
}

interface ToolWords {
  action: string
  operation: string
  completed: string
}

const toolWords: Record<string, ToolWords> = {
  bash: { action: '执行命令', operation: '命令执行', completed: '执行了命令' },
  read_file: { action: '读取文件', operation: '文件读取', completed: '读取了文件' },
  write_file: { action: '写入文件', operation: '文件写入', completed: '写入了文件' },
  edit_file: { action: '编辑文件', operation: '文件编辑', completed: '编辑了文件' },
  grep: { action: '搜索内容', operation: '内容搜索', completed: '搜索了内容' },
  glob: { action: '查找文件', operation: '文件查找', completed: '查找了文件' },
  ls: { action: '查看目录', operation: '目录查看', completed: '查看了目录' },
  web_search: { action: '搜索网页', operation: '网页搜索', completed: '搜索了网页' },
  web_fetch: { action: '读取网页', operation: '网页读取', completed: '读取了网页' },
  todo_write: { action: '更新待办事项', operation: '待办事项更新', completed: '更新了待办事项' },
  exit_plan_mode: { action: '提交计划审批', operation: '计划审批', completed: '提交了计划审批' },
  complete_step: { action: '完成计划步骤', operation: '计划步骤', completed: '完成了计划步骤' },
  spawn_agents: { action: '委派子任务', operation: '子任务委派', completed: '委派了子任务' },
  remember: { action: '记住信息', operation: '项目记忆写入', completed: '记住了信息' },
  forget: { action: '删除记忆', operation: '项目记忆删除', completed: '删除了记忆' },
  memory: { action: '查看记忆', operation: '项目记忆查看', completed: '查看了记忆' },
  ask: { action: '向你提问', operation: '提问', completed: '收到了回答' },
  read_subagent_result: {
    action: '读取子任务结果',
    operation: '子任务结果读取',
    completed: '读取了子任务结果'
  }
}

export type ToolKind = 'mcp' | 'skill' | null

export function toolKind(step: TurnStep): ToolKind {
  const capability = step.args.capabilityId
  if (step.toolName.startsWith('mcp__')) return 'mcp'
  if (typeof capability === 'string' && capability.startsWith('mcp-tool:')) return 'mcp'
  if (step.toolName === 'run_skill') return 'skill'
  return null
}

export function toolState(step: TurnStep, live: boolean): ToolState {
  if (step.status === 'completed') return 'completed'
  if (step.status === 'failed') return 'failed'
  return step.status === 'running' && live ? 'running' : 'incomplete'
}

export function toolStateLabel(step: TurnStep, state: ToolState): string {
  const kind = toolKind(step)
  if (kind) {
    const name = kind === 'skill' ? 'Skill' : 'MCP'
    return {
      running: `正在调用 ${name}`,
      completed: `调用了 ${name}`,
      failed: `${name} 调用失败`,
      incomplete: `${name} 调用未完成`
    }[state]
  }
  const words = toolWords[step.toolName]
  if (words) {
    return {
      running: `正在${words.action}`,
      completed: words.completed,
      failed: `${words.operation}失败`,
      incomplete: `${words.operation}未完成`
    }[state]
  }
  const name = step.toolName || '工具'
  return {
    running: `正在执行 ${name} 工具`,
    completed: `已执行工具 ${name}`,
    failed: `工具 ${name} 执行失败`,
    incomplete: `工具 ${name} 执行未完成`
  }[state]
}

export function firstLine(text: string): string {
  for (const line of text.split(/\r?\n/)) {
    const value = line.trim()
    if (value) return value
  }
  return ''
}

export function lastLine(text: string): string {
  const lines = text.split(/\r?\n/)
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const value = lines[index].trim()
    if (value) return value
  }
  return ''
}

export function shortenHome(text: string): string {
  return text
    .replace(/^\/(?:Users|home)\/[^/]+\//, '~/')
    .replace(/^[A-Za-z]:\\Users\\[^\\]+\\/, '~\\')
}

function argText(step: TurnStep, key: string): string {
  const value = step.args[key]
  return typeof value === 'string' ? value : ''
}

// MCP 与 Skill 的名称，例如“server / tool”。
export function toolReference(step: TurnStep): string {
  const capability = argText(step, 'capabilityId')
  if (capability.startsWith('mcp-tool:')) return capability.slice('mcp-tool:'.length)
  if (step.toolName.startsWith('mcp__')) {
    const [, server, ...rest] = step.toolName.split('__')
    return rest.length ? `${server} / ${rest.join('__')}` : step.toolName
  }
  return capability
}

export function toolSummary(step: TurnStep): string {
  if (toolKind(step)) return toolReference(step)
  for (const key of ['command', 'path', 'plan']) {
    const value = firstLine(argText(step, key))
    if (value) return shortenHome(value)
  }
  return ''
}

function baseName(path: string): string {
  return path.split(/[/\\]/).pop() || path
}

function clip(text: string, size: number): string {
  return text.length > size ? text.slice(0, size) + '…' : text
}

// 活动展开后每一行工具调用的说明，例如“执行 ls -la”“读取 README.md”。
export function toolDetailLabel(step: TurnStep, state: ToolState): string {
  if (state !== 'completed' || toolKind(step)) return toolStateLabel(step, state)
  const path = argText(step, 'path')
  const command = argText(step, 'command')
  switch (step.toolName) {
    case 'bash':
      return command ? `执行 ${clip(firstLine(command), 80)}` : '执行命令'
    case 'read_file':
      return path ? `读取 ${baseName(path)}` : '读取文件'
    case 'write_file':
      return path ? `写入 ${baseName(path)}` : '写入文件'
    case 'edit_file':
      return path ? `编辑 ${baseName(path)}` : '编辑文件'
    case 'ls':
      return path ? `查看 ${path}` : '查看目录'
    default:
      return toolStateLabel(step, state)
  }
}

export interface ActivityLabel {
  label: string
  summary: string
  tool: TurnStep | null
}

// 活动行的标题：运行中跟随最新一块，完成后以最后一个工具为准；只有思考时显示分析摘要。
export function activityLabel(
  blocks: ActivityBlock[],
  active: boolean,
  live: boolean
): ActivityLabel {
  const last = blocks[blocks.length - 1]
  const lastTool = [...blocks].reverse().find((block) => block.type === 'tool')
  const tool = active
    ? last?.type === 'tool'
      ? last.step
      : null
    : lastTool?.type === 'tool'
      ? lastTool.step
      : null
  if (tool) {
    return { label: toolStateLabel(tool, toolState(tool, live)), summary: toolSummary(tool), tool }
  }
  const thought = [...blocks]
    .reverse()
    .find((block) => block.type === 'thinking' && block.text.trim())
  const text = thought?.type === 'thinking' ? thought.text : ''
  if (!active) return { label: '已完成分析', summary: firstLine(text), tool: null }
  if (!text) return { label: '正在思考...', summary: '', tool: null }
  return { label: '正在分析', summary: lastLine(text), tool: null }
}

// 完成用时：60 秒内保留一位小数。
export function formatDuration(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return ''
  const seconds = ms / 1000
  if (seconds < 60) return `${seconds.toFixed(1)} 秒`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} 分 ${String(Math.round(seconds % 60)).padStart(2, '0')} 秒`
}

// 运行中的持续时间：按整秒计。
export function formatElapsed(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return ''
  const seconds = Math.floor(ms / 1000)
  if (seconds < 60) return `${seconds} 秒`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} 分 ${String(seconds % 60).padStart(2, '0')} 秒`
  return `${Math.floor(minutes / 60)} 小时 ${String(minutes % 60).padStart(2, '0')} 分`
}
