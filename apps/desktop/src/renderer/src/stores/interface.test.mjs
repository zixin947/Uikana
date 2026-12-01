import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  boundedSize,
  defaultPreferences,
  parseInterfacePreferences
} from '../lib/interfacePreferences.ts'

test('损坏或过期的布局偏好恢复默认值', () => {
  for (const input of [null, '', 'null', '[', 'true', '42']) {
    assert.deepEqual(parseInterfacePreferences(input), defaultPreferences)
  }
})
test('持久宽度限制在可用范围并拒绝错误类型', () => {
  const value = parseInterfacePreferences(
    JSON.stringify({
      sidebarWidth: 9000,
      explorerWidth: -100,
      terminalHeight: '500',
      theme: 'unknown'
    })
  )
  assert.equal(value.sidebarWidth, 380)
  assert.equal(value.explorerWidth, 220)
  assert.equal(value.terminalHeight, 260)
  assert.equal(value.theme, 'dark')
  assert.equal(boundedSize(Number.NaN, 160, 600), 160)
  assert.equal(boundedSize(199.8, 160, 600), 200)
})
test('主题与用户的正常尺寸能往返保存，额外字段不会进入偏好', () => {
  const source = { ...defaultPreferences, theme: 'dark', sidebarCollapsed: true }
  assert.deepEqual(
    parseInterfacePreferences(JSON.stringify({ ...source, token: 'ignored' })),
    source
  )
})

import { floatingPosition } from '../lib/floatingPosition.ts'
test('上下文浮层始终位于可视范围，低矮窗口给出可滚动高度', () => {
  for (const viewport of [
    { width: 390, height: 560 },
    { width: 900, height: 670 }
  ]) {
    for (const top of [20, 120, viewport.height - 40]) {
      const p = floatingPosition(
        { left: viewport.width - 50, top, bottom: top + 30 },
        viewport,
        340,
        520
      )
      assert.ok(p.left >= 12 && p.left + p.width <= viewport.width - 12)
      assert.ok(p.top >= 12 && p.top + Math.min(520, p.maxHeight) <= viewport.height - 12)
    }
  }
})

import { parseWorkspaceReference } from '../lib/workspaceDrag.ts'
test('拖入引用校验会话和工作区，拒绝越界路径', () => {
  const entry = { kind: 'file', path: 'src/app.ts', name: 'app.ts' }
  const body = { conversationId: 'a', workspacePath: '/workspace/a', entry }
  assert.deepEqual(parseWorkspaceReference(JSON.stringify(body), 'a', '/workspace/a'), entry)
  assert.equal(parseWorkspaceReference(JSON.stringify(body), 'b', '/workspace/a'), null)
  assert.equal(parseWorkspaceReference(JSON.stringify(body), 'a', '/workspace/b'), null)
  for (const path of ['/secret', '../secret', 'src/../../secret', 'C:\\secret']) {
    assert.equal(
      parseWorkspaceReference(
        JSON.stringify({ ...body, entry: { ...entry, path } }),
        'a',
        '/workspace/a'
      ),
      null
    )
  }
  assert.equal(parseWorkspaceReference('{', 'a', '/workspace/a'), null)
})
