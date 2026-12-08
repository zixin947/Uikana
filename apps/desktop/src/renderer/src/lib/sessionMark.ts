import type { AgentRunStatus } from '../stores/chat'

export type SessionMark =
  'idle' | 'blocked' | 'running' | 'completed' | 'failed' | 'stopped' | 'paused'

export function sessionMark(
  status: AgentRunStatus | undefined,
  running: boolean,
  approvals: number
): SessionMark {
  if (approvals > 0 || status === 'waiting_approval') return 'blocked'
  if (running || status === 'running') return 'running'
  if (status === 'completed' || status === 'failed') return status
  if (status === 'paused' || status === 'waiting_host') return 'paused'
  if (status === 'cancelled' || status === 'interrupted') return 'stopped'
  return 'idle'
}
