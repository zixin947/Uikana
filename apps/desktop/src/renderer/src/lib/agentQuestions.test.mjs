import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  initialDraft,
  normalizeAgentQuestion,
  questionAnswers,
  questionTabLabel,
  toggleCustom,
  toggleOption
} from './agentQuestions.ts'

const raw = {
  id: 'ask-1',
  runId: 'run-1',
  conversationId: 'conv-1',
  status: 'pending',
  questions: [
    {
      id: 'q1',
      header: '数据库',
      question: '用哪个？',
      multiSelect: false,
      options: [{ label: 'SQLite', description: '单机' }, { label: 'Postgres' }]
    },
    {
      id: 'q2',
      header: '平台',
      question: '支持哪些？',
      multiSelect: true,
      options: [{ label: 'macOS' }, { label: 'Linux' }]
    }
  ]
}

test('首个选项默认选中，单选替换、多选切换，「其他」与选项互斥', () => {
  const question = normalizeAgentQuestion(raw, 'fallback')
  assert.ok(question)
  const [single, multi] = question.questions
  assert.deepEqual(initialDraft(single).selected, ['SQLite'])
  assert.deepEqual(toggleOption(single, initialDraft(single), 'Postgres').selected, ['Postgres'])
  const both = toggleOption(multi, initialDraft(multi), 'Linux')
  assert.deepEqual(both.selected, ['macOS', 'Linux'])
  assert.deepEqual(toggleOption(multi, both, 'macOS').selected, ['Linux'])
  const custom = toggleCustom(initialDraft(single))
  assert.equal(custom.custom, true)
  assert.deepEqual(custom.selected, [])
  assert.equal(questionTabLabel(multi, 1), '2-多选：平台')
})

test('只提交答过的题，自由回答去掉首尾空白', () => {
  const question = normalizeAgentQuestion(raw, 'fallback')
  const drafts = {
    q1: { ...toggleCustom(initialDraft(question.questions[0])), text: '  JSON 文件 ' },
    q2: { selected: [], custom: false, text: '' }
  }
  assert.deepEqual(questionAnswers(question, drafts), [
    { questionId: 'q1', selected: [], other: 'JSON 文件' }
  ])
  assert.deepEqual(questionAnswers(question, {}), [])
})

test('缺少编号或选项的提问被丢弃', () => {
  assert.equal(normalizeAgentQuestion({ ...raw, id: '' }, 'run'), null)
  assert.equal(
    normalizeAgentQuestion({ ...raw, questions: [{ id: 'q1', options: [] }] }, 'run'),
    null
  )
})
