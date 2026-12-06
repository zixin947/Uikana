import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

if (process.platform === 'darwin') {
  const script = fileURLToPath(new URL('setup-kernel.py', import.meta.url))
  const result = spawnSync(
    'python3',
    [script, '--from-source', '--arch', process.arch, ...process.argv.slice(2)],
    { stdio: 'inherit' }
  )
  if (result.error) {
    console.error(`准备 Kernel 失败。无法启动 Python 3。 ${result.error.message}`)
  }
  process.exitCode = result.status ?? 1
}
