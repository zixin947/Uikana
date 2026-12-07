import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

if (process.platform === 'darwin') {
  const script = fileURLToPath(new URL('build-kernel.py', import.meta.url))
  const result = spawnSync('python3', [script, '--arch', process.arch, ...process.argv.slice(2)], {
    stdio: 'inherit'
  })
  if (result.error) {
    console.error(`准备 Uikana 内核失败。无法启动 Python 3。 ${result.error.message}`)
  }
  process.exitCode = result.status ?? 1
}
