import { watch, type Ref } from 'vue'
import { useChatStore, type ChatMessage } from '../stores/chat'
import { useInterfaceStore } from '../stores/interface'

export function useMessageScroll(
  list: Ref<HTMLElement | null>,
  messages: Ref<ChatMessage[]>,
  bottomThreshold = 80
): { onScroll: () => void; followLatest: () => void } {
  const chat = useChatStore()
  const ui = useInterfaceStore()
  let following = true
  let positionedTop: number | null = null

  function followLatest(): void {
    following = true
    positionedTop = null
  }

  function onScroll(): void {
    const element = list.value
    if (!element || element.scrollTop === positionedTop) return
    positionedTop = null
    following = element.scrollHeight - element.scrollTop - element.clientHeight < bottomThreshold
  }

  watch(() => chat.activeConversationId, followLatest, { flush: 'sync' })
  watch(
    [list, messages, () => chat.visibleConversationId, () => ui.messageTarget],
    ([element, , visibleId, target]) => {
      if (!element || !visibleId) return
      if (target?.conversationId === visibleId) {
        const message = element.querySelector<HTMLElement>(
          `[data-message-id="${CSS.escape(target.messageId)}"]`
        )
        if (!message) return
        following = false
        message.scrollIntoView({ block: 'center' })
        positionedTop = element.scrollTop
        ui.messageTarget = null
      } else if (following) {
        element.scrollTop = element.scrollHeight
      }
    },
    { deep: true, immediate: true, flush: 'post' }
  )
  return { onScroll, followLatest }
}
