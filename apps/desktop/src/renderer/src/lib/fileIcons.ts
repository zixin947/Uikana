// 文件树图标：使用 Material Icon Theme（MIT）的清单与 SVG。
import manifest from 'material-icon-theme/dist/material-icons.json'
import { shallowReactive } from 'vue'
import plainFile from 'material-icon-theme/icons/file.svg?url'
import plainFolder from 'material-icon-theme/icons/folder.svg?url'

type IconMap = Record<string, string>
interface IconManifest {
  iconDefinitions: Record<string, { iconPath: string }>
  file: string
  folder: string
  folderExpanded: string
  fileNames: IconMap
  fileExtensions: IconMap
  folderNames: IconMap
  folderNamesExpanded: IconMap
  light?: Partial<
    Pick<IconManifest, 'fileNames' | 'fileExtensions' | 'folderNames' | 'folderNamesExpanded'>
  >
}

const icons = manifest as unknown as IconManifest
const urls = import.meta.glob<string>(
  [
    '../../../../node_modules/material-icon-theme/icons/*.svg',
    '!../../../../node_modules/material-icon-theme/icons/{file,folder}.svg'
  ],
  {
    query: '?url',
    import: 'default'
  }
)
const byName = new Map(
  Object.entries(urls).map(([path, url]) => [path.slice(path.lastIndexOf('/') + 1, -4), url])
)
const loaded = shallowReactive(
  new Map([
    ['file', plainFile],
    ['folder', plainFolder]
  ])
)
const loading = new Set<string>()

function lookup(map: IconMap | undefined, key: string): string | undefined {
  return map && Object.hasOwn(map, key) ? map[key] : undefined
}

export function fileIconName(
  name: string,
  isDirectory: boolean,
  isOpen = false,
  theme: 'light' | 'dark' = 'dark'
): string {
  const key = name.toLowerCase()
  const light = theme === 'light' ? icons.light : undefined
  if (isDirectory) {
    const field = isOpen ? 'folderNamesExpanded' : 'folderNames'
    return (
      lookup(light?.[field], key) ??
      lookup(icons[field], key) ??
      (isOpen ? icons.folderExpanded : icons.folder)
    )
  }
  const named = lookup(light?.fileNames, key) ?? lookup(icons.fileNames, key)
  if (named) return named
  // 从最长的扩展名开始匹配，例如 a.d.ts 先试 d.ts 再试 ts。
  for (let index = key.indexOf('.'); index !== -1; index = key.indexOf('.', index + 1)) {
    const extension = key.slice(index + 1)
    const icon = lookup(light?.fileExtensions, extension) ?? lookup(icons.fileExtensions, extension)
    if (icon) return icon
  }
  return icons.file
}

// 文件名或扩展名能匹配到专门图标时才视为文件引用，避免把 console.log 之类误判。
export function hasFileIcon(name: string): boolean {
  const key = name.toLowerCase()
  if (lookup(icons.fileNames, key)) return true
  for (let index = key.indexOf('.'); index !== -1; index = key.indexOf('.', index + 1)) {
    if (lookup(icons.fileExtensions, key.slice(index + 1))) return true
  }
  return false
}

export function fileIconUrl(
  name: string,
  isDirectory: boolean,
  isOpen = false,
  theme: 'light' | 'dark' = 'dark'
): string {
  const icon = fileIconName(name, isDirectory, isOpen, theme)
  // 少数图标的定义名与文件名不同，按清单里的路径取文件。
  const path = icons.iconDefinitions[icon]?.iconPath ?? icon
  const file = path.slice(path.lastIndexOf('/') + 1).replace(/\.svg$/, '')
  const fallback = isDirectory ? plainFolder : plainFile
  const ready = loaded.get(file)
  if (ready) return ready
  const load = byName.get(file)
  if (load && !loading.has(file)) {
    loading.add(file)
    void load()
      .then(
        (url) => loaded.set(file, url),
        () => loaded.set(file, fallback)
      )
      .finally(() => loading.delete(file))
  }
  return fallback
}
