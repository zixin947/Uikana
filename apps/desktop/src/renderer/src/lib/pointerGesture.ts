type GestureResult = 'tap' | 'drag' | 'cancel'

interface PointerGesture {
  axis: 'horizontal' | 'vertical' | 'down'
  threshold: number
  capture: 'press' | 'drag'
  move: (distance: number, time: number) => void
  finish: (result: GestureResult) => void
}

export function isPrimaryPress(event: PointerEvent): boolean {
  return event.isPrimary && event.button === 0
}

export function trackPointer(start: PointerEvent, gesture: PointerGesture): () => void {
  const target = start.currentTarget as HTMLElement
  const { pointerId, clientX, clientY } = start
  const horizontal = gesture.axis === 'horizontal'
  const controller = new AbortController()
  const { signal } = controller
  let dragging = false

  function finish(result: GestureResult): void {
    if (signal.aborted) return
    controller.abort()
    if (target.hasPointerCapture(pointerId)) target.releasePointerCapture(pointerId)
    gesture.finish(result)
  }

  function cancel(): void {
    finish('cancel')
  }

  function pointerCancelled(event: PointerEvent): void {
    if (event.pointerId !== pointerId) return
    // 子元素把触摸捕获交给拖动容器时也会冒泡失捕事件。
    if (event.type === 'lostpointercapture' && event.target !== target) return
    cancel()
  }

  function visibilityChanged(): void {
    if (document.hidden) cancel()
  }

  function escape(event: KeyboardEvent): void {
    if (event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    cancel()
  }

  function sample(event: PointerEvent): void {
    if (event.pointerId !== pointerId) return
    const dx = event.clientX - clientX
    const dy = event.clientY - clientY
    const distance = horizontal ? dx : dy
    if (!dragging && Math.max(Math.abs(dx), Math.abs(dy)) >= gesture.threshold) {
      const cross = horizontal ? dy : dx
      if (Math.abs(distance) <= Math.abs(cross) || (gesture.axis === 'down' && distance < 0))
        return cancel()
      dragging = true
      if (gesture.capture === 'drag' && event.type === 'pointermove')
        target.setPointerCapture(pointerId)
    }
    if (dragging) gesture.move(distance, event.timeStamp)
    if (event.type === 'pointerup') finish(dragging ? 'drag' : 'tap')
  }

  if (gesture.capture === 'press') target.setPointerCapture(pointerId)
  const options = { capture: true, signal }
  window.addEventListener('pointermove', sample, options)
  window.addEventListener('pointerup', sample, options)
  window.addEventListener('pointercancel', pointerCancelled, options)
  target.addEventListener('lostpointercapture', pointerCancelled, { signal })
  window.addEventListener('blur', cancel, { signal })
  document.addEventListener('visibilitychange', visibilityChanged, { signal })
  window.addEventListener('keydown', escape, options)
  return cancel
}
