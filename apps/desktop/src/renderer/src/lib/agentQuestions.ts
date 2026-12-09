// Agent 中途提问：类型、归一化和作答草稿。

export type AgentQuestionStatus = 'pending' | 'answered' | 'skipped' | 'expired' | 'interrupted'

export interface AgentQuestionOption {
  label: string
  description: string
}

export interface AgentQuestionItem {
  id: string
  header: string
  question: string
  options: AgentQuestionOption[]
  multiSelect: boolean
}

export interface AgentQuestionAnswer {
  questionId: string
  selected: string[]
  other: string
}

export interface AgentQuestion {
  id: string
  runId: string
  conversationId: string
  questions: AgentQuestionItem[]
  status: AgentQuestionStatus
  answers: AgentQuestionAnswer[]
  createdAt: number
  resolvedAt: number | null
}

// 「其他」与选项互斥：打开自由回答时清空已选项。
export interface QuestionDraft {
  selected: string[]
  custom: boolean
  text: string
}

const STATUSES: AgentQuestionStatus[] = ['pending', 'answered', 'skipped', 'expired', 'interrupted']

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function normalizeAgentQuestion(
  data: unknown,
  fallbackRunId: string,
  fallbackConversationId = ''
): AgentQuestion | null {
  const source = record(data)
  const id = text(source.id)
  const questions = (Array.isArray(source.questions) ? source.questions : [])
    .map((entry): AgentQuestionItem => {
      const item = record(entry)
      return {
        id: text(item.id),
        header: text(item.header),
        question: text(item.question),
        multiSelect: item.multiSelect === true,
        options: (Array.isArray(item.options) ? item.options : [])
          .map((option) => ({
            label: text(record(option).label),
            description: text(record(option).description)
          }))
          .filter((option) => option.label)
      }
    })
    .filter((item) => item.id && item.options.length)
  if (!id || !questions.length) return null
  const status = text(source.status) as AgentQuestionStatus
  return {
    id,
    runId: text(source.runId) || fallbackRunId,
    conversationId: text(source.conversationId) || fallbackConversationId,
    questions,
    status: STATUSES.includes(status) ? status : 'pending',
    answers: (Array.isArray(source.answers) ? source.answers : []).map((entry) => {
      const answer = record(entry)
      return {
        questionId: text(answer.questionId),
        selected: (Array.isArray(answer.selected) ? answer.selected : []).filter(
          (label): label is string => typeof label === 'string'
        ),
        other: text(answer.other)
      }
    }),
    createdAt: typeof source.createdAt === 'number' ? source.createdAt : Date.now(),
    resolvedAt: typeof source.resolvedAt === 'number' ? source.resolvedAt : null
  }
}

// 每题默认选中第一个选项。
export function initialDraft(item: AgentQuestionItem): QuestionDraft {
  return { selected: item.options[0] ? [item.options[0].label] : [], custom: false, text: '' }
}

export function toggleOption(
  item: AgentQuestionItem,
  draft: QuestionDraft,
  label: string
): QuestionDraft {
  const selected = item.multiSelect
    ? draft.selected.includes(label)
      ? draft.selected.filter((value) => value !== label)
      : [...draft.selected, label]
    : [label]
  return { selected, custom: false, text: '' }
}

export function toggleCustom(draft: QuestionDraft): QuestionDraft {
  return draft.custom
    ? { ...draft, custom: false }
    : { selected: [], custom: true, text: draft.text }
}

export function draftAnswered(draft: QuestionDraft | undefined): boolean {
  if (!draft) return false
  return draft.custom ? Boolean(draft.text.trim()) : draft.selected.length > 0
}

// 只提交答过的题；全部没答等同于跳过。
export function questionAnswers(
  question: AgentQuestion,
  drafts: Record<string, QuestionDraft>
): AgentQuestionAnswer[] {
  return question.questions.flatMap((item) => {
    const draft = drafts[item.id]
    if (!draftAnswered(draft)) return []
    return [
      draft.custom
        ? { questionId: item.id, selected: [], other: draft.text.trim() }
        : { questionId: item.id, selected: [...draft.selected], other: '' }
    ]
  })
}

export function questionTabLabel(item: AgentQuestionItem, index: number): string {
  return `${index + 1}-${item.multiSelect ? '多选' : '单选'}${item.header ? `：${item.header}` : ''}`
}
