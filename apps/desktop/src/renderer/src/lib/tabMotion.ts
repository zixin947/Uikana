import { nextTick, onBeforeUnmount, onMounted, useTemplateRef, watch, type Ref } from 'vue'

interface TabMotion {
  strip: Ref<HTMLElement | null>
  focusTab: (id: string) => void
  reorder: (id: string, update: () => void) => Promise<void>
}

interface TabPosition {
  x: number
  visible: boolean
}

export function useTabMotion(ids: Ref<string[]>, selected: () => string): TabMotion {
  const strip = useTemplateRef<HTMLElement>('strip')
  const indicator = useTemplateRef<HTMLElement>('indicator')
  const tabNodes = useTemplateRef<HTMLElement[]>('tabNodes')
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
  const moves = new Set<Animation>()
  let observer: ResizeObserver | undefined

  function findTab(id: string): HTMLElement | undefined {
    return tabNodes.value?.find((tab) => tab.dataset.tabId === id)
  }

  function reveal(tab: HTMLElement): void {
    const viewport = strip.value
    if (!viewport) return
    const left = tab.offsetLeft
    const right = left + tab.offsetWidth
    if (left >= viewport.scrollLeft && right <= viewport.scrollLeft + viewport.clientWidth) return
    tab.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }

  function focusTab(id: string): void {
    const tab = findTab(id)
    if (!tab) return
    tab.querySelector<HTMLElement>('[role="tab"]')?.focus({ preventScroll: true })
    reveal(tab)
  }

  function alignIndicator(): void {
    const marker = indicator.value
    if (!marker) return
    const tab = findTab(selected())
    if (!tab) {
      if (!marker.hidden) marker.hidden = true
      return
    }
    // 使用滚动内容坐标，避免把正在播放的位移算进目标位置。
    const transform = `translateX(${tab.offsetLeft}px) scaleX(${tab.offsetWidth})`
    if (marker.style.transform !== transform) marker.style.transform = transform
    if (marker.hidden) marker.hidden = false
  }

  function showSelected(): void {
    const tab = findTab(selected())
    if (tab) reveal(tab)
    alignIndicator()
  }

  function observeTabs(): void {
    observer?.disconnect()
    if (strip.value) observer?.observe(strip.value)
    for (const tab of tabNodes.value ?? []) observer?.observe(tab)
    alignIndicator()
  }

  function stopMoves(): void {
    for (const move of moves) move.cancel()
    moves.clear()
  }

  function positions(viewport: HTMLElement): Map<HTMLElement, TabPosition> {
    const bounds = viewport.getBoundingClientRect()
    const origin = bounds.left - viewport.scrollLeft
    const result = new Map<HTMLElement, TabPosition>()
    for (const tab of tabNodes.value ?? []) {
      const rect = tab.getBoundingClientRect()
      result.set(tab, {
        x: rect.left - origin,
        visible: rect.right > bounds.left && rect.left < bounds.right
      })
    }
    return result
  }

  async function reorder(id: string, update: () => void): Promise<void> {
    const viewport = strip.value
    // 先采样屏幕上的实际位置，再取消上一次重排，连续按键可以从中途接续。
    const first = viewport && !reduced.matches ? positions(viewport) : null
    stopMoves()
    update()
    await nextTick()
    focusTab(id)
    if (!first || !viewport || strip.value !== viewport || reduced.matches) return
    const last = positions(viewport)
    const style = getComputedStyle(viewport)
    const duration = parseFloat(style.getPropertyValue('--motion-panel'))
    const easing = style.getPropertyValue('--motion-ease').trim()
    if (!(duration > 0)) return
    for (const [tab, end] of last) {
      const start = first.get(tab)
      if (!start || start.x === end.x || (!start.visible && !end.visible)) continue
      const move = tab.animate(
        [{ transform: `translateX(${start.x - end.x}px)` }, { transform: 'translateX(0)' }],
        { duration, easing }
      )
      moves.add(move)
      move.onfinish = () => moves.delete(move)
    }
  }

  watch(
    ids,
    (next, previous) => {
      if (next.length !== previous.length || next.some((id, i) => id !== previous[i])) observeTabs()
    },
    { flush: 'post' }
  )
  watch(selected, showSelected, { flush: 'post' })
  onMounted(() => {
    observer = new ResizeObserver(alignIndicator)
    observeTabs()
    showSelected()
    reduced.addEventListener('change', stopMoves)
  })
  onBeforeUnmount(() => {
    observer?.disconnect()
    reduced.removeEventListener('change', stopMoves)
    stopMoves()
  })

  return { strip, focusTab, reorder }
}
