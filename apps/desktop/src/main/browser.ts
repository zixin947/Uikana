import { randomUUID } from 'node:crypto'
import type {
  BrowserWindow,
  DownloadItem,
  IpcMain,
  IpcMainInvokeEvent,
  Rectangle,
  WebContentsView
} from 'electron'
import type {
  BrowserActionOut,
  BrowserShortcut,
  BrowserSnapshot,
  BrowserSurface,
  BrowserTab
} from '../preload/browserTypes'
import type { BrowserDownloads } from './browserDownloads'

export const browserStateChannel = 'browser:state-changed'
export const browserShortcutChannel = 'browser:shortcut'
const MAX_TABS = 32

// 这两个端口承载应用私有 API；网页会话禁止请求，避免空 Origin 等路径绕过 CORS。
export function isApplicationServiceUrl(value: string): boolean {
  try {
    return ['8000', '8001'].includes(new URL(value).port)
  } catch {
    return false
  }
}

// 地址输入补全与导航校验分开：网页重定向绝不能被当作用户输入补全。
export function safeBrowserUrl(value: unknown, complete = false): string | null {
  if (typeof value !== 'string' || value.length > 8192) return null
  let input = value.trim()
  if (
    !input ||
    [...input].some((character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127)
  )
    return null
  if (complete && !/^[a-z][a-z0-9+.-]*:/i.test(input)) {
    const local = /^(localhost|127(?:\.\d{1,3}){3}|\[::1\])(?=[:/]|$)/i.test(input)
    input = `${local ? 'http' : 'https'}://${input}`
  } else if (complete && /^(localhost|127(?:\.\d{1,3}){3}|\[::1\]):\d+(?:\/|$)/i.test(input)) {
    input = `http://${input}`
  } else if (complete && /^[^/?#:]+(?:\.[^/?#:]+)+:\d+(?:[/?#]|$)/.test(input)) {
    input = `https://${input}`
  }
  try {
    const url = new URL(input)
    if (
      !['http:', 'https:'].includes(url.protocol) ||
      !url.hostname ||
      url.username ||
      url.password
    ) {
      return null
    }
    return url.href
  } catch {
    return null
  }
}

export function isTrustedBrowserOwner(actual: string, expected: string): boolean {
  try {
    const current = new URL(actual)
    const target = new URL(expected)
    return (
      current.protocol === target.protocol &&
      current.host === target.host &&
      current.pathname === target.pathname
    )
  } catch {
    return false
  }
}

export function browserBounds(
  bounds: BrowserSurface['bounds'],
  zoom: number,
  size: number[]
): Rectangle | null {
  if (!bounds || !Number.isFinite(zoom) || zoom <= 0) return null
  if (![bounds.x, bounds.y, bounds.width, bounds.height].every(Number.isFinite)) return null
  if (bounds.width <= 0 || bounds.height <= 0) return null
  const x = Math.max(0, Math.ceil(bounds.x * zoom))
  const y = Math.max(0, Math.ceil(bounds.y * zoom))
  const right = Math.min(size[0], Math.floor((bounds.x + bounds.width) * zoom))
  const bottom = Math.min(size[1], Math.floor((bounds.y + bounds.height) * zoom))
  return right > x && bottom > y ? { x, y, width: right - x, height: bottom - y } : null
}

interface HostedTab {
  data: BrowserTab
  view: WebContentsView
  navigation: number
  deferredUrl?: string
  findRequest?: number
}

interface BrowserHostOptions {
  owner: BrowserWindow
  trustedUrl: string
  createView: () => WebContentsView
  openExternal: (url: string) => Promise<void>
  showContextMenu?: (items: Electron.MenuItemConstructorOptions[]) => void
  copyText?: (value: string) => void
  downloads?: BrowserDownloads
}

export class BrowserHost {
  readonly owner: BrowserWindow
  private readonly options: BrowserHostOptions
  private tabs = new Map<string, HostedTab>()
  private activeTabId: string | null = null
  private revision = 0
  private epoch = 0
  private surfaceSequence = -1
  private surface: Rectangle | null = null
  private disposed = false

  constructor(options: BrowserHostOptions) {
    this.options = options
    this.owner = options.owner
    this.owner.on('resize', this.invalidateSurface)
    this.owner.on('closed', this.dispose)
    this.owner.webContents.on('render-process-gone', this.resetRenderer)
    this.owner.webContents.on('did-start-navigation', (_event, _url, inPlace, mainFrame) => {
      if (mainFrame && !inPlace) this.resetRenderer()
    })
    this.owner.webContents.on('zoom-changed', this.invalidateSurface)
    this.owner.webContents.on('will-navigate', (event, url) => {
      if (!isTrustedBrowserOwner(url, options.trustedUrl)) event.preventDefault()
    })
    this.owner.webContents.on('will-redirect', (event, url) => {
      if (!isTrustedBrowserOwner(url, options.trustedUrl)) event.preventDefault()
    })
  }

  owns(event: IpcMainInvokeEvent): boolean {
    return (
      !this.disposed &&
      event.sender === this.owner.webContents &&
      event.senderFrame === this.owner.webContents.mainFrame &&
      isTrustedBrowserOwner(event.senderFrame?.url ?? '', this.options.trustedUrl)
    )
  }

  snapshot(): BrowserSnapshot {
    return {
      revision: this.revision,
      epoch: this.epoch,
      tabs: [...this.tabs.values()].map(({ data, view }) => ({
        ...data,
        canGoBack:
          !view.webContents.isDestroyed() && view.webContents.navigationHistory.canGoBack(),
        canGoForward:
          !view.webContents.isDestroyed() && view.webContents.navigationHistory.canGoForward()
      })),
      activeTabId: this.activeTabId,
      downloads: this.options.downloads?.list() ?? []
    }
  }

  private result(error: string | null = null): BrowserActionOut {
    return { ok: !error, error, state: this.snapshot() }
  }

  private publish(): void {
    if (this.disposed) return
    this.revision += 1
    if (!this.owner.isDestroyed() && !this.owner.webContents.isDestroyed()) {
      this.owner.webContents.send(browserStateChannel, this.snapshot())
    }
  }

  private present(): void {
    for (const [id, tab] of this.tabs) {
      const visible = Boolean(
        this.surface &&
        id === this.activeTabId &&
        tab.data.url &&
        !tab.data.error &&
        !tab.deferredUrl
      )
      if (visible && this.surface) tab.view.setBounds(this.surface)
      tab.view.setVisible(visible)
    }
    const active = this.activeTabId ? this.tabs.get(this.activeTabId) : undefined
    if (this.surface && active?.deferredUrl) this.navigate(active.data.id, active.deferredUrl)
  }

  private invalidateSurface = (): void => {
    this.epoch += 1
    this.surfaceSequence = -1
    this.surface = null
    this.present()
    this.publish()
  }

  private resetRenderer = (): void => {
    this.invalidateSurface()
  }

  setSurface(value: BrowserSurface): BrowserActionOut {
    if (
      !value ||
      value.epoch !== this.epoch ||
      !Number.isSafeInteger(value.sequence) ||
      value.sequence <= this.surfaceSequence ||
      typeof value.visible !== 'boolean'
    ) {
      return this.result('浏览区域已失效，请重新同步。')
    }
    this.surfaceSequence = value.sequence
    this.surface = value.visible
      ? browserBounds(
          value.bounds,
          this.owner.webContents.getZoomFactor(),
          this.owner.getContentSize()
        )
      : null
    this.present()
    return this.result(value.visible && !this.surface ? '浏览区域尺寸无效。' : null)
  }

  createTab(input?: string): BrowserActionOut {
    if (this.tabs.size >= MAX_TABS) return this.result('最多同时打开 32 个标签，请先关闭部分标签。')
    const url = input ? safeBrowserUrl(input, true) : ''
    if (url === null) return this.result('请输入有效的 HTTP 或 HTTPS 网页地址。')
    if (isApplicationServiceUrl(url))
      return this.result('此地址使用应用保留的服务端口，请改用独立端口。')
    const tab = this.addTab()
    this.activeTabId = tab.data.id
    this.present()
    this.publish()
    return url ? this.navigate(tab.data.id, url) : this.result()
  }

  private addTab(title = '新标签页', url = '', zoom = 1): HostedTab {
    const view = this.options.createView()
    const tab: HostedTab = {
      data: {
        id: randomUUID(),
        title,
        url,
        loading: false,
        canGoBack: false,
        canGoForward: false,
        error: null,
        notice: null,
        zoom,
        find: null
      },
      view,
      navigation: 0,
      deferredUrl: url || undefined
    }
    view.setVisible(false)
    this.owner.contentView.addChildView(view)
    this.tabs.set(tab.data.id, tab)
    this.bindTab(tab)
    return tab
  }

  restoreTabs(entries: unknown, selected: number): BrowserActionOut {
    if (this.tabs.size || !Array.isArray(entries) || entries.length > MAX_TABS) return this.result()
    let active: string | null = null
    for (const [index, entry] of entries.entries()) {
      if (!entry || typeof entry !== 'object') continue
      const url = safeBrowserUrl(entry.url)
      if (entry.url !== '' && (!url || isApplicationServiceUrl(url))) continue
      const title = typeof entry.title === 'string' ? entry.title.slice(0, 300) : '新标签页'
      const factor = typeof entry.zoom === 'number' ? entry.zoom : 1
      const tab = this.addTab(
        title,
        url ?? '',
        Number.isFinite(factor) ? this.clampZoom(factor) : 1
      )
      if (index === selected) active = tab.data.id
    }
    this.activeTabId = active ?? this.tabs.keys().next().value ?? null
    this.publish()
    return this.result()
  }

  selectTab(id: string): BrowserActionOut {
    if (!this.tabs.has(id)) return this.result('该标签已关闭。')
    this.activeTabId = id
    this.present()
    this.publish()
    return this.result()
  }

  closeTab(id: string): BrowserActionOut {
    const tab = this.tabs.get(id)
    if (!tab) return this.result('该标签已关闭。')
    const ids = [...this.tabs.keys()]
    const index = ids.indexOf(id)
    this.tabs.delete(id)
    tab.navigation += 1
    this.owner.contentView.removeChildView(tab.view)
    if (!tab.view.webContents.isDestroyed())
      tab.view.webContents.close({ waitForBeforeUnload: false })
    if (this.activeTabId === id) this.activeTabId = ids[index + 1] ?? ids[index - 1] ?? null
    this.present()
    this.publish()
    return this.result()
  }

  navigate(id: string, input: string): BrowserActionOut {
    const tab = this.tabs.get(id)
    if (!tab) return this.result('该标签已关闭。')
    const url = safeBrowserUrl(input, true)
    if (!url) return this.result('请输入有效的 HTTP 或 HTTPS 网页地址。')
    if (isApplicationServiceUrl(url))
      return this.result('此地址使用应用保留的服务端口，请改用独立端口。')
    tab.data.url = url
    tab.deferredUrl = undefined
    this.clearFind(tab)
    tab.data.error = null
    tab.data.notice = null
    tab.data.loading = true
    const navigation = ++tab.navigation
    this.present()
    this.publish()
    void tab.view.webContents.loadURL(url).catch((error: unknown) => {
      if (
        !this.tabs.has(id) ||
        tab.navigation !== navigation ||
        (error as { code?: string }).code === 'ERR_ABORTED'
      )
        return
      this.fail(tab, '网页加载失败，请检查网络或重新加载。')
    })
    return this.result()
  }

  command(id: string, action: 'back' | 'forward' | 'reload' | 'stop'): BrowserActionOut {
    const tab = this.tabs.get(id)
    if (!tab || tab.view.webContents.isDestroyed()) return this.result('该标签已关闭。')
    const contents = tab.view.webContents
    if (action === 'stop') {
      tab.navigation += 1
      contents.stop()
      tab.data.loading = false
    } else if (action === 'reload') {
      if (!tab.data.url) return this.result()
      if (tab.deferredUrl) return this.navigate(id, tab.deferredUrl)
      tab.navigation += 1
      tab.data.error = null
      tab.data.notice = null
      tab.data.loading = true
      contents.reload()
    } else {
      tab.data.error = null
      if (action === 'back' && contents.navigationHistory.canGoBack())
        contents.navigationHistory.goBack()
      if (action === 'forward' && contents.navigationHistory.canGoForward())
        contents.navigationHistory.goForward()
    }
    this.present()
    this.publish()
    return this.result()
  }

  async openExternal(id: string): Promise<BrowserActionOut> {
    const url = safeBrowserUrl(this.tabs.get(id)?.data.url)
    if (!url) return this.result('当前标签没有可打开的网页地址。')
    try {
      await this.options.openExternal(url)
      return this.result()
    } catch {
      return this.result('无法打开系统浏览器，请稍后重试。')
    }
  }

  private clampZoom(value: number): number {
    return Math.min(3, Math.max(0.5, Math.round(value * 100) / 100))
  }

  setZoom(id: string, factor: number): BrowserActionOut {
    const tab = this.tabs.get(id)
    if (!tab || typeof factor !== 'number' || !Number.isFinite(factor))
      return this.result('网页缩放比例无效。')
    tab.data.zoom = this.clampZoom(factor)
    tab.view.webContents.setZoomFactor(tab.data.zoom)
    this.publish()
    return this.result()
  }

  private clearFind(tab: HostedTab): void {
    tab.findRequest = undefined
    tab.data.find = null
    tab.view.webContents.stopFindInPage('clearSelection')
  }

  find(id: string, query: string, direction: 'new' | 'next' | 'previous'): BrowserActionOut {
    const tab = this.tabs.get(id)
    if (
      !tab ||
      id !== this.activeTabId ||
      !tab.data.url ||
      typeof query !== 'string' ||
      query.length > 256 ||
      !['new', 'next', 'previous'].includes(direction)
    )
      return this.result('当前标签无法查找。')
    if (!query.trim()) this.clearFind(tab)
    else {
      if (direction === 'new') tab.data.find = null
      tab.findRequest = tab.view.webContents.findInPage(query, {
        forward: direction !== 'previous',
        findNext: direction === 'new'
      })
    }
    this.publish()
    return this.result()
  }

  reportUnsupported(contentsId: number, message: string): void {
    const tab = [...this.tabs.values()].find((item) => item.view.webContents.id === contentsId)
    if (tab) {
      tab.data.notice = message
      this.publish()
    }
  }

  acceptDownload(contentsId: number, item: DownloadItem): boolean {
    if (
      this.disposed ||
      ![...this.tabs.values()].some((tab) => tab.view.webContents.id === contentsId)
    )
      return false
    return this.options.downloads?.start(item, () => this.publish()) ?? false
  }

  async downloadAction(id: string, action: 'cancel' | 'open' | 'show'): Promise<BrowserActionOut> {
    if (typeof id !== 'string' || !this.options.downloads) return this.result('下载记录不存在。')
    return this.result(await this.options.downloads.act(id, action))
  }

  private fail(tab: HostedTab, message: string): void {
    tab.data.error = message
    tab.data.loading = false
    this.present()
    this.publish()
  }

  private bindTab(tab: HostedTab): void {
    const contents = tab.view.webContents
    const changed = (): void => {
      if (this.tabs.has(tab.data.id)) this.publish()
    }
    const navigated = (_event: unknown, url: string): void => {
      if (safeBrowserUrl(url)) {
        tab.data.url = url
        tab.data.error = null
        contents.setZoomFactor(tab.data.zoom ?? 1)
      }
      this.present()
      changed()
    }
    contents.on('did-navigate', navigated)
    contents.on('did-navigate-in-page', (_event, url, mainFrame) => {
      if (mainFrame) navigated(_event, url)
    })
    contents.on('page-title-updated', (_event, title) => {
      tab.data.title = title.trim().slice(0, 300) || '网页'
      changed()
    })
    contents.on('did-start-loading', () => {
      tab.data.loading = true
      changed()
    })
    contents.on('did-stop-loading', () => {
      tab.data.loading = false
      changed()
    })
    contents.on('did-fail-load', (_event, code, _description, _url, mainFrame) => {
      if (mainFrame && code !== -3)
        this.fail(
          tab,
          code === -105 ? '找不到这个网站，请检查地址。' : '网页加载失败，请检查网络或重新加载。'
        )
    })
    contents.on('render-process-gone', () => this.fail(tab, '网页进程已退出，请重新加载。'))
    contents.on('found-in-page', (_event, result) => {
      if (result.requestId !== tab.findRequest) return
      tab.data.find = { active: result.activeMatchOrdinal, total: result.matches }
      changed()
    })
    contents.on('zoom-changed', (_event, direction) => {
      this.setZoom(tab.data.id, (tab.data.zoom ?? 1) + (direction === 'in' ? 0.1 : -0.1))
    })
    const guard = (event: { preventDefault: () => void }, url: string): void => {
      if (!safeBrowserUrl(url) || isApplicationServiceUrl(url)) {
        event.preventDefault()
        this.fail(tab, '此链接使用不支持的协议或应用保留端口，已停止导航。')
      }
    }
    contents.on('will-navigate', guard)
    contents.on('will-redirect', guard)
    contents.on('will-frame-navigate', (event) => guard(event, event.url))
    contents.on('will-attach-webview', (event) => event.preventDefault())
    contents.setWindowOpenHandler(({ url }) => {
      if (safeBrowserUrl(url)) {
        const result = this.createTab(url)
        if (!result.ok) this.fail(tab, result.error ?? '无法新建标签。')
      } else this.fail(tab, '已阻止使用不支持协议的新窗口。')
      return { action: 'deny' }
    })
    const forwardShortcut = (value: BrowserShortcut): void => {
      this.owner.webContents.focus()
      this.owner.webContents.send(browserShortcutChannel, value)
    }
    contents.on('context-menu', (_event, params) => {
      const link = safeBrowserUrl(params.linkURL)
      const url = safeBrowserUrl(tab.data.url)
      const items: Electron.MenuItemConstructorOptions[] = [
        {
          label: '后退',
          enabled: contents.navigationHistory.canGoBack(),
          click: () => this.command(tab.data.id, 'back')
        },
        {
          label: '前进',
          enabled: contents.navigationHistory.canGoForward(),
          click: () => this.command(tab.data.id, 'forward')
        },
        { label: '刷新', click: () => this.command(tab.data.id, 'reload') },
        { type: 'separator' },
        { label: '在页内查找', click: () => forwardShortcut('find') },
        { label: '引用到对话', enabled: Boolean(url), click: () => forwardShortcut('reference') },
        { label: '添加书签', enabled: Boolean(url), click: () => forwardShortcut('bookmark') },
        {
          label: '复制网页地址',
          enabled: Boolean(url),
          click: () => url && this.options.copyText?.(url)
        }
      ]
      if (link && !isApplicationServiceUrl(link))
        items.push({ label: '在新标签中打开链接', click: () => this.createTab(link) })
      if (params.selectionText) items.push({ label: '复制选中文字', role: 'copy' })
      this.options.showContextMenu?.(items)
    })
    contents.on('before-input-event', (event, input) => {
      if (input.type !== 'keyDown' || input.isAutoRepeat || input.isComposing) return
      const key = input.key.toLowerCase()
      if (key === 'escape') {
        forwardShortcut('escape')
        return
      }
      if ((!input.meta && !input.control) || input.alt) return
      const shortcuts: Record<string, BrowserShortcut> = {
        l: 'address',
        f: 'find',
        k: 'palette',
        ',': 'settings',
        b: 'sidebar',
        j: 'terminal',
        n: 'new-chat'
      }
      if (shortcuts[key]) {
        event.preventDefault()
        if (!['l', 'f'].includes(key)) this.invalidateSurface()
        forwardShortcut(shortcuts[key])
      } else if (['+', '=', '-', '0'].includes(key)) {
        event.preventDefault()
        this.setZoom(
          tab.data.id,
          key === '0' ? 1 : (tab.data.zoom ?? 1) + (key === '-' ? -0.1 : 0.1)
        )
      } else if (['t', 'w', 'r'].includes(key)) {
        event.preventDefault()
        if (key === 't') {
          const result = this.createTab()
          if (result.ok) {
            this.owner.webContents.focus()
            this.owner.webContents.send(browserShortcutChannel, 'address')
          }
        }
        if (key === 'w') this.closeTab(tab.data.id)
        if (key === 'r') this.command(tab.data.id, 'reload')
      }
    })
  }

  dispose = (): void => {
    if (this.disposed) return
    this.disposed = true
    this.options.downloads?.dispose()
    for (const tab of this.tabs.values()) {
      if (!this.owner.isDestroyed()) this.owner.contentView.removeChildView(tab.view)
      if (!tab.view.webContents.isDestroyed())
        tab.view.webContents.close({ waitForBeforeUnload: false })
    }
    this.tabs.clear()
    this.activeTabId = null
    this.owner.removeListener('resize', this.invalidateSurface)
    // closed 事件内 BrowserWindow.webContents getter 已失效；原生对象销毁后无需解绑。
    if (!this.owner.isDestroyed()) {
      this.owner.webContents.removeListener('render-process-gone', this.resetRenderer)
      this.owner.webContents.removeListener('zoom-changed', this.invalidateSurface)
    }
  }
}

export function registerBrowserIpc(ipc: IpcMain, hosts: Map<number, BrowserHost>): void {
  const getHost = (event: IpcMainInvokeEvent): BrowserHost => {
    const host = hosts.get(event.sender.id)
    if (!host?.owns(event)) throw new Error('浏览器调用来源无效。')
    return host
  }
  ipc.handle('browser:get-state', (event) => getHost(event).snapshot())
  ipc.handle('browser:create-tab', (event, url?: string) => getHost(event).createTab(url))
  ipc.handle('browser:restore-tabs', (event, tabs: unknown, selected: number) =>
    getHost(event).restoreTabs(tabs, selected)
  )
  ipc.handle('browser:select-tab', (event, id: string) => getHost(event).selectTab(id))
  ipc.handle('browser:close-tab', (event, id: string) => getHost(event).closeTab(id))
  ipc.handle('browser:navigate', (event, id: string, url: string) =>
    getHost(event).navigate(id, url)
  )
  for (const action of ['back', 'forward', 'reload', 'stop'] as const) {
    ipc.handle(`browser:${action}`, (event, id: string) => getHost(event).command(id, action))
  }
  ipc.handle('browser:open-external', (event, id: string) => getHost(event).openExternal(id))
  for (const action of ['cancel', 'open', 'show'] as const) {
    ipc.handle(`browser:${action}-download`, (event, id: string) =>
      getHost(event).downloadAction(id, action)
    )
  }
  ipc.handle('browser:set-zoom', (event, id: string, factor: number) =>
    getHost(event).setZoom(id, factor)
  )
  ipc.handle(
    'browser:find',
    (event, id: string, query: string, direction: 'new' | 'next' | 'previous') =>
      getHost(event).find(id, query, direction)
  )
  ipc.handle('browser:set-surface', (event, surface: BrowserSurface) =>
    getHost(event).setSurface(surface)
  )
}
