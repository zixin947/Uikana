import assert from 'node:assert/strict'
import { test } from 'node:test'
import { rowIndex, sliceRows, treeRowHeight } from '../lib/treeWindow.ts'

test('改变文件树高度和滚动范围时，键盘焦点对应的行保持同一个槽位', () => {
  const rows = Array.from({ length: 500 }, (_, i) => ({ path: String(i), kind: 'file' }))
  const focus = 76
  const slots = [
    [65, 620],
    [65, 390],
    [192, 390]
  ].map(([first, height]) => {
    const entries = sliceRows(rows, first, height, focus)
    assert.equal(new Set(entries.map((item) => item.slot)).size, entries.length)
    return entries.find((item) => item.index === focus).slot
  })
  assert.equal(new Set(slots).size, 1)
})

test('文件列表在开头、中间与末尾均保留视区和离屏键盘焦点，移除目录时归还到父行', () => {
  const rows = Array.from({ length: 50 }, (_, i) => [
    { path: String(i), kind: 'directory', expanded: true },
    ...Array.from({ length: 100 }, (_, j) => ({ path: i + '/' + j, kind: 'file' }))
  ]).flat()
  const last = rows.length - 1
  for (const height of [390, 620, 900, 1440, 2400]) {
    for (const first of [0, 1, 2470, 5020, last]) {
      for (const focus of [0, first, last]) {
        const visible = sliceRows(rows, first, height, focus)
        const ids = new Set(visible.map((entry) => entry.index))
        assert.equal(ids.size, visible.length)
        assert.equal(new Set(visible.map((entry) => entry.slot)).size, visible.length)
        assert.ok(ids.size <= 120 && ids.has(focus))
        for (
          let i = first;
          i < Math.min(first + Math.ceil(height / treeRowHeight), rows.length);
          i++
        ) {
          assert.ok(ids.has(i))
        }
      }
    }
  }
  const collapsed = [...rows.slice(0, -101), { path: '49', kind: 'directory', expanded: false }]
  const index = rowIndex(rows[last].path, collapsed, last)
  assert.equal(collapsed[index].path, '49')
  assert.equal(rowIndex('49', rows, index), index)
  assert.equal(sliceRows([], 0, 480, 0).length, 0)
})
