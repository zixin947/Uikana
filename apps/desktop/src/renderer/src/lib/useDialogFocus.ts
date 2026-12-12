import { nextTick, onBeforeUnmount, watch, type Ref } from 'vue'

const tabbable =
  'button, input, textarea, select, a[href], summary, [tabindex], [contenteditable="true"]'
function canFocus(node: HTMLElement): boolean {
  return (
    node.tabIndex >= 0 &&
    !node.matches(':disabled') &&
    !node.closest('[inert], [aria-hidden="true"]') &&
    node.checkVisibility({ visibilityProperty: true })
  )
}

function topModal(): HTMLElement | undefined {
  return [...document.querySelectorAll<HTMLElement>('[aria-modal="true"]')]
    .filter((item) => item.checkVisibility({ visibilityProperty: true }))
    .at(-1)
}

export function useDialogFocus(
  element: Ref<HTMLElement | null>,
  opened: Ref<boolean>,
  close: () => void
): void {
  let previous: HTMLElement | null = null
  function keyboard(event: KeyboardEvent): void {
    if (
      !opened.value ||
      event.isComposing ||
      event.defaultPrevented ||
      (event.key !== 'Escape' && event.key !== 'Tab')
    )
      return
    const top = topModal()
    if (top && top !== element.value) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      close()
      return
    }
    const items = Array.from(element.value?.querySelectorAll<HTMLElement>(tabbable) ?? []).filter(
      canFocus
    )
    const first = items[0]
    const last = items.at(-1)
    if (!first) {
      event.preventDefault()
      element.value?.focus()
    } else if (
      event.shiftKey &&
      (document.activeElement === first || !element.value?.contains(document.activeElement))
    ) {
      event.preventDefault()
      last?.focus()
    } else if (
      !event.shiftKey &&
      (document.activeElement === last || !element.value?.contains(document.activeElement))
    ) {
      event.preventDefault()
      first.focus()
    }
  }
  function release(): void {
    document.removeEventListener('keydown', keyboard, true)
    const trigger = previous
    previous = null
    if (!trigger) return
    void nextTick(() => {
      const top = topModal()
      if (
        trigger.isConnected &&
        (!top || top.contains(trigger)) &&
        (!document.activeElement || document.activeElement === document.body)
      )
        trigger.focus({ preventScroll: true })
    })
  }
  watch(
    opened,
    (active) => {
      if (!active) return release()
      previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
      document.addEventListener('keydown', keyboard, true)
    },
    { immediate: opened.value }
  )
  watch(
    [opened, element],
    ([active, dialog]) => {
      if (!active || !dialog || dialog.contains(document.activeElement)) return
      const top = topModal()
      if (top && top !== dialog) return
      const first = Array.from(dialog.querySelectorAll<HTMLElement>(tabbable)).find(canFocus)
      if (!first && !dialog.hasAttribute('tabindex')) dialog.tabIndex = -1
      ;(first ?? dialog).focus({ preventScroll: true })
    },
    { flush: 'post' }
  )
  onBeforeUnmount(() => {
    if (opened.value || previous) release()
  })
}
