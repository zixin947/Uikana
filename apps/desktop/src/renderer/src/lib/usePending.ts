import { onScopeDispose, ref, watch, type Ref } from 'vue'

export function useDelayedIndicator(
  busy: Readonly<Ref<boolean>>,
  delay = 150
): Readonly<Ref<boolean>> {
  const visible = ref(false)
  watch(
    busy,
    (active, _, cleanup) => {
      visible.value = false
      if (!active) return
      const timer = setTimeout(() => (visible.value = true), delay)
      cleanup(() => clearTimeout(timer))
    },
    { immediate: true }
  )
  return visible
}

export function useLatestRequest(): { begin: () => AbortSignal; cancel: () => void } {
  let controller: AbortController | undefined
  function cancel(): void {
    controller?.abort()
    controller = undefined
  }
  onScopeDispose(cancel)
  return {
    begin() {
      cancel()
      controller = new AbortController()
      return controller.signal
    },
    cancel
  }
}
