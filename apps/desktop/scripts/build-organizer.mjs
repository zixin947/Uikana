import { mkdirSync, renameSync, rmSync, statSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { join } from 'node:path'

if (process.platform !== 'darwin') process.exit(0)
const directory = join(import.meta.dirname, '../build/organizer')
const source = join(directory, 'Organizer.swift')
const plist = join(directory, 'Info.plist')
const output = join(import.meta.dirname, '../resources/organizer', 'darwin-' + process.arch)
const binary = join(output, 'uikana-organizer')
const latest = Math.max(statSync(source).mtimeMs, statSync(plist).mtimeMs)
if ((statSync(binary, { throwIfNoEntry: false })?.mtimeMs ?? 0) >= latest) process.exit(0)
mkdirSync(output, { recursive: true })
const temporary = binary + '.' + process.pid
const result = spawnSync(
  'xcrun',
  [
    'swiftc',
    '-swift-version',
    '6',
    '-O',
    '-parse-as-library',
    '-framework',
    'EventKit',
    '-Xlinker',
    '-sectcreate',
    '-Xlinker',
    '__TEXT',
    '-Xlinker',
    '__info_plist',
    '-Xlinker',
    plist,
    source,
    '-o',
    temporary
  ],
  { stdio: 'inherit' }
)
if (result.status !== 0) {
  rmSync(temporary, { force: true })
  console.error('构建 macOS 日程桥接失败，请确认已安装支持 Swift 6 的 Xcode 命令行工具。')
  process.exit(1)
}
renameSync(temporary, binary)
