import { app, clipboard, Menu, session, shell, WebContentsView } from 'electron'
import type { BrowserWindow } from 'electron'
import { BrowserHost, isApplicationServiceUrl } from './browser'
import { BrowserDownloads } from './browserDownloads'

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
    browserSession.on('will-download', (event, item, contents) => {
      if (contents && [...hosts].some((host) => host.acceptDownload(contents.id, item))) return
      event.preventDefault()
      if (contents) {
        for (const host of hosts)
          host.reportUnsupported(contents.id, '无法保存下载，请检查系统下载目录。')
      }
    })
  }
  const host = new BrowserHost({
    owner,
    trustedUrl,
    downloads: new BrowserDownloads({
      directory: () => app.getPath('downloads'),
      open: (path) => shell.openPath(path),
      show: (path) => shell.showItemInFolder(path)
    }),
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
