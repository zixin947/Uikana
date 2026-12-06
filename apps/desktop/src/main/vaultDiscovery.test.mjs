import assert from 'node:assert/strict'
import { mkdir, mkdtemp, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { discoverObsidianDirectories } from './vaultDiscovery.ts'

test('只读发现实际存在的笔记库并忽略过期与重复登记', async () => {
  const temporary = await mkdtemp(join(tmpdir(), 'uikana-vault-discovery-'))
  try {
    const registry = join(temporary, 'obsidian', 'obsidian.json')
    const vault = join(temporary, '验收笔记')
    await mkdir(join(temporary, 'obsidian'))
    await mkdir(join(vault, '.obsidian'), { recursive: true })
    const original = JSON.stringify({
      vaults: {
        valid: { path: vault },
        duplicate: { path: vault },
        missing: { path: join(temporary, '移走的库') },
        relative: { path: 'relative' },
        invalid: { path: 12 }
      }
    })
    await writeFile(registry, original)
    assert.deepEqual(await discoverObsidianDirectories(temporary), [
      {
        rootPath: await realpath(vault),
        displayName: '验收笔记',
        isObsidianVault: true
      }
    ])
    const { readFile } = await import('node:fs/promises')
    assert.equal(await readFile(registry, 'utf8'), original)
  } finally {
    await rm(temporary, { recursive: true, force: true })
  }
})
