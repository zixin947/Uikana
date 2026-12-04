export interface DiffLine {
  kind: 'same' | 'added' | 'removed'
  text: string
  before: number | null
  after: number | null
}
export interface LineDiff {
  lines: DiffLine[]
  added: number
  removed: number
  coarse: boolean
  truncated: boolean
}

// 中段 LCS 有严格内存上限；超大改动保留完整事实计数，明确标注整段替换。
export function lineDiff(before: string, after: string): LineDiff {
  const split = (text: string): string[] => (text ? text.split('\n') : [])
  const a = split(before),
    b = split(after)
  let prefix = 0,
    suffix = 0
  while (prefix < Math.min(a.length, b.length) && a[prefix] === b[prefix]) prefix++
  while (
    suffix < Math.min(a.length, b.length) - prefix &&
    a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  )
    suffix++
  const left = a.slice(prefix, a.length - suffix),
    right = b.slice(prefix, b.length - suffix)
  const coarse = (left.length + 1) * (right.length + 1) > 1_000_000
  const result: LineDiff = { lines: [], added: 0, removed: 0, coarse, truncated: false }
  let oldLine = 1,
    newLine = 1
  function push(kind: DiffLine['kind'], text: string): void {
    const line = {
      kind,
      text,
      before: kind === 'added' ? null : oldLine++,
      after: kind === 'removed' ? null : newLine++
    }
    if (kind === 'added') result.added++
    if (kind === 'removed') result.removed++
    if (result.lines.length < 2000) result.lines.push(line)
    else result.truncated = true
  }
  for (const text of a.slice(0, prefix)) push('same', text)
  if (coarse) {
    for (const text of left) push('removed', text)
    for (const text of right) push('added', text)
  } else {
    const width = right.length + 1
    const table = new Uint32Array((left.length + 1) * width)
    for (let i = left.length - 1; i >= 0; i--)
      for (let j = right.length - 1; j >= 0; j--)
        table[i * width + j] =
          left[i] === right[j]
            ? table[(i + 1) * width + j + 1] + 1
            : Math.max(table[(i + 1) * width + j], table[i * width + j + 1])
    let i = 0,
      j = 0
    while (i < left.length || j < right.length) {
      if (i < left.length && j < right.length && left[i] === right[j]) {
        push('same', left[i++])
        j++
      } else if (
        i < left.length &&
        (j === right.length || table[(i + 1) * width + j] >= table[i * width + j + 1])
      )
        push('removed', left[i++])
      else push('added', right[j++])
    }
  }
  for (const text of a.slice(a.length - suffix)) push('same', text)
  return result
}
