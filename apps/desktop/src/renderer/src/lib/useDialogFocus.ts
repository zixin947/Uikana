import { nextTick, onBeforeUnmount, watch, type Ref } from 'vue'

export function useDialogFocus(
  element: Ref<HTMLElement | null>,
  opened: Ref<boolean>,
  close: () => void
): void {
  let previous: HTMLElement | null = null
  function keyboard(event: KeyboardEvent): void {
    if (!opened.value || event.isComposing) return
    const top = [...document.querySelectorAll<HTMLElement>('[aria-modal="true"]')]
      .filter((item) => item.getClientRects().length)
      .at(-1)
    if (top && top !== element.value) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      close()
      return
    }
    if (event.key !== 'Tab') return
    const items = Array.from(
      element.value?.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), a[href], [tabindex="0"]'
      ) ?? []
    ).filter((item) => item.getClientRects().length)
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
  watch(
    opened,
    async (value) => {
      if (value) {
        previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
        document.addEventListener('keydown', keyboard, true)
        await nextTick()
        if (opened.value)
          element.value
            ?.querySelector<HTMLElement>('input:not(:disabled), button:not(:disabled)')
            ?.focus()
      } else {
        document.removeEventListener('keydown', keyboard, true)
        previous?.focus()
      }
    },
    { immediate: true }
  )
  onBeforeUnmount(() => document.removeEventListener('keydown', keyboard, true))
}
