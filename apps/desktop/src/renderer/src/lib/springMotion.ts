interface SpringMotion {
  from: number
  to: number
  velocity: number
  update: (value: number) => void
  complete: () => void
}

export function springMotion({ from, to, velocity, update, complete }: SpringMotion): () => void {
  // 临界阻尼的解析解使用实际经过的毫秒数，掉帧时无需追补积分。
  const rate = 0.036
  const displacement = from - to
  const momentum = velocity + rate * displacement
  const start = performance.now()
  let frame = requestAnimationFrame(step)

  function step(now: number): void {
    const elapsed = Math.max(0, now - start)
    const decay = Math.exp(-rate * elapsed)
    const distance = (displacement + momentum * elapsed) * decay
    const speed = (velocity - rate * momentum * elapsed) * decay
    if (Math.abs(distance) < 0.25 && Math.abs(speed) < 0.01) {
      update(to)
      complete()
      return
    }
    update(to + distance)
    frame = requestAnimationFrame(step)
  }

  return () => cancelAnimationFrame(frame)
}
