/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { test } from 'node:test'
import {
  BrowserHost,
  browserBounds,
  isApplicationServiceUrl,
  registerBrowserIpc,
  safeBrowserUrl
} from './browser.ts'

let nextId = 1
class Contents extends EventEmitter {
  id = nextId++
  mainFrame = { url: 'http://localhost:5180/' }
  destroyed = false
  messages = []
  urls = []
  index = -1
  navigationHistory = {
    canGoBack: () => this.index > 0,
    canGoForward: () => this.index < this.urls.length - 1,
    goBack: () => {
      this.index--
      this.emit('did-navigate', {}, this.urls[this.index])
    },
    goForward: () => {
      this.index++
      this.emit('did-navigate', {}, this.urls[this.index])
    }
  }
  isDestroyed = () => this.destroyed
  zoomFactor = 1
  getZoomFactor = () => this.zoomFactor
  setZoomFactor = (value) => {
    this.zoomFactor = value
  }
  stopFindInPage = () => {}
  send = (name, payload) => this.messages.push({ name, payload })
  focus = () => {}
  stop = () => this.emit('did-stop-loading')
  reload = () => {
    this.emit('did-start-loading')
    this.emit('did-stop-loading')
  }
  close = () => {
    this.destroyed = true
  }
  setWindowOpenHandler = (handler) => {
    this.openHandler = handler
  }
  loadURL = async (url) => {
    this.urls = this.urls.slice(0, this.index + 1)
    this.urls.push(url)
    this.index++
    this.emit('did-start-loading')
    this.emit('did-navigate', {}, url)
    this.emit('did-stop-loading')
  }
}

function fixture() {
  const views = []
  const external = []
  const owner = new EventEmitter()
  owner.webContents = new Contents()
  owner.contentView = {
    addChildView: (view) => views.push(view),
    removeChildView: (view) => {
      views.splice(views.indexOf(view), 1)
    }
  }
  owner.isDestroyed = () => false
  owner.getContentSize = () => [900, 670]
  const host = new BrowserHost({
    owner,
    trustedUrl: 'http://localhost:5180/',
    createView: () => ({
      webContents: new Contents(),
      setVisible(visible) {
        this.visible = visible
      },
      setBounds(bounds) {
        this.bounds = bounds
      }
    }),
    openExternal: async (url) => {
      external.push(url)
    }
  })
  return { owner, host, views, external }
}

test('地址补全仅允许 HTTP/HTTPS，拒绝凭据和本机协议', () => {
  assert.equal(safeBrowserUrl('example.com/a', true), 'https://example.com/a')
  assert.equal(safeBrowserUrl('example.com:8443/a', true), 'https://example.com:8443/a')
  assert.equal(safeBrowserUrl('localhost:9123/a', true), 'http://localhost:9123/a')
  assert.equal(safeBrowserUrl('127.0.0.1:9123/a', true), 'http://127.0.0.1:9123/a')
  assert.equal(safeBrowserUrl('[::1]:9123/a', true), 'http://[::1]:9123/a')
  for (const input of [
    'javascript:alert(1)',
    'data:text/html,x',
    'file:///tmp/x',
    'https://user:pass@example.com',
    'https://exa\nmple.com',
    {},
    'about:blank'
  ]) {
    assert.equal(safeBrowserUrl(input, true), null)
  }
  assert.equal(safeBrowserUrl('example.com'), null)
})

test('区域按缩放与内容边界裁剪，拒绝畸形坐标', () => {
  assert.deepEqual(browserBounds({ x: -2, y: 40, width: 500, height: 800 }, 1.5, [900, 670]), {
    x: 0,
    y: 60,
    width: 747,
    height: 610
  })
  assert.equal(browserBounds({ x: 0, y: 0, width: Infinity, height: 10 }, 1, [900, 670]), null)
  assert.equal(browserBounds({ x: 1000, y: 0, width: 50, height: 10 }, 1, [900, 670]), null)
})

test('应用服务端口不能通过 URL 别名或网页导航访问', () => {
  const { host } = fixture()
  for (const url of [
    'http://localhost:8000/api/v1/settings',
    'http://127.1:8001/',
    'http://2130706433:8000/',
    'http://[::1]:8000/',
    'http://alias.example:8000/'
  ]) {
    assert.equal(isApplicationServiceUrl(url), true)
    assert.equal(host.createTab(url).ok, false)
  }
  assert.equal(host.snapshot().tabs.length, 0)
  host.dispose()
})

