// 独立 Electron 测试入口，不被生产主进程导入；业务请求全部在隔离 session 内拦截。
import { app, BrowserWindow, ipcMain, nativeTheme, session, WebContentsView } from 'electron'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createBrowserHost } from './browserHost'
import { registerBrowserIpc } from './browser'
import { registerDesktopFeatures } from './desktopFeatures'
import {
  WindowChromeController,
  registerWindowChromeIpc,
  windowChromeOptions
} from './windowChrome'

const root = process.env.UIKANA_BROWSER_TEST_ROOT!
const output = process.env.UIKANA_BROWSER_TEST_OUTPUT!
app.setPath('userData', process.env.UIKANA_BROWSER_TEST_PROFILE!)
// 测完销毁窗口后还需等待所有子 WebContents 退出并落盘证据。
app.on('window-all-closed', () => undefined)
const evidence: string[] = []
const failures: string[] = []
let owner: BrowserWindow | null = null
process.on('uncaughtException', (error) => {
  console.error('测试进程异常', error)
  app.exit(1)
})
process.on('unhandledRejection', (error) => {
  console.error('测试异步异常', error)
  app.exit(1)
})

async function waitFor(check: () => boolean | Promise<boolean>, label: string): Promise<void> {
  const deadline = Date.now() + 15000
  while (Date.now() < deadline) {
    if (await check()) return
    await new Promise((resolve) => setTimeout(resolve, 40))
  }
  throw new Error(`等待超时：${label}`)
}

function pass(label: string): void {
  evidence.push(label)
  console.log(`通过：${label}`)
}

const server = createServer((request, response) => {
  if (request.url === '/test.sh' || request.url === '/test.txt') {
    const name = request.url.slice(1)
    response.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Disposition': `attachment; filename="${name}"`
    })
    response.end(name === 'test.sh' ? '# 下载验证用的注释\n' : 'Uikana 下载验证文本\n')
    return
  }
  if (request.url === '/download' || request.url === '/download-copy') {
    const body = request.url === '/download' ? '第一个文件\n' : '同名的第二个文件\n'
    response.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Disposition': 'attachment; filename="uikana-download.txt"'
    })
    response.end(body)
    return
  }
  if (request.url === '/download-slow') {
    const chunk = Buffer.alloc(32 * 1024, 120)
    const count = 100
    let sent = 0
    response.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Disposition': 'attachment; filename="uikana-slow.bin"',
      'Content-Length': count * chunk.length
    })
    const timer = setInterval(() => {
      response.write(chunk)
      sent += 1
      if (sent === count) response.end()
    }, 60)
    response.once('close', () => clearInterval(timer))
    return
  }
  if (request.url === '/redirect-unsafe') {
    response.writeHead(302, { Location: 'file:///tmp/forbidden-browser-test' })
    response.end()
    return
  }
  if (request.url === '/slow') {
    response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
    response.write('<title>加载中</title><p>等待内容</p>')
    return
  }
  const page = request.url === '/two' ? '第二页' : '测试首页'
  response.setHeader('Content-Type', 'text/html; charset=utf-8')
  response.end(
    `<!doctype html><html><head><title>${page}</title><style>body{margin:0;background:#f5f6f8;color:#20252d;font:16px system-ui;padding:54px}h1{font-size:34px}main{max-width:600px;margin:auto}a,button{display:inline-block;margin:10px 15px 0 0;color:#365ecf}small{color:#667085}.card{padding:22px;background:white;border:1px solid #d9dee6;border-radius:14px;margin:24px 0}</style></head><body><main><small>UIKANA · 本地验收页面</small><h1>${page}</h1><div class="card"><p id="result">脚本等待执行</p><p>这个页面由真实 Chromium 网页视图加载。</p></div><a id="next" href="/two">打开第二页</a><a id="popup" href="/two" target="_blank">在新标签打开</a><button id="unsafe" onclick="location.href='file:///tmp/forbidden-browser-test'">测试协议拦截</button><script>document.querySelector('#result').textContent='网页 JavaScript 已运行';window.fixtureValue=42;sessionStorage.setItem('visits',String(Number(sessionStorage.getItem('visits')||0)+1));</script></main></body></html>`
  )
})

