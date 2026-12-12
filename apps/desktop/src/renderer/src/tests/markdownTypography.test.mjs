import assert from 'node:assert/strict'
import { test } from 'node:test'
import MarkdownIt from 'markdown-it'
import { alignOpeningPunctuation } from '../lib/markdownTypography.ts'

test('中文开标点只调整段首排版，保留原字符及转义', () => {
  const parser = new MarkdownIt()
  alignOpeningPunctuation(parser)
  const source = '《馆藏》<条目>\n\n“借出”与“归还”'
  assert.equal(
    parser.render(source),
    '<p class="leading-punctuation">《馆藏》&lt;条目&gt;</p>\n<p class="leading-punctuation">“借出”与“归还”</p>\n'
  )
})

test('代码、表格、行内代码和非段首标点维持原有排版', () => {
  const parser = new MarkdownIt()
  const source = [
    '查看《馆藏》',
    '`《条目》`',
    '~~~\n“借出”\n~~~',
    '|书名|\n|---|\n|《目录》|'
  ].join('\n\n')
  const original = parser.render(source)
  alignOpeningPunctuation(parser)
  assert.equal(parser.render(source), original)
})
