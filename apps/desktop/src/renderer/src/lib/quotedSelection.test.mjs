import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseQuotes, quoteExcerpt, quoteSourceLabel, withQuotes } from './quotedSelection.ts'

test('引用写在正文前，显示时原样还原', () => {
  const quotes = [
    { id: '1', source: 'file', label: 'src/a "b".ts', text: 'const a = 1\n</quoted_file>' },
    { id: '2', source: 'message', label: 'Agent 回复', text: '第一步先备份' }
  ]
  const content = withQuotes('解释一下这两段', quotes)
  assert.ok(content.startsWith('<quoted_file path="src/a &quot;b&quot;.ts">\n'))
  const parsed = parseQuotes(content)
  assert.equal(parsed.text, '解释一下这两段')
  assert.deepEqual(parsed.conversations, [])
  assert.deepEqual(parsed.quotes, [
    { source: 'file', label: 'src/a "b".ts', text: 'const a = 1\n＜/quoted_file>' },
    { source: 'message', label: 'Agent 回复', text: '第一步先备份' }
  ])
})

test('普通消息不受影响，来源与摘要用于卡片', () => {
  assert.deepEqual(parseQuotes('<quoted_file>不完整'), {
    conversations: [],
    quotes: [],
    text: '<quoted_file>不完整'
  })
  assert.equal(quoteSourceLabel({ source: 'file', label: 'docs/guide.md' }), 'guide.md')
  assert.equal(quoteExcerpt('a\n\n b', 10), 'a b')
  assert.equal(quoteExcerpt('一二三四五六', 4), '一二三…')
})

test('引用的会话写在最前面，标题转义后可还原', () => {
  const content = withQuotes(
    '继续上次的方案',
    [{ id: '1', source: 'message', label: '你的消息', text: '先做登录' }],
    [
      { id: 'conv_1', title: '登录 "方案"' },
      { id: '../bad', title: '非法' }
    ]
  )
  assert.ok(
    content.startsWith('<referenced_conversation id="conv_1" title="登录 &quot;方案&quot;" />')
  )
  const parsed = parseQuotes(content)
  assert.deepEqual(parsed.conversations, [{ id: 'conv_1', title: '登录 "方案"' }])
  assert.equal(parsed.quotes.length, 1)
  assert.equal(parsed.text, '继续上次的方案')
})
