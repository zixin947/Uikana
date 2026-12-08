import assert from 'node:assert/strict'
import { test } from 'node:test'
import MarkdownIt from 'markdown-it'
import { applyLinkRules } from './markdownLinks.ts'

const renderer = new MarkdownIt({ linkify: true })
applyLinkRules(renderer)

test('文件名和代码写法不会变成网址', () => {
  for (const text of ['README.md', 'src/main.py', 'deploy.sh', 'logger.info', 'user.name'])
    assert.equal(renderer.render(`请看 ${text} 的内容`), `<p>请看 ${text} 的内容</p>\n`)
})

test('完整网址和 Markdown 链接仍可点击', () => {
  assert.match(
    renderer.render('见 https://example.com/README.md 一节'),
    /<a href="https:\/\/example\.com\/README\.md">/
  )
  assert.match(renderer.render('[文档](https://example.com)'), /<a href="https:\/\/example\.com">/)
})

test('其他协议不会生成链接', () => {
  for (const text of ['[运行](javascript:alert(1))', '[文件](file:///etc/hosts)', 'a@example.com'])
    assert.doesNotMatch(renderer.render(text), /<a /)
})
