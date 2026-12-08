import { app, shell, BrowserWindow, ipcMain, nativeTheme } from 'electron'
import { join } from 'path'
import { pathToFileURL } from 'node:url'
import { randomBytes } from 'node:crypto'
import { electronApp, optimizer, is } from '@electron-toolkit/utils'
import { registerFileContextIpc } from './fileContext'
import { registerKnowledgeIpc } from './knowledge'
import { registerServicesIpc, serviceStatusChannel, ServiceSupervisor } from './services'
import { AppUpdaterController, updaterStatusChannel } from './updater'
import { registerWorkspaceIpc } from './workspace'
import { registerVaultIpc } from './vault'
import { registerTerminalIpc } from './terminal'
import { registerOrganizerIpc } from './organizer'
import { registerDesktopFeatures } from './desktopFeatures'
import { startNotices } from './notices'
import icon from '../../resources/icon.png?asset'
import { registerBrowserIpc, type BrowserHost } from './browser'
import { createBrowserHost } from './browserHost'
import { startSystemProxyResolver, type SystemProxyResolver } from './systemProxyResolver'
import {
  WindowChromeController,
  registerWindowChromeIpc,
  windowChromeOptions
} from './windowChrome'

const APP_ID = 'com.uikana.desktop'
const vaultHostToken = randomBytes(32).toString('hex')
const organizerHostToken = randomBytes(32).toString('hex')

// 开发环境下使用临时目录绕过 macOS TCC 保护
if (!app.isPackaged) {
  const tempDir = app.getPath('temp')
  app.setPath('userData', join(tempDir, 'uikana-desktop-dev'))
  app.setPath('logs', join(tempDir, 'uikana-desktop-dev-logs'))
}

const hasSingleInstanceLock = app.requestSingleInstanceLock()
let supervisor: ServiceSupervisor | null = null
let proxyResolver: SystemProxyResolver | undefined
let shutdownComplete = false
let releaseDesktopFeatures: (() => void) | undefined
const browserHosts = new Map<number, BrowserHost>()
const windowChromeControllers = new Map<number, WindowChromeController>()

if (!hasSingleInstanceLock) {
  app.quit()
}

// 开发启动器通过进程信号停止桌面端时，仍走 Electron 的 before-quit，
// 确保由当前应用托管的两个本地服务先被完整关闭。
const requestGracefulShutdown = (): void => {
  if (!shutdownComplete) app.quit()
}

process.once('SIGTERM', requestGracefulShutdown)
process.once('SIGINT', requestGracefulShutdown)

// 只允许在系统浏览器中打开常规网页，避免不受信任内容触发本机自定义协议。
function isAllowedExternalUrl(url: string): boolean {
  try {
    const protocol = new URL(url).protocol

    return protocol === 'https:' || protocol === 'http:'
  } catch {
    return false
  }
}

function createWindow(): BrowserWindow {
  // Create the browser window.
  const mainWindow = new BrowserWindow({
    width: 900,
    height: 670,
    show: false,
    autoHideMenuBar: true,
    ...windowChromeOptions(process.platform, nativeTheme.shouldUseDarkColors),
    ...(process.platform === 'linux' ? { icon } : {}),
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: false
    }
  })

  mainWindow.on('ready-to-show', () => {
    mainWindow.show()
  })

  mainWindow.webContents.setWindowOpenHandler((details) => {
    if (isAllowedExternalUrl(details.url)) {
      void shell.openExternal(details.url)
    }

    return { action: 'deny' }
  })

  const rendererFile = join(__dirname, '../renderer/index.html')
  const rendererUrl =
    is.dev && process.env['ELECTRON_RENDERER_URL']
      ? process.env['ELECTRON_RENDERER_URL']
      : pathToFileURL(rendererFile).href
  const contentsId = mainWindow.webContents.id
  windowChromeControllers.set(
    contentsId,
    new WindowChromeController({
      owner: mainWindow,
      trustedUrl: rendererUrl,
      nativeTheme,
      platform: process.platform
    })
  )
  browserHosts.set(contentsId, createBrowserHost(mainWindow, rendererUrl))
  mainWindow.once('closed', () => {
    browserHosts.delete(contentsId)
    windowChromeControllers.delete(contentsId)
  })

  // HMR for renderer base on electron-vite cli.
  // Load the remote URL for development or the local html file for production.
  if (is.dev && process.env['ELECTRON_RENDERER_URL']) {
    void mainWindow.loadURL(process.env['ELECTRON_RENDERER_URL'])
  } else {
    void mainWindow.loadFile(rendererFile)
  }

  return mainWindow
}

