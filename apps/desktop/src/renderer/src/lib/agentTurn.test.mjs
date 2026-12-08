/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  activityLabel,
  buildTurnBlocks,
  countSteps,
  formatDuration,
  formatElapsed,
  groupTurnItems,
  splitTurn,
  toolDetailLabel,
  toolStateLabel,
  toolSummary
} from './agentTurn.ts'

const step = (id, fields = {}) => ({
  toolCallId: id,
  toolName: 'bash',
  args: { command: 'ls -la' },
  status: 'completed',
  ...fields
})

test('按偏移把思考、正文和工具调用排回发生顺序', () => {
  const thinking = '先看目录。再读文件。'
  const content = '我先看看。目录里有两个文件。'
  const steps = [
    step('a', { thinkingOffset: 5, contentOffset: 5 }),
    step('b', {
      toolName: 'read_file',
      args: { path: 'a.md' },
      thinkingOffset: 10,
      contentOffset: 5
    })
  ]
  const blocks = buildTurnBlocks(thinking, content, steps)
  assert.deepEqual(
    blocks.map((block) => (block.type === 'tool' ? block.step.toolCallId : block.text)),
    ['先看目录。', '我先看看。', 'a', '再读文件。', 'b', '目录里有两个文件。']
  )
  const items = groupTurnItems(blocks)
  assert.deepEqual(
    items.map((item) => item.type),
    ['activity', 'text', 'activity', 'text']
  )
  const { process, final } = splitTurn(items)
  assert.equal(final, '目录里有两个文件。')
  assert.equal(process.length, 3)
  assert.equal(countSteps(items), 4)
})

test('旧记录没有偏移时思考在前、正文在后，越界偏移被收紧', () => {
  const blocks = buildTurnBlocks('想一想', '完成了', [
    step('a'),
    step('b', { thinkingOffset: 99, contentOffset: -3 })
  ])
  assert.deepEqual(
    blocks.map((block) => block.type),
    ['thinking', 'tool', 'tool', 'text']
  )
  assert.deepEqual(splitTurn(groupTurnItems(buildTurnBlocks('', '', [step('a')]))).final, '')
})

test('工具前后分别保留思考计时，旧历史不伪造时长', () => {
  const first = { offset: 0, startedAt: 20, finishedAt: 100 }
  const second = { offset: 2, startedAt: 110 }
  const call = step('a', { thinkingOffset: 2 })
  assert.deepEqual(buildTurnBlocks('甲乙丙丁', '', [call], [first, second]), [
    { type: 'thinking', text: '甲乙', timing: first },
    { type: 'tool', step: call },
    { type: 'thinking', text: '丙丁', timing: second }
  ])
  assert.deepEqual(buildTurnBlocks('甲乙丙丁', '', [], [first, second]), [
    { type: 'thinking', text: '甲乙', timing: first },
    { type: 'thinking', text: '丙丁', timing: second }
  ])
  assert.deepEqual(buildTurnBlocks('旧记录', '', []), [{ type: 'thinking', text: '旧记录' }])
})

test('工具标签与摘要显示调用内容', () => {
  assert.equal(toolStateLabel(step('a'), 'completed'), '执行了命令')
  assert.equal(toolStateLabel(step('a'), 'running'), '正在执行命令')
  assert.equal(toolStateLabel(step('a'), 'failed'), '命令执行失败')
  assert.equal(
    toolStateLabel(
      step('a', { toolName: 'call', args: { capabilityId: 'mcp-tool:docs/search' } }),
      'completed'
    ),
    '调用了 MCP'
  )
  assert.equal(
    toolStateLabel(step('a', { toolName: 'custom' }), 'incomplete'),
    '工具 custom 执行未完成'
  )
  assert.equal(
    toolSummary(step('a', { args: { command: '\n  cd /Users/me/x && ls\nmore' } })),
    'cd /Users/me/x && ls'
  )
  assert.equal(
    toolSummary(step('a', { toolName: 'read_file', args: { path: '/Users/me/notes.md' } })),
    '~/notes.md'
  )
  assert.equal(
    toolDetailLabel(step('a', { toolName: 'read_file', args: { path: 'docs/a.md' } }), 'completed'),
    '读取 a.md'
  )
  assert.equal(toolDetailLabel(step('a'), 'completed'), '执行 ls -la')
})

test('活动行标题：运行中跟随最新一块，完成后取最后一个工具', () => {
  const tool = { type: 'tool', step: step('a', { status: 'running' }) }
  const thought = { type: 'thinking', text: '第一行\n最后一行\n' }
  assert.deepEqual(activityLabel([thought, tool], true, true).label, '正在执行命令')
  assert.deepEqual(activityLabel([tool, thought], true, true), {
    label: '正在分析',
    summary: '最后一行',
    tool: null
  })
  assert.deepEqual(activityLabel([], true, true).label, '正在思考...')
  assert.equal(activityLabel([tool, thought], false, false).label, '命令执行未完成')
  assert.deepEqual(activityLabel([thought], false, false), {
    label: '已完成分析',
    summary: '第一行',
    tool: null
  })
})

test('用时格式', () => {
  assert.equal(formatDuration(12_345), '12.3 秒')
  assert.equal(formatDuration(125_000), '2 分 05 秒')
  assert.equal(formatElapsed(59_900), '59 秒')
  assert.equal(formatElapsed(3_725_000), '1 小时 02 分')
  assert.equal(formatDuration(undefined), '')
})
