export function deferredSave(
  save: () => void,
  delay: number
): {
  schedule: () => void
  flush: () => void
} {
  let pending: ReturnType<typeof setTimeout> | undefined
  function flush(): void {
    if (pending === undefined) return
    clearTimeout(pending)
    pending = undefined
    save()
  }
  function schedule(): void {
    clearTimeout(pending)
    pending = setTimeout(flush, delay)
  }
  return { schedule, flush }
}
