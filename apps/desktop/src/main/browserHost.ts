import { clipboard, Menu, session, shell, WebContentsView } from 'electron'
import type { BrowserWindow } from 'electron'
import { BrowserHost, isApplicationServiceUrl } from './browser'

const hosts = new Set<BrowserHost>()
const configuredSessions = new WeakSet<Electron.Session>()

export function createBrowserHost(
  owner: BrowserWindow,
  trustedUrl: string,
  partition = 'persist:uikana-browser'
): BrowserHost {
  const browserSession = session.fromPartition(partition)
  if (!configuredSessions.has(browserSession)) {
    configuredSessions.add(browserSession)
    browserSession.webRequest.onBeforeRequest((details, callback) => {
      callback({ cancel: isApplicationServiceUrl(details.url) })
    })
    browserSession.setPermissionCheckHandler(() => false)
    browserSession.setPermissionRequestHandler((contents, _permission, callback) => {
      callback(false)
      for (const host of hosts)
        host.reportUnsupported(contents.id, '该网页请求的设备权限暂未开放，可在系统浏览器中继续。')
    })
    browserSession.on('will-download', (event, _item, contents) => {
      event.preventDefault()
      if (contents) {
        for (const host of hosts)
          host.reportUnsupported(contents.id, '内置浏览器暂未提供下载管理，请在系统浏览器中下载。')
      }
    })
  }
  const host = new BrowserHost({
    owner,
    trustedUrl,
    openExternal: (url) => shell.openExternal(url),
    copyText: (value) => clipboard.writeText(value),
    showContextMenu: (items) => Menu.buildFromTemplate(items).popup({ window: owner }),
    createView: () =>
      new WebContentsView({
        webPreferences: {
          session: browserSession,
          sandbox: true,
          contextIsolation: true,
          nodeIntegration: false,
          nodeIntegrationInSubFrames: false,
          webviewTag: false,
          webSecurity: true,
          allowRunningInsecureContent: false
        }
      })
  })
  hosts.add(host)
  owner.once('closed', () => hosts.delete(host))
  return host
}
