export interface TerminalSize {
  cols: number
  rows: number
}

export interface DesktopTerminal {
  id: string
  conversationId: string
  workspaceName: string
  state: 'starting' | 'running' | 'exited' | 'failed'
  exitCode: number | null
}

export interface TerminalSnapshot extends DesktopTerminal {
  reset: boolean
  output: { sequence: number; data: string }[]
}

export interface TerminalAPI {
  start(conversationId: string, size: TerminalSize): Promise<DesktopTerminal>
  read(id: string, after: number): Promise<TerminalSnapshot>
  write(id: string, text: string): Promise<void>
  resize(id: string, size: TerminalSize): Promise<void>
  close(id: string): Promise<void>
  rerun(
    conversationId: string,
    runId: string,
    taskId: string,
    size: TerminalSize
  ): Promise<DesktopTerminal | null>
}
