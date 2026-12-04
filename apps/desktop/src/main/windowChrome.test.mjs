/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { test } from 'node:test'
import {
  WindowChromeController,
  registerWindowChromeIpc,
  windowChromeOptions
} from './windowChrome.ts'

function fixture() {
  const owner = new EventEmitter()
  const theme = new EventEmitter()
  theme.themeSource = 'dark'
  theme.systemDark = false
  Object.defineProperty(theme, 'shouldUseDarkColors', {
    get() {
      return this.themeSource === 'dark' || (this.themeSource === 'system' && this.systemDark)
    }
  })
  const sent = []
  owner.fullScreen = false
  owner.isDestroyed = () => false
  owner.isFullScreen = () => owner.fullScreen
  owner.setBackgroundColor = (color) => {
    owner.background = color
  }
  owner.webContents = {
    id: 1,
    mainFrame: { url: 'file:///app/index.html' },
    isDestroyed: () => false,
    send: (channel, state) => sent.push({ channel, state })
  }
  const controller = new WindowChromeController({
    owner,
    trustedUrl: 'file:///app/index.html',
    nativeTheme: theme,
    platform: 'darwin'
  })
  return { owner, theme, sent, controller }
}

test('macOS 使用原生内嵌交通灯，其他平台保留原生标题栏', () => {
  assert.deepEqual(windowChromeOptions('darwin'), {
    backgroundColor: '#101010',
    titleBarStyle: 'hiddenInset',
    trafficLightPosition: { x: 16, y: 16 }
  })
  for (const platform of ['win32', 'linux']) {
    assert.deepEqual(windowChromeOptions(platform, false), { backgroundColor: '#fafafa' })
  }
})

test('深浅和系统主题改变原生背景，系统变化继续广播', () => {
  const { owner, theme, sent, controller } = fixture()
  assert.equal(owner.background, '#101010')
  assert.equal(controller.setTheme('light').theme, 'light')
  assert.equal(owner.background, '#fafafa')
  controller.setTheme('system')
  assert.equal(theme.themeSource, 'system')
  theme.systemDark = true
  theme.emit('updated')
  assert.equal(owner.background, '#101010')
  assert.equal(sent.at(-1).state.theme, 'dark')
  assert.throws(() => controller.setTheme('bad'), /主题无效/)
  controller.dispose()
})

test('全屏切换有单调快照，关闭窗口释放系统主题监听', () => {
  const { owner, theme, sent, controller } = fixture()
  owner.fullScreen = true
  owner.emit('enter-full-screen')
  const first = sent.at(-1).state
  owner.fullScreen = false
  owner.emit('leave-full-screen')
  assert.equal(first.fullScreen, true)
  assert.equal(sent.at(-1).state.fullScreen, false)
  assert.ok(sent.at(-1).state.revision > first.revision)
  owner.emit('closed')
  assert.equal(theme.listenerCount('updated'), 0)
  assert.doesNotThrow(() => controller.dispose())
})

test('窗口 IPC 拒绝其他页面、子 frame 和未知发送者', () => {
  const { owner, controller } = fixture()
  const handlers = new Map()
  registerWindowChromeIpc(
    { handle: (name, handler) => handlers.set(name, handler) },
    new Map([[1, controller]])
  )
  const event = { sender: owner.webContents, senderFrame: owner.webContents.mainFrame }
  assert.equal(handlers.get('window:set-theme')(event, 'light').theme, 'light')
  assert.throws(
    () =>
      handlers.get('window:get-chrome-state')({
        ...event,
        senderFrame: { url: event.senderFrame.url }
      }),
    /来源无效/
  )
  assert.throws(
    () => handlers.get('window:get-chrome-state')({ ...event, sender: { id: 99 } }),
    /来源无效/
  )
  owner.webContents.mainFrame.url = 'https://untrusted.example/'
  assert.throws(() => handlers.get('window:set-theme')(event, 'dark'), /来源无效/)
  controller.dispose()
})
