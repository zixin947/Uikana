// 回复里的文件引用：行内代码看起来像文件名或路径时，显示成带图标、可点击的文件标签。
import { hasFileIcon } from './fileIcons'

const fileLike =
  /^(?:~|\.{1,2})?\/?(?:[\p{L}\p{N}_.@+-]+\/)*[\p{L}\p{N}_@+-][\p{L}\p{N}_.@+-]*\.[A-Za-z][A-Za-z0-9]{0,9}$/u

export function looksLikeFileName(text: string): boolean {
  if (text.length > 200 || !fileLike.test(text)) return false
  const name = text.slice(text.lastIndexOf('/') + 1)
  return hasFileIcon(name)
}

// 把引用转换成工作区内的相对路径；只有文件名时返回 null，交给搜索定位。
export function workspaceRelativePath(
  text: string,
  root: string | null | undefined
): string | null {
  let path = text
  if (root && path.startsWith(`${root.replace(/\/+$/, '')}/`)) {
    path = path.slice(root.replace(/\/+$/, '').length + 1)
  } else if (path.startsWith('/') || path.startsWith('~')) {
    return null
  }
  path = path.replace(/^(?:\.\/)+/, '')
  if (path.startsWith('../')) return null
  return path.includes('/') ? path : null
}
