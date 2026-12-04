import { build } from 'esbuild'
import { mkdtemp, mkdir, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
const root = resolve(import.meta.dirname, '..')
const temporary = await mkdtemp(join(tmpdir(), 'uikana-browser-e2e-'))
const output = process.env.UIKANA_BROWSER_TEST_OUTPUT || temporary
await mkdir(output, { recursive: true })
await build({
  entryPoints: [join(root, 'src/main/browser.integration.ts')],
  outfile: join(temporary, 'test.cjs'),
  platform: 'node',
  format: 'cjs',
  bundle: true,
  external: ['electron']
})
const environment = {
  ...process.env,
  UIKANA_BROWSER_TEST_ROOT: root,
  UIKANA_BROWSER_TEST_PROFILE: join(temporary, 'profile'),
  UIKANA_BROWSER_TEST_OUTPUT: output
}
delete environment.ELECTRON_RUN_AS_NODE
const child = spawn(require('electron'), [join(temporary, 'test.cjs')], {
  stdio: 'inherit',
  env: environment
})
child.on('exit', async (code) => {
  try {
    const evidence = JSON.parse(await readFile(join(output, 'evidence.json'), 'utf8'))
    process.exitCode =
      code === 0 &&
      evidence.complete &&
      evidence.profile === environment.UIKANA_BROWSER_TEST_PROFILE
        ? 0
        : 1
  } catch {
    process.exitCode = 1
  }
})