test('多标签、导航历史、切换、外部打开与关闭清理', async () => {
  const { host, views, external } = fixture()
  host.createTab('https://example.com/one')
  const first = host.snapshot().activeTabId
  host.setSurface({
    epoch: 0,
    sequence: 1,
    visible: true,
    bounds: { x: 100, y: 100, width: 700, height: 500 }
  })
  assert.equal(views[0].visible, true)
  host.navigate(first, 'https://example.com/two')
  assert.equal(host.snapshot().tabs[0].canGoBack, true)
  host.command(first, 'back')
  assert.equal(host.snapshot().tabs[0].url, 'https://example.com/one')
  host.command(first, 'forward')
  host.createTab('https://other.test')
  assert.equal(views[0].visible, false)
  assert.equal(views[1].visible, true)
  host.selectTab(first)
  await host.openExternal(first)
  assert.deepEqual(external, ['https://example.com/two'])
  const firstContents = views[0].webContents
  host.closeTab(first)
  assert.equal(firstContents.destroyed, true)
  assert.equal(views.length, 1)
  const remainingContents = views[0].webContents
  host.dispose()
  assert.equal(remainingContents.destroyed, true)
  assert.equal(views.length, 0)
})

test('迟到区域不能覆盖隐藏，窗口尺寸变化使旧 epoch 失效', () => {
  const { host, views, owner } = fixture()
  host.createTab('https://example.com')
  const surface = {
    epoch: 0,
    sequence: 1,
    visible: true,
    bounds: { x: 20, y: 30, width: 500, height: 400 }
  }
  host.setSurface(surface)
  host.setSurface({ ...surface, sequence: 3, visible: false })
  assert.equal(host.setSurface({ ...surface, sequence: 2 }).ok, false)
  assert.equal(views[0].visible, false)
  owner.emit('resize')
  assert.equal(host.setSurface({ ...surface, sequence: 4 }).ok, false)
  assert.equal(views[0].visible, false)
  host.setSurface({ ...surface, epoch: host.snapshot().epoch, sequence: 1 })
  assert.equal(views[0].visible, true)
  owner.webContents.emit('did-start-navigation', {}, 'http://localhost:5180/', false, true)
  assert.equal(views[0].visible, false)
  host.dispose()
})

test('重定向和弹窗拒绝危险协议，安全弹窗进入受管标签', () => {
  const { host, views } = fixture()
  host.createTab('https://example.com')
  let blocked = 0
  views[0].webContents.emit(
    'will-redirect',
    { preventDefault: () => blocked++ },
    'file:///etc/passwd'
  )
  assert.equal(blocked, 1)
  assert.match(host.snapshot().tabs[0].error, /不支持/)
  assert.deepEqual(views[0].webContents.openHandler({ url: 'https://example.org' }), {
    action: 'deny'
  })
  assert.equal(host.snapshot().tabs.length, 2)
  views[0].webContents.openHandler({ url: 'javascript:alert(1)' })
  assert.equal(host.snapshot().tabs.length, 2)
  host.dispose()
})

test('IPC 只接受绑定窗口的可信顶层页面', () => {
  const { host, owner } = fixture()
  const handlers = new Map()
  registerBrowserIpc(
    { handle: (channel, handler) => handlers.set(channel, handler) },
    new Map([[owner.webContents.id, host]])
  )
  const event = { sender: owner.webContents, senderFrame: owner.webContents.mainFrame }
  assert.equal(handlers.get('browser:get-state')(event).tabs.length, 0)
  for (const bad of [
    { sender: new Contents(), senderFrame: event.senderFrame },
    { sender: event.sender, senderFrame: { url: event.senderFrame.url } }
  ])
    assert.throws(() => handlers.get('browser:create-tab')(bad), /来源无效/)
  owner.webContents.mainFrame.url = 'https://attacker.test/'
  assert.throws(() => handlers.get('browser:get-state')(event), /来源无效/)
  host.dispose()
})

test('网页快捷键让位于应用，停止与网页失败可恢复', () => {
  const { host, views, owner } = fixture()
  host.createTab('https://example.com')
  const tab = host.snapshot().activeTabId
  let prevented = false
  views[0].webContents.emit(
    'before-input-event',
    {
      preventDefault: () => {
        prevented = true
      }
    },
    { type: 'keyDown', key: 'k', control: true }
  )
  assert.equal(prevented, true)
  assert.equal(owner.webContents.messages.at(-1).payload, 'palette')
  views[0].webContents.emit('did-fail-load', {}, -105, 'network', 'https://example.com', true)
  assert.match(host.snapshot().tabs[0].error, /找不到/)
  host.command(tab, 'reload')
  assert.equal(host.snapshot().tabs[0].error, null)
  host.command(tab, 'stop')
  assert.equal(host.snapshot().tabs[0].loading, false)
  host.dispose()
})

test('窗口 closed 后 webContents getter 失效，仍清理全部网页且可重复 dispose', () => {
  const { host, owner, views } = fixture()
  host.createTab('https://example.com')
  const contents = views[0].webContents
  owner.isDestroyed = () => true
  Object.defineProperty(owner, 'webContents', {
    get() {
      throw new Error('Object has been destroyed')
    }
  })
  assert.doesNotThrow(() => owner.emit('closed'))
  assert.equal(contents.isDestroyed(), true)
  assert.doesNotThrow(() => host.dispose())
})
