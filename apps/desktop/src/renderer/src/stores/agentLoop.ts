// @ts-expect-error 独立的 Node 测试直接读取 TypeScript 模块。
import { isUuid } from './agentHarness.ts'

export type AgentLoopPhase =
  'running' | 'waiting_job' | 'waiting_approval' | 'waiting_host' | 'waiting_input' | 'terminal'
export type AgentLoopOutcome =
  'completed' | 'blocked' | 'budget_exhausted' | 'failed' | 'cancelled' | 'interrupted'

export interface AgentLoopSummaryOut {
  revision: number
  phase: AgentLoopPhase
  outcome: AgentLoopOutcome | null
  code: string | null
  pendingJobIds: string[]
  pendingApprovalIds: string[]
  pendingOperationIds: string[]
  pendingChangeIds: string[]
  workSteps: number
  modelCalls: number
  waitMs: number
  activeMs: number
  checkpointId: string | null
}

const phases: AgentLoopPhase[] = [
  'running',
  'waiting_job',
  'waiting_approval',
  'waiting_host',
  'waiting_input',
  'terminal'
]
const outcomes: AgentLoopOutcome[] = [
  'completed',
  'blocked',
  'budget_exhausted',
  'failed',
  'cancelled',
  'interrupted'
]

export function normalizeAgentLoop(source: unknown): AgentLoopSummaryOut | null {
  if (!source || typeof source !== 'object' || Array.isArray(source)) return null
  const value = source as Record<string, unknown>
  if (!Number.isSafeInteger(value.revision) || Number(value.revision) < 1) return null
  if (!phases.includes(value.phase as AgentLoopPhase)) return null
  const terminal = value.phase === 'terminal'
  if (terminal ? !outcomes.includes(value.outcome as AgentLoopOutcome) : value.outcome !== null)
    return null
  for (const key of ['workSteps', 'modelCalls', 'waitMs', 'activeMs']) {
    if (typeof value[key] !== 'number' || !Number.isSafeInteger(value[key]) || value[key] < 0)
      return null
  }
  for (const key of [
    'pendingJobIds',
    'pendingApprovalIds',
    'pendingOperationIds',
    'pendingChangeIds'
  ]) {
    const ids = value[key]
    if (
      !Array.isArray(ids) ||
      ids.length > 128 ||
      !ids.every((id) => typeof id === 'string' && id.length > 0)
    )
      return null
  }
  if (value.code !== null && typeof value.code !== 'string') return null
  if (value.checkpointId !== null && typeof value.checkpointId !== 'string') return null
  if (
    value.code === 'agent_clarification_required' &&
    (value.phase !== 'waiting_input' || !isUuid(value.checkpointId))
  )
    return null
  const ids = (key: string): string[] => (value[key] as string[]).slice()
  return {
    revision: Number(value.revision),
    phase: value.phase as AgentLoopPhase,
    outcome: terminal ? (value.outcome as AgentLoopOutcome) : null,
    code: value.code,
    pendingJobIds: ids('pendingJobIds'),
    pendingApprovalIds: ids('pendingApprovalIds'),
    pendingOperationIds: ids('pendingOperationIds'),
    pendingChangeIds: ids('pendingChangeIds'),
    workSteps: value.workSteps as number,
    modelCalls: value.modelCalls as number,
    waitMs: value.waitMs as number,
    activeMs: value.activeMs as number,
    checkpointId: value.checkpointId
  }
}

export function compareAgentLoop(
  previous: AgentLoopSummaryOut | null | undefined,
  incoming: AgentLoopSummaryOut
): 'newer' | 'duplicate' | 'stale' | 'conflict' {
  if (!previous) return 'newer'
  if (incoming.revision < previous.revision) return 'stale'
  if (incoming.revision === previous.revision) {
    const fields: (keyof AgentLoopSummaryOut)[] = [
      'phase',
      'outcome',
      'code',
      'pendingJobIds',
      'pendingApprovalIds',
      'pendingOperationIds',
      'pendingChangeIds',
      'workSteps',
      'modelCalls',
      'waitMs',
      'activeMs',
      'checkpointId'
    ]
    const same = fields.every((key) => {
      const left = previous[key]
      const right = incoming[key]
      return Array.isArray(left) && Array.isArray(right)
        ? JSON.stringify([...left].sort()) === JSON.stringify([...right].sort())
        : left === right
    })
    return same ? 'duplicate' : 'conflict'
  }
  return previous.phase === 'terminal' && incoming.phase !== 'terminal' ? 'conflict' : 'newer'
}

export function agentLoopRunStatus(
  loop: AgentLoopSummaryOut
):
  | 'running'
  | 'waiting_approval'
  | 'waiting_host'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'interrupted' {
  if (loop.phase === 'waiting_approval') return 'waiting_approval'
  if (loop.phase === 'waiting_host' || loop.phase === 'waiting_input') return 'waiting_host'
  if (loop.phase !== 'terminal') return 'running'
  if (loop.outcome === 'blocked' || loop.outcome === 'budget_exhausted') return 'failed'
  return loop.outcome ?? 'failed'
}

export function agentLoopStatusLabel(loop: AgentLoopSummaryOut): string {
  if (loop.phase === 'waiting_input' && loop.code === 'agent_clarification_required')
    return '等待澄清'
  if (loop.phase !== 'terminal') {
    return {
      running: '正在执行',
      waiting_job: '等待任务结果',
      waiting_approval: '等待审批',
      waiting_host: '等待宿主处理',
      waiting_input: '等待文件决定或人工验收'
    }[loop.phase]
  }
  return {
    completed: '本轮执行已完成',
    blocked: '任务受阻',
    budget_exhausted: '执行预算已耗尽',
    failed: '执行失败',
    cancelled: '已取消',
    interrupted: '执行已中断'
  }[loop.outcome ?? 'failed']
}

export function agentLoopErrorMessage(code: string): string {
  const messages: Record<string, string> = {
    agent_clarification_required: '请在输入框回答当前问题。',
    agent_input_delivery_pending: '答复已保存，正在投递。可刷新状态后继续原任务。',
    agent_budget_exhausted: '本轮执行预算已耗尽，已完成的进度仍然保留。请检查结果后明确下一步。',
    agent_no_progress: '连续多轮未取得新进展，已停止推进。请补充信息或调整目标。',
    agent_repeated_failure: '同类操作多次失败，已停止重试。请检查已完成的进度与失败原因。',
    agent_permission_blocked: '当前权限不允许继续执行，请检查审批与权限设置。',
    agent_acceptance_failed: '任务验收未通过，已完成的进度仍然保留。',
    agent_evidence_missing: '尚缺少可确认的验收结果，请处理文件决定或补充人工确认。',
    agent_completion_conflict: '任务状态已变化，请刷新后继续原任务复核。',
    agent_loop_integration_not_ready: 'Agent 执行集成未就绪，请在服务恢复后重试。',
    agent_protocol_invalid: 'Agent 返回了无效状态，请刷新运行状态后重试。',
    agent_checkpoint_conflict: '当前任务已在其他位置推进，请刷新状态后再操作。'
  }
  return messages[code] ?? ''
}
