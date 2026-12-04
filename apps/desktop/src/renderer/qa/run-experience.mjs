import { mkdtemp, mkdir, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
const root = resolve(import.meta.dirname, '../../..')
const temporary = await mkdtemp(join(tmpdir(), 'uikana-experience-020-'))
const output = process.env.UIKANA_EXPERIENCE_OUTPUT || temporary
await mkdir(output, { recursive: true })
const environment = {
  ...process.env,
  UIKANA_EXPERIENCE_ROOT: root,
  UIKANA_EXPERIENCE_OUTPUT: output,
  UIKANA_EXPERIENCE_PROFILE: join(temporary, 'profile')
}
delete environment.ELECTRON_RUN_AS_NODE
const child = spawn(
  createRequire(import.meta.url)('electron'),
  [join(import.meta.dirname, 'experience.cjs')],
  { env: environment, stdio: 'inherit' }
)
child.on('exit', async (code) => {
  try {
    const result = JSON.parse(await readFile(join(output, 'evidence.json'), 'utf8'))
    process.exitCode =
      code === 0 && result.complete && result.profile === environment.UIKANA_EXPERIENCE_PROFILE
        ? 0
        : 1
  } catch {
    process.exitCode = 1
  }
})
