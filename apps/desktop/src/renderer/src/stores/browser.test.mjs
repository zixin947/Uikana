/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createPinia, setActivePinia } from 'pinia'
import { useBrowserStore } from './browser.ts'

function snapshot(revision, epoch = 1) {
  return {
    revision,
    epoch,
    activeTabId: 'a',
    downloads: [],
    tabs: [
      {
        id: 'a',
        title: `页面 ${revision}`,
        url: 'https://example.com',
        loading: false,
        error: null,
        canGoBack: false,
        canGoForward: false
      }
    ]
  }
}
function fixture() {
  let listener
  let shortcutListener
  let removed = 0
  const surfaces = []
  const api = {
    getState: async () => snapshot(1),
    onStateChanged: (value) => {
      listener = value
      return () => {
        removed++
      }
    },
    onShortcut: (value) => {
      shortcutListener = value
      return () => {
        removed++
      }
    },
    setSurface: async (value) => {
      surfaces.push(value)
      return { ok: true, state: snapshot(1), error: null }
    },
    createTab: async () => ({ ok: true, state: snapshot(2), error: null })
  }
  globalThis.window = { api: { browser: api } }
  setActivePinia(createPinia())
  const store = useBrowserStore()
  return {
    store,
    api,
    surfaces,
    emit: (value) => listener(value),
    key: (value) => shortcutListener(value),
    removed: () => removed
  }
}

test('真实 Pinia 拒绝迟到快照，初始化先订阅再获取', async () => {
  const f = fixture()
  f.api.getState = async () => {
    f.emit(snapshot(5))
    return snapshot(1)
  }
  await f.store.initialize()
  assert.equal(f.store.state.revision, 5)
  await f.store.createTab()
  assert.equal(f.store.state.revision, 5)
  f.key('address')
  assert.equal(f.store.shortcut.kind, 'address')
  f.store.dispose()
  f.emit(snapshot(9))
  assert.equal(f.store.state.revision, 5)
  assert.equal(f.removed(), 2)
})

test('布局同步带单调序号、隐藏与新 epoch，重复几何不会刷 IPC', async () => {
  const { store, surfaces, emit } = fixture()
  await store.initialize()
  const rect = { x: 10, y: 30, width: 500, height: 400 }
  await store.setSurface(true, rect)
  await store.setSurface(true, rect)
  await store.setSurface(false)
  assert.equal(surfaces.length, 2)
  assert.deepEqual(
    surfaces.map((value) => [value.sequence, value.visible]),
    [
      [1, true],
      [2, false]
    ]
  )
  emit(snapshot(3, 2))
  await store.setSurface(true, rect)
  assert.equal(surfaces[2].epoch, 2)
  assert.equal(surfaces[2].sequence, 1)
  store.dispose()
})

test('组件销毁期间返回的操作不能覆盖新状态', async () => {
  const { store, api } = fixture()
  await store.initialize()
  let resolve
  api.createTab = () =>
    new Promise((done) => {
      resolve = done
    })
  const pending = store.createTab()
  store.dispose()
  resolve({ ok: false, state: snapshot(100), error: '迟到错误' })
  await pending
  assert.equal(store.state.revision, 1)
  assert.equal(store.error, null)
})

test('缺少桌面宿主明确提示，不伪造网页或成功', async () => {
  globalThis.window = {}
  setActivePinia(createPinia())
  const store = useBrowserStore()
  await store.initialize()
  assert.equal(store.available, false)
  assert.equal(store.ready, false)
  assert.equal(store.state.tabs.length, 0)
  assert.match(store.error, /桌面应用/)
})

test('宿主暂时失败可重新连接，并清理前一次订阅', async () => {
  const { store, api, removed } = fixture()
  api.getState = async () => {
    throw new Error('连接暂不可用')
  }
  await store.initialize()
  assert.equal(store.ready, false)
  api.getState = async () => snapshot(3)
  await store.initialize()
  assert.equal(store.ready, true)
  assert.equal(store.error, null)
  assert.equal(removed(), 2)
  store.dispose()
})
