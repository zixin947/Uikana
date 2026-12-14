import { computed, nextTick, ref, useTemplateRef, watch, type ComputedRef, type Ref } from 'vue'
import type { WorkspaceTreeRow } from '../stores/workspaceFiles'

export const treeRowHeight = 32

interface WindowRow {
  row: WorkspaceTreeRow
  index: number
  slot: number
}

interface TreeWindow {
  windowRows: ComputedRef<WindowRow[]>
  cursor: Ref<number>
  scroll: () => void
  focusRow: (index: number) => void
  reset: () => void
}

export function rowIndex(
  path: string | undefined,
  after: WorkspaceTreeRow[],
  index: number
): number {
  if (!path) return Math.min(index, Math.max(0, after.length - 1))
  if (after[index]?.path === path) return index
  const found = after.findIndex((row) => row.path === path)
  if (found >= 0) return found
  const parent = after.findIndex(
    (row) => row.kind === 'directory' && !row.expanded && path.startsWith(`${row.path}/`)
  )
  return parent >= 0 ? parent : Math.min(index, Math.max(0, after.length - 1))
}

export function sliceRows(
  list: WorkspaceTreeRow[],
  first: number,
  height: number,
  index: number
): WindowRow[] {
  // 给视口外的焦点行预留一个位置，滚动时保留该行的 DOM。
  const limit = 120 - 1
  const visible = Math.ceil(height / treeRowHeight) + 1
  const buffer = Math.max(0, Math.min(Math.ceil(visible / 2), Math.floor((limit - visible) / 2)))
  const count = Math.min(limit, visible + buffer * 2)
  const start = Math.max(0, Math.min(first - buffer, list.length - count))
  const end = Math.min(start + count, list.length)
  const items: WindowRow[] = []
  if (!count) return items
  // 视口高度会改变挂载行数，复用槽位只依赖固定上限，保留焦点节点。
  const focusSlot = index % limit
  const pinned = index < start || index >= end
  if (index < start) items.push({ row: list[index], index, slot: focusSlot })
  for (let i = start; i < end; i++) {
    const slot = i % limit
    items.push({ row: list[i], index: i, slot: pinned && slot === focusSlot ? limit : slot })
  }
  if (index >= end && index < list.length) items.push({ row: list[index], index, slot: focusSlot })
  return items
}

export function useTreeWindow(
  rows: ComputedRef<WorkspaceTreeRow[]>,
  search: ComputedRef<boolean>
): TreeWindow {
  const panel = useTemplateRef<HTMLElement>('panel')
  const body = useTemplateRef<HTMLElement>('treeBody')
  const cursor = ref(0)
  const top = ref(0)
  const offset = ref(0)
  const height = ref(0)
  let saved: { top: number; cursor: number; anchor?: string; path?: string } = { top: 0, cursor: 0 }

  const first = computed(() => Math.max(0, Math.floor((top.value - offset.value) / treeRowHeight)))
  const windowRows = computed(() => sliceRows(rows.value, first.value, height.value, cursor.value))

  function scroll(): void {
    const el = panel.value
    if (!el?.clientHeight) return
    top.value = el.scrollTop
    if (
      !el.contains(document.activeElement) &&
      (cursor.value < first.value || cursor.value >= first.value + height.value / treeRowHeight)
    ) {
      cursor.value = Math.max(0, Math.min(first.value, rows.value.length - 1))
    }
  }

  function restore(): void {
    const el = panel.value
    if (!el?.clientHeight) return
    el.scrollTop = top.value
    top.value = el.scrollTop
  }

  watch(
    panel,
    (el, _, cleanup) => {
      if (!el) return
      function measure(): void {
        if (!el?.clientHeight || !body.value) return
        height.value = el.clientHeight
        const next = body.value.offsetTop
        if (offset.value && top.value >= offset.value) top.value += next - offset.value
        offset.value = next
        restore()
      }
      measure()
      const observer = new ResizeObserver(measure)
      observer.observe(el)
      cleanup(() => observer.disconnect())
    },
    { flush: 'post' }
  )

  function focusRow(index: number): void {
    const el = panel.value
    if (!el) return
    if (!rows.value.length) return el.focus({ preventScroll: true })
    const target = Math.max(0, Math.min(index, rows.value.length - 1))
    cursor.value = target
    const y = offset.value + target * treeRowHeight
    if (!target) el.scrollTop = 0
    else if (y < el.scrollTop) el.scrollTop = y
    else if (y + treeRowHeight > el.scrollTop + height.value)
      el.scrollTop = y + treeRowHeight - height.value
    top.value = el.scrollTop
    void nextTick(() => {
      if (panel.value === el && cursor.value === target) {
        el.querySelector<HTMLElement>(`[data-tree-index="${target}"]`)?.focus({
          preventScroll: true
        })
      }
    })
  }

  watch([rows, search], ([next, searching], [previous, wasSearching]) => {
    if (searching !== wasSearching) {
      if (searching) {
        saved = {
          top: top.value,
          cursor: cursor.value,
          anchor: previous[first.value]?.path,
          path: previous[cursor.value]?.path
        }
        top.value = cursor.value = 0
      } else {
        top.value = saved.top
        cursor.value = rowIndex(saved.path, next, saved.cursor)
        const anchor = first.value
        if (top.value >= offset.value)
          top.value += (rowIndex(saved.anchor, next, anchor) - anchor) * treeRowHeight
      }
      void nextTick(restore)
      return
    }
    if (top.value >= offset.value && previous.length) {
      const anchor = first.value
      const delta = rowIndex(previous[anchor]?.path, next, anchor) - anchor
      if (delta) {
        top.value += delta * treeRowHeight
        void nextTick(restore)
      }
    }
    const index = cursor.value
    const hadFocus = panel.value?.contains(document.activeElement)
    cursor.value = rowIndex(previous[index]?.path, next, index)
    if (hadFocus && (index !== cursor.value || previous[index]?.path !== next[cursor.value]?.path))
      void nextTick(() => focusRow(cursor.value))
  })

  function reset(): void {
    saved = { top: 0, cursor: 0 }
    top.value = cursor.value = 0
    void nextTick(restore)
  }

  return { windowRows, cursor, scroll, focusRow, reset }
}
