import { onScopeDispose, watch, type Ref } from 'vue'
import { useChatStore, type ChatMessage } from '../stores/chat'
import { useInterfaceStore } from '../stores/interface'

interface ReadingPoint {
  id: string
  offset: number
}

const positions = new WeakMap<object, Map<string, ReadingPoint>>()

function locate(element: HTMLElement, id: string): HTMLElement | null {
  return element.querySelector<HTMLElement>('[data-message-id="' + CSS.escape(id) + '"]')
}

function visibleAnchor(element: HTMLElement): ReadingPoint | null {
  const rows = element.querySelectorAll<HTMLElement>('[data-message-id]')
  const top = element.getBoundingClientRect().top
  let low = 0
  let high = rows.length
  while (low < high) {
    const mid = (low + high) >>> 1
    if (rows[mid].getBoundingClientRect().bottom <= top) low = mid + 1
    else high = mid
  }
  const row = rows[low]
  if (!row?.dataset.messageId) return null
  return { id: row.dataset.messageId, offset: row.getBoundingClientRect().top - top }
}

export function useMessageScroll(
  list: Ref<HTMLElement | null>,
  messages: Ref<ChatMessage[]>,
  bottomThreshold = 80
): { onScroll: () => void; followLatest: () => void } {
  const chat = useChatStore()
  const ui = useInterfaceStore()
  const saved = positions.get(chat) ?? new Map<string, ReadingPoint>()
  positions.set(chat, saved)
  let owner = ''
  let following = true
  let positionedTop: number | null = null
  let frame = 0
  let resize: ResizeObserver | undefined

  function remember(): void {
    const element = list.value
    if (!owner || !element?.clientHeight || element.scrollTop === positionedTop) return
    saved.delete(owner)
    if (following) return
    const point = visibleAnchor(element)
    if (point) saved.set(owner, point)
    if (saved.size > 64) saved.delete(saved.keys().next().value!)
  }

  function followLatest(): void {
    following = true
    positionedTop = null
    saved.delete(owner)
  }

  function onScroll(): void {
    const element = list.value
    if (
      !element?.clientHeight ||
      element.scrollTop === positionedTop ||
      owner !== chat.visibleConversationId
    )
      return
    positionedTop = null
    following = element.scrollHeight - element.scrollTop - element.clientHeight < bottomThreshold
    remember()
  }

  function pinEnd(): void {
    const node = list.value
    if (following && node?.clientHeight && owner && owner === chat.visibleConversationId)
      node.scrollTop = node.scrollHeight
  }
  function reposition(element: HTMLElement): boolean {
    const point = saved.get(owner)
    if (!point) return false
    const anchor = locate(element, point.id)
    if (!anchor) return false
    const shift =
      anchor.getBoundingClientRect().top - element.getBoundingClientRect().top - point.offset
    if (Math.abs(shift) >= 0.5) element.scrollTop += shift
    positionedTop = element.scrollTop
    return true
  }
  function resized(): void {
    const element = list.value
    if (!element?.clientHeight || owner !== chat.visibleConversationId) return
    if (following) pinEnd()
    else if (positionedTop === null || positionedTop === element.scrollTop) reposition(element)
  }
  function schedule(): void {
    if (frame || !following || !owner || typeof requestAnimationFrame === 'undefined') return
    frame = requestAnimationFrame(() => {
      frame = 0
      pinEnd()
    })
  }

  watch(() => chat.visibleConversationId, remember, { flush: 'pre' })
  watch(
    [
      list,
      messages,
      () => messages.value.length,
      () => messages.value.at(-1)?.id,
      () => chat.visibleConversationId,
      () => ui.messageTarget
    ],
    ([element, , , , visibleId, target], [previous]) => {
      resize?.disconnect()
      if (!element || !visibleId) {
        owner = ''
        return
      }
      const changed = owner !== visibleId || element !== previous
      owner = visibleId
      if (changed) {
        positionedTop = null
        following = !saved.has(visibleId)
      }
      if (typeof ResizeObserver !== 'undefined') {
        resize ??= new ResizeObserver(resized)
        resize.observe(element)
        if (element.lastElementChild) resize.observe(element.lastElementChild)
      }
      if (target?.conversationId === visibleId) {
        const message = locate(element, target.messageId)
        if (!message) return
        following = false
        message.scrollIntoView({ block: 'center' })
        positionedTop = element.scrollTop
        if (message.getBoundingClientRect) {
          const offset = message.getBoundingClientRect().top - element.getBoundingClientRect().top
          saved.set(owner, { id: target.messageId, offset: Math.max(0, offset) })
        }
        ui.messageTarget = null
      } else if (following) {
        pinEnd()
      } else if (!reposition(element) && changed && messages.value.length) {
        followLatest()
        pinEnd()
      }
    },
    { immediate: true, flush: 'post' }
  )
  watch(() => messages.value.at(-1)?.content, schedule, { flush: 'post' })
  onScopeDispose(() => {
    resize?.disconnect()
    if (frame) cancelAnimationFrame(frame)
  })
  return { onScroll, followLatest }
}