void app
  .whenReady()
  .then(async () => {
    const downloads = join(app.getPath('userData'), 'downloads')
    await mkdir(downloads, { recursive: true })
    app.setPath('downloads', downloads)
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const port = (server.address() as { port: number }).port
    const url = `http://127.0.0.1:${port}`
    const appSession = session.fromPartition('uikana-browser-e2e-app')
    const apiRequests: string[] = []
    appSession.protocol.handle('http', async (request) => {
      const parsed = new URL(request.url)
      if (parsed.origin !== 'http://127.0.0.1:8000') throw new Error('测试阻止了非 fixture 请求')
      apiRequests.push(`${request.method} ${parsed.pathname}`)
      let body: unknown = { items: [], nextCursor: null, messages: [], operations: [] }
      if (parsed.pathname === '/api/v1/conversations') {
        body =
          request.method === 'GET'
            ? { conversations: [], folders: [], activeConversationId: null }
            : await request.json()
      } else if (/\/agent-runs$/.test(parsed.pathname)) {
        body = {
          conversationId: decodeURIComponent(parsed.pathname.split('/')[4]),
          items: [],
          nextCursor: null
        }
      } else if (parsed.pathname === '/api/v1/settings') {
        body = {
          hasApiKey: false,
          baseUrl: 'https://example.invalid/v1',
          model: 'test-only',
          temperature: 0.7,
          availableModels: []
        }
      } else if (parsed.pathname === '/api/v1/models/channels') {
        body = { channels: [], routes: { agent: null, chat: null } }
      } else if (parsed.pathname === '/api/v1/vault/config') {
        assert.equal(request.headers.get('authorization'), 'Bearer fixture-vault')
        body = null
      } else if (parsed.pathname === '/api/v1/rag/settings') {
        body = {
          enabled: false,
          embeddingProvider: 'online',
          onlineBaseUrl: null,
          onlineModel: null,
          embeddingDimensions: null,
          hasOnlineApiKey: false,
          localModelId: null,
          localModelStatus: 'not_downloaded',
          localModelBytes: null,
          defaultConversationEnabled: false,
          topK: 5,
          scoreThreshold: 0.2,
          maxContextChars: 8000,
          chunkerVersion: 'v1',
          updatedAt: new Date().toISOString()
        }
      } else if (/\/plans\/active$|\/goal$/.test(parsed.pathname)) body = null
      return new Response(JSON.stringify(body), {
        headers: { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' }
      })
    })
    const service = (id: string): object => ({
      id,
      phase: 'ready',
      managed: false,
      port: 0,
      restartAttempt: 0,
      startedAt: 1,
      readyAt: 2,
      exitCode: null,
      errorCode: null,
      message: null
    })
    ipcMain.handle('services:get-status', () => ({
      generation: 1,
      overall: 'ready',
      businessApi: service('business_api'),
      aiService: service('ai_service'),
      updatedAt: 1
    }))
    ipcMain.handle('vault:get-access', () => ({
      token: 'fixture-vault',
      expiresAt: Date.now() + 600000
    }))
    ipcMain.handle('updater:get-status', () => ({
      phase: 'idle',
      currentVersion: 'test',
      updateInfo: null,
      progress: null,
      error: null,
      updatedAt: 1
    }))
    const rendererFile = join(root, 'out/renderer/index.html')
    nativeTheme.themeSource = 'dark'
    owner = new BrowserWindow({
      width: 1280,
      height: 820,
      show: true,
      ...windowChromeOptions(process.platform, nativeTheme.shouldUseDarkColors),
      webPreferences: {
        preload: join(root, 'out/preload/index.js'),
        session: appSession,
        contextIsolation: true,
        sandbox: false,
        backgroundThrottling: false
      }
    })
    const window = owner
    const chrome = new WindowChromeController({
      owner: window,
      trustedUrl: pathToFileURL(rendererFile).href,
      nativeTheme,
      platform: process.platform
    })
    registerWindowChromeIpc(ipcMain, new Map([[window.webContents.id, chrome]]))
    const host = createBrowserHost(
      window,
      pathToFileURL(rendererFile).href,
      'uikana-browser-e2e-pages'
    )
    registerBrowserIpc(ipcMain, new Map([[window.webContents.id, host]]))
    const desktopFeatures = registerDesktopFeatures(ipcMain, {
      window: () => window,
      trusted: (event) => host.owns(event)
    })
    app.on('will-quit', desktopFeatures.release)
    const js = (source: string): Promise<unknown> =>
      window.webContents.executeJavaScript(source, true)
    const click = async (selector: string): Promise<void> => {
      const clicked = await js(`(() => {
        const button = document.querySelector(${JSON.stringify(selector)});
        if (!button) return false;
        button.click();
        return true;
      })()`)
      assert.ok(clicked, `操作入口不可用：${selector}`)
    }
    const openBrowser = async (): Promise<void> => {
      if (await js('Boolean(document.querySelector(".collapsed-toggle"))')) {
        await click('[aria-label="展开右侧工作区"]')
      }
      await click('[aria-label="新建右侧工作区标签"]')
      assert.ok(
        await js(`(() => {
          const button = [...document.querySelectorAll('.launcher-card')].find(item =>
            item.querySelector('strong')?.textContent === '浏览器'
          );
          if (!button) return false;
          button.click();
          return true;
        })()`),
        '右侧工作区缺少浏览器入口'
      )
    }
    const visibleViews = (): WebContentsView[] =>
      window.contentView.children.filter(
        (view): view is WebContentsView =>
          view instanceof WebContentsView &&
          view.webContents.id !== window.webContents.id &&
          view.getVisible()
      )
    const allViews = (): WebContentsView[] =>
      window.contentView.children.filter(
        (view): view is WebContentsView =>
          view instanceof WebContentsView && view.webContents.id !== window.webContents.id
      )
    const activeContents = (): Electron.WebContents => {
      const visible = visibleViews()
      assert.equal(visible.length, 1)
      return visible[0].webContents
    }
    const navigate = async (address: string): Promise<void> => {
      await js(
        `(() => {const input=document.querySelector('[aria-label="网页地址"]');input.value=${JSON.stringify(address)};input.dispatchEvent(new Event('input',{bubbles:true}));input.closest('form').requestSubmit();})()`
      )
    }
    const screenshot = async (name: string): Promise<void> => {
      await js(
        'new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))'
      )
      await new Promise((resolve) => setTimeout(resolve, 80))
      await writeFile(join(output, `${name}.png`), (await window.capturePage()).toPNG())
      for (const [index, view] of visibleViews().entries()) {
        await writeFile(
          join(output, `${name}-web-${index}.png`),
          (await view.webContents.capturePage()).toPNG()
        )
      }
    }
    window.webContents.on('console-message', (event) => {
      if (event.level === 'warning' || event.level === 'error') {
        failures.push(
          event.message.startsWith('Loading the font')
            ? '既有 CSP 阻止内联字体'
            : event.message.slice(0, 500)
        )
      }
    })
    try {
      await window.loadFile(rendererFile)
      await waitFor(
        async () => Boolean(await js("document.querySelector('.icon-rail')")),
        '真实应用初始化'
      )
      const guide = '[aria-label="开始使用 Uikana"]'
      await waitFor(
        async () => Boolean(await js('document.querySelector(' + JSON.stringify(guide) + ')')),
        '首次使用引导出现'
      )
      assert.ok(
        await js(`(() => {
        const button = [...document.querySelectorAll('${guide} button')].find(item => item.textContent?.trim() === '以后设置')
        if (!button) return false
        button.click()
        return true
      })()`)
      )
      if (process.platform === 'darwin') {
        assert.deepEqual(window.getWindowButtonPosition(), { x: 16, y: 16 })
        assert.equal(window.getContentBounds().y, window.getBounds().y)
        assert.equal(window.getContentBounds().height, window.getBounds().height)
        const metrics = (await js(`(() => {
          const rect = s => { const r = document.querySelector(s).getBoundingClientRect(); return {x:r.x,y:r.y,height:r.height}; };
          return { shell:rect('.app-shell'), chat:rect('.chat-header'), files:rect('.explorer-header'), collapse:rect('.icon-rail [aria-label="收起侧边栏"]'), projects:rect('.project-actions'), drag:getComputedStyle(document.querySelector('.window-drag-zone')).getPropertyValue('-webkit-app-region'), button:getComputedStyle(document.querySelector('.header-actions button')).getPropertyValue('-webkit-app-region') };
        })()`)) as {
          shell: Electron.Rectangle
          chat: Electron.Rectangle
          files: Electron.Rectangle
          collapse: Electron.Rectangle
          projects: Electron.Rectangle
          drag: string
          button: string
        }
        assert.equal(metrics.shell.y, 0)
        assert.equal(metrics.chat.height, 44)
        assert.equal(metrics.files.height, 44)
        assert.equal(metrics.chat.y, metrics.files.y)
        assert.ok(metrics.collapse.y >= 44 && metrics.projects.y >= 44)
        assert.equal(metrics.drag, 'drag')
        assert.equal(metrics.button, 'no-drag')
        pass('macOS 原生交通灯位置正确、内容顶到窗口上沿，各栏 44px 对齐并保留 drag/no-drag 边界')
      }
      await screenshot('00-window-chrome-dark')
      await click('[aria-label="折叠右侧工作区"]')
      await waitFor(
        async () => Boolean(await js('document.querySelector(".collapsed-toggle")')),
        '右侧文件栏折叠'
      )
      const collapsedTop = (await js(
        'document.querySelector(".collapsed-toggle").getBoundingClientRect().top'
      )) as number
      assert.ok(collapsedTop >= 0 && collapsedTop < 44)
      await click('[aria-label="展开右侧工作区"]')
      await waitFor(
        async () => Boolean(await js('document.querySelector(".explorer-header")')),
        '右侧文件栏恢复'
      )
      pass('右侧文件栏折叠后的展开按钮保持在顶部，点击可恢复面板')
      const openAppearance = async (): Promise<void> => {
        await click('.icon-rail [aria-label="打开设置"]')
        await js(
          `[...document.querySelectorAll('.settings-tabs button')].find(button => button.textContent.trim() === '外观')?.click()`
        )
      }
      await openAppearance()
      await waitFor(
        async () => Boolean(await js('document.querySelector(".theme-options input")')),
        '主题设置'
      )
      await click('.theme-options label:nth-child(1) input')
      await waitFor(
        async () =>
          nativeTheme.themeSource === 'light' &&
          Boolean(await js('document.documentElement.dataset.theme === "light"')),
        '浅色原生主题同步'
      )
      assert.ok(window.getBackgroundColor().toLowerCase().endsWith('fafafa'))
      await click('.settings-back')
      await screenshot('00-window-chrome-light')
      await openAppearance()
      await click('.theme-options label:nth-child(3) input')
      await waitFor(() => nativeTheme.themeSource === 'system', '跟随系统原生主题')
      await click('.theme-options label:nth-child(2) input')
      await waitFor(
        async () =>
          nativeTheme.themeSource === 'dark' &&
          Boolean(await js('document.documentElement.dataset.theme === "dark"')),
        '深色原生主题同步'
      )
      await click('.settings-back')
      assert.ok(window.getBackgroundColor().toLowerCase().endsWith('101010'))
      pass('实际外观设置的深色、浅色、跟随系统同步到原生窗口背景')
      if (process.platform === 'darwin') {
        await click('.icon-rail [aria-label="收起侧边栏"]')
        await waitFor(
          async () => Boolean(await js('!document.querySelector(".sidebar-container")')),
          '项目侧栏折叠'
        )
        const titleLeft = (await js(
          'document.querySelector(".chat-header .title-button").getBoundingClientRect().left'
        )) as number
        assert.ok(titleLeft >= 88, '折叠后会话标题需要避让交通灯')
        await screenshot('00-window-chrome-collapsed')
        await click('.icon-rail [aria-label="展开侧边栏"]')
        await waitFor(
          async () => Boolean(await js('document.querySelector(".sidebar-container")')),
          '项目侧栏恢复'
        )
        pass('折叠项目侧栏后主栏仍避让原生交通灯')
      }
      await openBrowser()
      await waitFor(
        async () =>
          Boolean(
            await js(
              'document.querySelector(\'[aria-label="网页地址"]:not(:disabled)\')?.getClientRects().length'
            )
          ),
        '浏览器桥接初始化'
      )
      assert.equal(visibleViews().length, 0)
      pass('真实构建 Renderer + Preload + WebContentsView 宿主接通，空白页不显示网页层')
      await screenshot('01-browser-empty')
      await navigate(`${url}/one`)
      await waitFor(
        () => host.snapshot().tabs.some((tab) => tab.title === '测试首页' && !tab.loading),
        '首页加载'
      )
      await waitFor(() => visibleViews().length === 1, '原生网页显示')
      const isolation = await activeContents().executeJavaScript(
        '({value:window.fixtureValue,api:typeof window.api,process:typeof process,require:typeof require})'
      )
      assert.deepEqual(isolation, {
        value: 42,
        api: 'undefined',
        process: 'undefined',
        require: 'undefined'
      })
      pass('本地 HTTP 页面与 JavaScript 真实执行，远程页面无应用桥接、Node 与 require')
      await screenshot('02-browser-page')

      const download = async (route: string): Promise<void> => {
        await activeContents().executeJavaScript(
          `(() => {
            const link = document.createElement('a')
            link.href = ${JSON.stringify(route)}
            link.click()
          })()`,
          true
        )
      }
      await download('/download')
      await waitFor(
        async () =>
          (await js(
            'Boolean(document.querySelector("#browser-downloads [data-download-status=completed]"))'
          )) === true,
        '下载面板显示已保存文件'
      )
      assert.equal(await readFile(join(downloads, 'uikana-download.txt'), 'utf8'), '第一个文件\n')
      await screenshot('06-download-complete')
      await download('/download-copy')
      await waitFor(
        async () =>
          (await js(
            'document.querySelectorAll("#browser-downloads [data-download-status=completed]").length'
          )) === 2,
        '同名文件下载结束'
      )
      assert.equal(await readFile(join(downloads, 'uikana-download.txt'), 'utf8'), '第一个文件\n')
      assert.equal(
        await readFile(join(downloads, 'uikana-download (1).txt'), 'utf8'),
        '同名的第二个文件\n'
      )
      await screenshot('06-download-duplicate')
      pass('真实网页普通下载及同名下载均落盘，原文件字节保持原样')
      await download('/download-slow')
      await waitFor(
        async () =>
          Boolean(await js('document.querySelector("#browser-downloads progress")?.value > 0')),
        '收到下载进度'
      )
      await screenshot('06-download-progress')
      await click('[aria-label="取消下载 uikana-slow.bin"]')
      await waitFor(
        async () =>
          (await js(
            'Boolean(document.querySelector("#browser-downloads [data-download-status=cancelled]"))'
          )) === true,
        '真实下载被取消'
      )
      assert.deepEqual((await readdir(downloads)).sort(), [
        'uikana-download (1).txt',
        'uikana-download.txt'
      ])
      await screenshot('06-download-cancelled')
      pass('真实分块下载报告进度，取消后未发布半截文件，临时目录清理')

      const revealScript =
        process.platform === 'darwin' ? '在 Finder 中显示 test.sh' : '在文件夹中显示 test.sh'
      await download('/test.sh')
      await waitFor(
        async () =>
          (await js(`Boolean(document.querySelector('[aria-label="${revealScript}"]'))`)) === true,
        '脚本下载完成后可定位'
      )
      assert.equal(
        await js(`Boolean(document.querySelector('[aria-label="打开 test.sh"]'))`),
        false
      )
      const script = host.snapshot().downloads.find((item) => item.name === 'test.sh')
      assert.ok(script?.revealOnly)
      const denial = (await js(
        `window.api.browser.openDownload(${JSON.stringify(script.id)})`
      )) as { ok: boolean; error: string }
      assert.equal(denial.ok, false)
      assert.match(denial.error, /此类文件不能直接打开/)
      await screenshot('07-test-sh')

      await download('/test.txt')
      await waitFor(
        async () =>
          (await js(`Boolean(document.querySelector('[aria-label="打开 test.txt"]'))`)) === true,
        '文本下载完成后可打开'
      )
      assert.equal(
        host.snapshot().downloads.find((item) => item.name === 'test.txt')?.revealOnly,
        false
      )
      await screenshot('08-test-txt')
      await click('[aria-label="收起下载列表"]')
      pass('普通文本保留打开入口，下载脚本仅可定位，直接 IPC 也拒绝打开')

      let privateApiReached = 0
      const privateServer = createServer((_request, response) => {
        privateApiReached += 1
        response.setHeader('Access-Control-Allow-Origin', '*')
        response.end('PRIVATE_FIXTURE')
      })
      let privateAddress = ''
      for (const address of ['127.0.0.2', '::1']) {
        try {
          await new Promise<void>((resolve, reject) => {
            const onError = (error: Error): void => reject(error)
            privateServer.once('error', onError)
            privateServer.listen(8000, address, () => {
              privateServer.removeListener('error', onError)
              resolve()
            })
          })
          privateAddress = address.includes(':') ? `[${address}]` : address
          break
        } catch {
          /* 地址占用时只尝试另一个独立 loopback 地址，绝不请求现有服务。 */
        }
      }
      assert.ok(privateAddress, '无法创建隔离的应用端口 fixture')
      try {
        const privateAccess = await activeContents().executeJavaScript(
          `fetch("http://${privateAddress}:8000/api/v1/settings").then(r=>r.text()).catch(()=>"blocked")`
        )
        assert.equal(privateAccess, 'blocked')
        assert.equal(privateApiReached, 0)
      } finally {
        privateServer.closeAllConnections()
        await new Promise<void>((resolve) => privateServer.close(() => resolve()))
      }
      pass('网页请求在网络层被拦截，应用私有 API fixture 完全没有收到请求')

      await activeContents().executeJavaScript('document.querySelector("#next").click()', true)
      await waitFor(
        () => host.snapshot().tabs[0]?.title === '第二页' && !host.snapshot().tabs[0]?.loading,
        '链接导航'
      )
      await waitFor(
        async () =>
          Boolean(await js('document.querySelector(\'[aria-label="后退"]:not(:disabled)\')')),
        '后退按钮就绪'
      )
      await click('[aria-label="后退"]')
      await waitFor(() => host.snapshot().tabs[0]?.url.endsWith('/one'), '后退')
      await waitFor(
        async () =>
          Boolean(await js('document.querySelector(\'[aria-label="前进"]:not(:disabled)\')')),
        '前进按钮就绪'
      )
      await click('[aria-label="前进"]')
      await waitFor(() => host.snapshot().tabs[0]?.url.endsWith('/two'), '前进')
      pass('网页链接导航与界面后退/前进使用真实 Chromium 历史')

      const firstId = host.snapshot().activeTabId
      const firstContents = activeContents()
      await click('[aria-label="新建网页标签"]')
      await waitFor(
        () => host.snapshot().tabs.length === 2 && visibleViews().length === 0,
        '新建空标签'
      )
      await navigate(`${url}/one`)
      await waitFor(
        () => visibleViews().length === 1 && host.snapshot().tabs[1]?.title === '测试首页',
        '第二标签'
      )
      const secondContents = activeContents()
      await click('.browser-tab:first-child .tab-select')
      await waitFor(() => visibleViews()[0]?.webContents.id === firstContents.id, '切换标签')
      assert.equal(host.snapshot().activeTabId, firstId)
      await click('.browser-tab:nth-child(2) .tab-close')
      await waitFor(() => secondContents.isDestroyed(), '关闭标签清理进程')
      pass('真实多标签选择与关闭，相互隔离且关闭后 WebContents 已销毁')

      await click('.icon-rail [aria-label="打开设置"]')
      await waitFor(() => visibleViews().length === 0, '设置弹窗让位')
      assert.ok(await js('document.querySelector(\'[aria-label="设置"]\')'))
      await screenshot('03-settings-over-browser')
      await click('.settings-back')
      await waitFor(() => visibleViews().length === 1, '设置关闭恢复')
      activeContents().focus()
      activeContents().sendInputEvent({
        type: 'keyDown',
        keyCode: 'K',
        modifiers: [process.platform === 'darwin' ? 'meta' : 'control']
      })
      await waitFor(
        async () => Boolean(await js('document.querySelector(\'[aria-label="搜索与命令"]\')')),
        '网页焦点快捷键'
      )
      assert.equal(visibleViews().length, 0)
      await screenshot('04-command-over-browser')
      await click('[aria-label="关闭搜索"]')
      await waitFor(() => visibleViews().length === 1, '命令面板关闭恢复')
      await click('.icon-rail [aria-label="返回首页"]')
      await waitFor(() => visibleViews().length === 0, '切换聊天让位')
      await openBrowser()
      await waitFor(() => visibleViews().length === 1, '返回浏览器')
      pass('真实设置、命令面板、网页焦点快捷键和切页均让位，关闭后恢复同一网页')

      window.setSize(760, 680)
      await waitFor(async () => Number(await js('window.innerWidth')) === 760, '窄窗口')
      await waitFor(() => visibleViews().length === 1, '缩放后网页区域恢复')
      activeContents().focus()
      activeContents().sendInputEvent({
        type: 'keyDown',
        keyCode: 'B',
        modifiers: [process.platform === 'darwin' ? 'meta' : 'control']
      })
      await waitFor(() => visibleViews().length === 0, '侧栏抽屉让位')
      await click('[aria-label="关闭侧栏"]')
      await waitFor(() => visibleViews().length === 1, '抽屉恢复')
      window.webContents.setZoomFactor(1.25)
      await waitFor(() => visibleViews().length === 1, '缩放布局')
      await new Promise((resolve) => setTimeout(resolve, 100))
      const bounds = visibleViews()[0].getBounds()
      const expected = (await js(
        '(() => { const r=document.querySelector(".browser-surface").getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height} })()'
      )) as Electron.Rectangle
      assert.ok(Math.abs(bounds.x - expected.x * 1.25) <= 2)
      assert.ok(Math.abs(bounds.y - expected.y * 1.25) <= 2)
      assert.ok(bounds.x + bounds.width <= window.getContentSize()[0])
      await screenshot('05-browser-compact')
      pass('窗口缩放、窄窗口侧栏抽屉和原生 bounds 与实际 DOM 区域一致')
      window.webContents.setZoomFactor(1)
      window.setSize(1280, 820)

      const beforeReload = host.snapshot().tabs.map((tab) => tab.id)
      await window.webContents.reload()
      await waitFor(
        async () => Boolean(await js("document.querySelector('.icon-rail')")),
        'Renderer 重载'
      )
      await openBrowser()
      await waitFor(() => visibleViews().length === 1, 'Renderer 重载后重接')
      assert.deepEqual(
        host.snapshot().tabs.map((tab) => tab.id),
        beforeReload
      )
      assert.equal(activeContents().id, firstContents.id)
      pass('应用 Renderer 重载后保留原生标签，重新领取区域，未重放网页加载')

      await navigate('javascript:alert(1)')
      await waitFor(
        async () => Boolean(await js('document.querySelector(".browser-error")')),
        '危险地址拒绝'
      )
      assert.ok(host.snapshot().tabs[0].url.startsWith(url))
      await activeContents().executeJavaScript('document.querySelector("#popup").click()')
      await waitFor(() => host.snapshot().tabs.length === 2, '受管弹窗')
      await waitFor(
        () => visibleViews().length === 1 && host.snapshot().tabs[1]?.title === '第二页',
        '受管弹窗加载'
      )
      const unsafeContents = activeContents()
      await unsafeContents.executeJavaScript('document.querySelector("#unsafe").click()', true)
      await new Promise((resolve) => setTimeout(resolve, 150))
      // Chromium 可在 will-navigate 前直接拒绝 file 跳转，验收实际地址没有越出 HTTP。
      assert.ok(unsafeContents.getURL().startsWith(url))
      pass('危险地址和网页协议跳转被阻止，正常 target=_blank 进入受管标签')

      await navigate(`${url}/slow`)
      await waitFor(() => Boolean(host.snapshot().tabs[1]?.loading), '真实慢页面')
      await click('[aria-label="停止加载"]')
      await waitFor(() => !host.snapshot().tabs[1]?.loading, '停止加载')
      await navigate(`${url}/redirect-unsafe`)
      await waitFor(() => Boolean(host.snapshot().tabs[1]?.error), '重定向拦截')
      pass('真实慢页面可停止，HTTP 重定向到本机协议不能加载')

      const contents = allViews().map((view) => view.webContents)
      window.destroy()
      await waitFor(() => contents.every((item) => item.isDestroyed()), '窗口关闭清理全部网页')
      pass('主窗口关闭后所有浏览器 WebContents 均已销毁')
      await writeFile(
        join(output, 'evidence.json'),
        JSON.stringify(
          {
            complete: true,
            profile: process.env.UIKANA_BROWSER_TEST_PROFILE,
            passed: evidence,
            apiRequests,
            rendererWarnings: failures
          },
          null,
          2
        )
      )
      console.log(`BROWSER_E2E_PASS ${evidence.length} 项；证据 ${output}`)
      server.closeAllConnections()
      server.close()
      app.exit(0)
    } catch (error) {
      console.error(error)
      if (owner && !owner.isDestroyed()) {
        await screenshot('failure').catch(() => undefined)
        await writeFile(
          join(output, 'failure.txt'),
          String(await js('document.body.innerText'))
        ).catch(() => undefined)
      }
      await writeFile(
        join(output, 'evidence.json'),
        JSON.stringify(
          { passed: evidence, error: String(error), apiRequests, rendererWarnings: failures },
          null,
          2
        )
      )
      owner?.destroy()
      server.closeAllConnections()
      server.close()
      app.exit(1)
    }
  })
  .catch((error) => {
    console.error(error)
    app.exit(1)
  })
