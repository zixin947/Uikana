export function floatingPosition(
  anchor: { left: number; top: number; bottom: number },
  viewport: { width: number; height: number },
  desiredWidth: number,
  desiredHeight: number
): { left: number; top: number; width: number; maxHeight: number } {
  const inset = 12
  const width = Math.max(0, Math.min(desiredWidth, viewport.width - inset * 2))
  const below = Math.max(0, viewport.height - anchor.bottom - inset - 8)
  const above = Math.max(0, anchor.top - inset - 8)
  const useBelow = below >= Math.min(desiredHeight, 240) || below >= above
  const maxHeight = Math.min(540, Math.max(below, above, 120), viewport.height - inset * 2)
  const top = useBelow ? anchor.bottom + 8 : anchor.top - Math.min(desiredHeight, maxHeight) - 8
  return {
    left: Math.max(inset, Math.min(anchor.left, viewport.width - width - inset)),
    top: Math.max(
      inset,
      Math.min(top, viewport.height - Math.min(desiredHeight, maxHeight) - inset)
    ),
    width,
    maxHeight
  }
}