// This method will be called when Electron has finished
// initialization and is ready to create browser windows.
// Some APIs can only be used after this event occurs.
if (hasSingleInstanceLock) {
  app.on('second-instance', () => {
    const mainWindow = BrowserWindow.getAllWindows()[0]
    if (!mainWindow) return
    if (mainWindow.isMinimized()) mainWindow.restore()
    mainWindow.focus()
  })

  void app.whenReady().then(async () => {
    // 与 Renderer 默认深色保持一致，避免首次显示出现浅色原生条带。
    nativeTheme.themeSource = 'dark'
    electronApp.setAppUserModelId(APP_ID)

    app.on('browser-window-created', (_, window) => {
      optimizer.watchWindowShortcuts(window)
    })

    registerFileContextIpc()
    registerKnowledgeIpc()
    registerWorkspaceIpc()
    registerBrowserIpc(ipcMain, browserHosts)
    registerVaultIpc(
      ipcMain,
      app.getPath('appData'),
      vaultHostToken,
      (event) => browserHosts.get(event.sender.id)?.owns(event) ?? false
    )
    registerWindowChromeIpc(ipcMain, windowChromeControllers)
    const desktopFeatures = registerDesktopFeatures(ipcMain, {
      trusted: (event) => browserHosts.get(event.sender.id)?.owns(event) ?? false,
      window: () => BrowserWindow.getAllWindows()[0] ?? createWindow()
    })
    const stopNotices = startNotices({
      port: () => {
        const api = supervisor?.getStatus().businessApi
        return api?.phase === 'ready' ? api.port : null
      },
      token: organizerHostToken,
      show: desktopFeatures.notify
    })
    releaseDesktopFeatures = () => {
      stopNotices()
      desktopFeatures.release()
    }
    const updater = new AppUpdaterController({
      isPackaged: app.isPackaged,
      broadcast: (snapshot) => {
        for (const window of BrowserWindow.getAllWindows()) {
          if (!window.isDestroyed()) {
            window.webContents.send(updaterStatusChannel, snapshot)
          }
        }
      },
      beforeInstall: async () => {
        if (!supervisor || shutdownComplete) return
        await supervisor.shutdown()
        shutdownComplete = true
      }
    })
    updater.register(ipcMain)

    proxyResolver = await startSystemProxyResolver().catch(() => undefined)
    supervisor = new ServiceSupervisor({
      isPackaged: app.isPackaged,
      appPath: app.getAppPath(),
      resourcesPath: process.resourcesPath,
      userDataPath: app.getPath('userData'),
      logsPath: app.getPath('logs'),
      arch: process.arch,
      environment: {
        ...process.env,
        ...proxyResolver?.environment,
        UIKANA_VAULT_HOST_TOKEN: vaultHostToken,
        UIKANA_ORGANIZER_HOST_TOKEN: organizerHostToken
      },
      broadcast: (snapshot) => {
        for (const window of BrowserWindow.getAllWindows()) {
          if (!window.isDestroyed()) {
            window.webContents.send(serviceStatusChannel, snapshot)
          }
        }
      },
      revealLog: (path) => shell.showItemInFolder(path)
    })
    registerServicesIpc(ipcMain, supervisor)
    registerTerminalIpc(ipcMain, {
      trusted: (event) => browserHosts.get(event.sender.id)?.owns(event) ?? false,
      port: () => {
        if (!supervisor) throw new Error('本地服务未就绪。')
        return supervisor.getStatus().businessApi.port
      },
      executable: () => {
        if (!supervisor) throw new Error('本地服务未就绪。')
        return supervisor.terminalExecutable()
      }
    })
    registerOrganizerIpc(ipcMain, {
      trusted: (event) => browserHosts.get(event.sender.id)?.owns(event) ?? false,
      port: () => {
        if (!supervisor) throw new Error('本地服务未就绪。')
        return supervisor.getStatus().businessApi.port
      },
      executable: () => {
        if (!supervisor) throw new Error('本地服务未就绪。')
        return supervisor.organizerExecutable()
      },
      token: organizerHostToken
    })

    createWindow()
    void supervisor.start()

    app.on('activate', function () {
      if (BrowserWindow.getAllWindows().length === 0) createWindow()
    })
  })
}

app.on('before-quit', (event) => {
  if (!supervisor || shutdownComplete) return
  event.preventDefault()
  releaseDesktopFeatures?.()
  void supervisor.shutdown().finally(() => {
    shutdownComplete = true
    app.exit(0)
  })
})
app.on('will-quit', () => {
  releaseDesktopFeatures?.()
  proxyResolver?.close()
})

// Quit when all windows are closed, except on macOS. There, it's common
// for applications and their menu bar to stay active until the user quits
// explicitly with Cmd + Q.
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit()
  }
})

// In this file you can include the rest of your app's specific main process
// code. You can also put them in separate files and require them here.
