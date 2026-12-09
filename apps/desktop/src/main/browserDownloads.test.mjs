/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { chmod, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { BrowserDownloads } from './browserDownloads.ts'

const restrictedMessage =
  process.platform === 'darwin'
    ? '此类文件不能直接打开，请在 Finder 中查看。'
    : '此类文件不能直接打开，请在文件管理器中查看。'

async function fixture(t) {
  const directory = await mkdtemp(join(tmpdir(), 'uikana-downloads-test-'))
  t.after(() => rm(directory, { recursive: true, force: true }))
  const opened = []
  const shown = []
  const downloads = new BrowserDownloads({
    directory: () => directory,
    open: async (path) => {
      opened.push(path)
      return ''
    },
    show: (path) => shown.push(path)
  })

  async function download(name, mode = 0o644) {
    const item = new EventEmitter()
    let resolveFinished
    let staging
    const finished = new Promise((resolve) => {
      resolveFinished = resolve
    })
    item.getFilename = () => name
    item.getReceivedBytes = () => 8
    item.getTotalBytes = () => 8
    item.setSavePath = (path) => {
      staging = path
    }
    assert.ok(
      downloads.start(item, () => {
        const [latest] = downloads.list()
        if (latest.status === 'completed' || latest.status === 'failed') resolveFinished(latest)
      })
    )
    await writeFile(staging, 'fixture\n')
    await chmod(staging, mode)
    item.emit('done', {}, 'completed')
    const state = await finished
    assert.equal(state.status, 'completed')
    return state
  }

  return { directory, downloads, download, opened, shown }
}

test('限制脚本、安装包和快捷方式，扩展名大小写均生效', async (t) => {
  const { directory, downloads, download, opened, shown } = await fixture(t)
  const names = [
    'mac.app',
    'installer.PKG',
    'installer.mpkg',
    'image.dmg',
    'run.command',
    'script.sh',
    'caps.SH',
    'run.bash',
    'run.zsh',
    'run.tool',
    'settings.terminal',
    'automator.workflow',
    'script.scpt',
    'script.applescript',
    'app.jar',
    'script.py',
    'script.rb',
    'script.pl',
    'win.exe',
    'installer.msi',
    'run.bat',
    'run.cmd',
    'run.ps1',
    'script.vbs',
    'script.js',
    'script.jsx',
    'page.webloc',
    'location.inetloc',
    'location.fileloc'
  ]
  for (const name of names) {
    const state = await download(name)
    assert.equal(state.revealOnly, true, name)
    assert.equal(await downloads.act(state.id, 'open'), restrictedMessage, name)
    assert.equal(await downloads.act(state.id, 'show'), null, name)
  }
  assert.deepEqual(opened, [])
  assert.deepEqual(
    shown,
    names.map((name) => join(directory, name))
  )
})

test('同名另存后使用最终文件的扩展名限制打开', async (t) => {
  const { directory, downloads, download, opened, shown } = await fixture(t)
  const original = join(directory, 'test.SH')
  await writeFile(original, 'original')
  const state = await download('test.SH')
  assert.equal(state.name, 'test (1).SH')
  assert.equal(state.revealOnly, true)
  assert.equal(await downloads.act(state.id, 'open'), restrictedMessage)
  assert.equal(await downloads.act(state.id, 'show'), null)
  assert.equal(await readFile(original, 'utf8'), 'original')
  assert.deepEqual(opened, [])
  assert.deepEqual(shown, [join(directory, 'test (1).SH')])
})

test('普通文本可以打开，应用和安装包目录仅可定位', async (t) => {
  const { directory, downloads, download, opened, shown } = await fixture(t)
  const text = await download('test.txt')
  assert.equal(text.revealOnly, false)
  assert.equal(await downloads.act(text.id, 'open'), null)
  assert.deepEqual(opened, [join(directory, text.name)])

  for (const name of ['example.APP', 'installer.pkg']) {
    const archive = await download(name)
    const path = join(directory, archive.name)
    await rm(path)
    await mkdir(path)
    assert.equal(await downloads.act(archive.id, 'open'), restrictedMessage)
    assert.equal(await downloads.act(archive.id, 'show'), null)
  }
  assert.deepEqual(opened, [join(directory, text.name)])
  assert.deepEqual(shown, [join(directory, 'example.APP'), join(directory, 'installer.pkg')])
})

test('执行位在下载结束时和打开前均检查', { skip: process.platform === 'win32' }, async (t) => {
  const { directory, downloads, download, opened } = await fixture(t)
  const executable = await download('executable.txt', 0o645)
  assert.equal(executable.revealOnly, true)
  assert.equal(await downloads.act(executable.id, 'open'), restrictedMessage)

  const changed = await download('changed.txt')
  assert.equal(changed.revealOnly, false)
  await chmod(join(directory, changed.name), 0o744)
  assert.equal(await downloads.act(changed.id, 'open'), restrictedMessage)
  assert.deepEqual(opened, [])
})
