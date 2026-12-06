import { lstat, open, realpath, stat } from 'node:fs/promises'
import { basename, isAbsolute, join } from 'node:path'

interface ObsidianDirectory {
  rootPath: string
  displayName: string
  isObsidianVault: boolean
}

function registeredPaths(data: unknown): string[] {
  if (typeof data !== 'object' || data === null || !('vaults' in data)) return []
  const { vaults } = data
  if (typeof vaults !== 'object' || vaults === null || Array.isArray(vaults)) return []
  return Object.values(vaults)
    .slice(0, 500)
    .flatMap((record: unknown) =>
      typeof record === 'object' &&
      record !== null &&
      'path' in record &&
      typeof record.path === 'string' &&
      record.path.length <= 4096 &&
      isAbsolute(record.path)
        ? [record.path]
        : []
    )
}

export async function discoverObsidianDirectories(appData: string): Promise<ObsidianDirectory[]> {
  const limit = 512 * 1024
  let paths: string[]
  try {
    const registry = await open(join(appData, 'obsidian', 'obsidian.json'), 'r')
    try {
      const info = await registry.stat()
      if (!info.isFile() || info.size > limit) return []
      const buffer = Buffer.alloc(limit + 1)
      const { bytesRead } = await registry.read(buffer)
      if (bytesRead > limit) return []
      paths = registeredPaths(JSON.parse(buffer.toString('utf8', 0, bytesRead)))
    } finally {
      await registry.close()
    }
  } catch {
    // Obsidian 可能尚未安装，手动目录选择仍可使用。
    return []
  }

  const directories = new Map<string, ObsidianDirectory>()
  for (const path of paths) {
    try {
      const rootPath = await realpath(path)
      if (!(await stat(rootPath)).isDirectory() || directories.has(rootPath)) continue
      const marker = await lstat(join(rootPath, '.obsidian')).catch(() => null)
      directories.set(rootPath, {
        rootPath,
        displayName: basename(rootPath) || 'Obsidian',
        isObsidianVault: marker?.isDirectory() ?? false
      })
    } catch {
      continue
    }
  }
  return Array.from(directories.values()).sort((a, b) => a.displayName.localeCompare(b.displayName))
}
