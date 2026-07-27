/* eslint-disable @typescript-eslint/explicit-function-return-type */
import { spawnSync } from 'node:child_process'
import { accessSync, constants, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const serviceBuildRoot = dirname(fileURLToPath(import.meta.url))
const desktopRoot = resolve(serviceBuildRoot, '..', '..')
const repositoryRoot = resolve(desktopRoot, '..', '..')
const architecture = process.arch

if (process.platform !== 'darwin' || !['arm64', 'x64'].includes(architecture)) {
  throw new Error('服务 sidecar 目前只支持 macOS arm64/x64 构建。')
}

const distributionRoot = join(serviceBuildRoot, 'dist', `darwin-${architecture}`)
const workRoot = join(serviceBuildRoot, 'work', architecture)
const requirements = join(serviceBuildRoot, 'requirements-build.lock')

rmSync(distributionRoot, { recursive: true, force: true })
rmSync(workRoot, { recursive: true, force: true })
mkdirSync(distributionRoot, { recursive: true })
mkdirSync(workRoot, { recursive: true })

buildService(
  join(repositoryRoot, 'backend'),
  join(serviceBuildRoot, 'specs', 'business-api.spec'),
  join(workRoot, 'business-api')
)
buildService(
  join(repositoryRoot, 'ai_service'),
  join(serviceBuildRoot, 'specs', 'ai-service.spec'),
  join(workRoot, 'ai-service')
)

const executables = [
  join(distributionRoot, 'business_api', 'uikana-business-api'),
  join(distributionRoot, 'ai_service', 'uikana-ai-service')
]
for (const executable of executables) {
  accessSync(executable, constants.X_OK)
}
writeFileSync(
  join(distributionRoot, 'manifest.json'),
  `${JSON.stringify(
    {
      format: 'pyinstaller-onedir',
      platform: 'darwin',
      arch: architecture,
      executables: ['business_api/uikana-business-api', 'ai_service/uikana-ai-service']
    },
    null,
    2
  )}\n`,
  { encoding: 'utf8', mode: 0o600 }
)

function buildService(projectRoot, specPath, workPath) {
  const result = spawnSync(
    'uv',
    [
      'run',
      '--project',
      projectRoot,
      '--with-requirements',
      requirements,
      'pyinstaller',
      '--noconfirm',
      '--clean',
      '--distpath',
      distributionRoot,
      '--workpath',
      workPath,
      specPath
    ],
    {
      cwd: repositoryRoot,
      // 使用 uv 自身的默认缓存；外部构建环境仍可显式传入 UV_CACHE_DIR。
      // 固定到 /tmp 的旧缓存可能只保留包内容而缺失 console script，
      // 导致已缓存 PyInstaller 时仍报“Failed to spawn: pyinstaller”。
      env: process.env,
      stdio: 'inherit'
    }
  )
  if (result.error) throw result.error
  if (result.status !== 0) {
    throw new Error(`sidecar 构建失败，退出码 ${String(result.status)}。`)
  }
}
