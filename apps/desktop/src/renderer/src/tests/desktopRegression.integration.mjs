/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { setTimeout as waitFor } from 'node:timers/promises'

const registry =
  'document.getElementById("app").__vue_app__.config.globalProperties.$pinia._s.get("extensions")'
const editor = '.editor-dialog input[name="description"]'
const input = '.composer-panel textarea'

// 只暂缓回环服务发回的原始响应，不修改其内容或状态码。
async function holdResponse(session, path, action, check) {
  const { wc, port } = session
  const debuggerApi = wc.debugger
  if (!debuggerApi.isAttached()) debuggerApi.attach('1.3')
  let requests = 0
  let paused = null
  let timeout
  const received = Promise.withResolvers()
  const resume = (id) =>
    debuggerApi.sendCommand('Fetch.continueRequest', { requestId: id }).catch(() => undefined)
  const onMessage = (_, method, info) => {
    if (method !== 'Fetch.requestPaused') return
    if (info.request.method === 'OPTIONS') return void resume(info.requestId)
    requests++
    if (requests === 1) {
      paused = info.requestId
      received.resolve()
    } else void resume(info.requestId)
  }
  debuggerApi.on('message', onMessage)
  try {
    await debuggerApi.sendCommand('Fetch.enable', {
      patterns: [
        { urlPattern: 'http://127.0.0.1:' + port + '/api/v1/' + path, requestStage: 'Response' }
      ]
    })
    await action()
    timeout = setTimeout(() => received.resolve(), 12000)
    await received.promise
    assert.ok(paused, '未收到要延后的真实响应')
    await check()
    assert.equal(requests, 1, '前一次写入未确认时发出了第二个请求')
  } finally {
    clearTimeout(timeout)
    if (paused) await resume(paused)
    await debuggerApi.sendCommand('Fetch.disable')
    debuggerApi.off('message', onMessage)
  }
}

async function extensions(session) {
  const { click, api, see, wait, run, fill, key, $ } = session
  const add = (name) =>
    api('/skills', { name, description: '整理书籍', instructions: '按编号分类。', enabled: true })
  const a = await add('library-a')
  const b = await add('library-b')
  const row = (id) => '.resource-row-main:has(strong[title="' + id + '"])'
  await click('.rail-entry[aria-label="MCP/Skills"]')
  await click('.extension-tabs button', 'Skills')
  await click('button[aria-label="刷新 Agent 扩展"]')
  await see(row(a.name))
  await wait('!' + registry + '.isLoading')
  session.milestone('延迟详情读取')
  await holdResponse(
    session,
    'skills/' + a.id,
    () => click(row(a.name)),
    async () => {
      await click(row(b.name))
      await see('.resource-detail h3[title="library-b"]')
    }
  )
  await wait('!' + registry + '.isLoadingSkillDetail && !' + registry + '.isLoadingSkillResources')
  assert.equal(await run(registry + '.selectedSkillDetail.id'), b.id)
  await click('.resource-detail button', '编辑')
  await fill(editor, '保留正在编辑的内容')
  session.milestone('刷新期间保持目标和草稿')
  await holdResponse(
    session,
    'skills?limit=50',
    () => run('void ' + registry + '.refreshGlobalRegistry()'),
    async () => {
      assert.equal(await run(registry + '.isLoading'), true)
      assert.equal(await run(registry + '.selectedSkillId'), b.id)
      assert.equal(await run($(editor) + '.value'), '保留正在编辑的内容')
      assert.equal(await run('document.querySelectorAll(".resource-row-main").length'), 2)
    }
  )
  await wait('!' + registry + '.isLoading')
  assert.equal(await run(registry + '.selectedSkillDetail.id'), b.id)
  assert.equal(await run($(editor) + '.value'), '保留正在编辑的内容')
  const latest = await api(
    '/skills/' + b.id,
    { expectedRevision: b.revision, description: '另一窗口已更新' },
    'PATCH'
  )
  await click('.editor-dialog button[type=submit]')
  await wait('document.querySelector(".editor-dialog")?.innerText.includes("查看差异")')
  assert.equal(await run($(editor) + '.value'), '保留正在编辑的内容')
  assert.equal((await api('/skills/' + b.id)).revision, latest.revision)
  await click('.editor-dialog button', '重新加载版本')
  await wait($(editor) + '.value==="另一窗口已更新"')
  await key('Escape')
  await wait('!document.querySelector(".editor-dialog")')
  await click('.settings-back')
}

async function separateCapabilities({ run }) {
  const isolated = await run(
    '(' +
      (async (store) => {
        const load = (space) => store.loadMcpCapabilities('absent-server', 'tool', space)
        const page = (space) => store.capabilityPage('absent-server', 'tool', space)
        const first = load('work-a')
        const second = load('work-b')
        const pending = page('work-a')?.loading && page('work-b')?.loading
        await Promise.all([first, second])
        const a = page('work-a'),
          b = page('work-b')
        return Boolean(
          pending &&
          a !== b &&
          a?.workspaceId === 'work-a' &&
          b?.workspaceId === 'work-b' &&
          a.error &&
          b.error &&
          !a.loading &&
          !b.loading &&
          !page('work-c') &&
          !store.capabilityPage('absent-server', 'prompt', 'work-b')
        )
      }).toString() +
      ')(' +
      registry +
      ')'
  )
  assert.ok(isolated, '未配置服务的真实错误必须按工作区和能力类别隔离')
}

async function suggestions({ fill, see, bounds, mouse, run, wait, key, $ }) {
  const option = '.suggestions [role=option]'
  await fill(input, '/library-a')
  await see(option)
  const origin = await bounds(option)
  const outside = { x: origin.x, y: origin.y - 140 }
  await mouse('mouseDown', origin)
  await mouse('mouseMove', outside)
  await mouse('mouseUp', outside)
  assert.equal(await run($(input) + '.value'), '/library-a')
  assert.equal(await run('document.querySelectorAll(".selected-skill").length'), 0)
  await key('Enter')
  await wait('document.querySelectorAll(".selected-skill").length===1')
}

async function serialSaves(session) {
  const { api, click, fill, key, wait } = session
  const task = await api('/automations', { title: '借阅计划', enabled: false })
  assert.equal(task.enabled, false)
  await click('.rail-entry[aria-label=定时任务]')
  await click('.task-row', '借阅计划')
  const edit = async (text) => {
    await fill('.automations-page .editor textarea', text)
    await key('Tab')
  }
  const read = async () => (await api('/automations')).items.find((item) => item.id === task.id)
  await holdResponse(
    session,
    'automations/' + task.id,
    () => edit('第一版'),
    async () => {
      await edit('第二版')
      await edit('最终正文')
      assert.equal((await read()).prompt, '第一版')
    }
  )
  let record = await read()
  for (let i = 0; i < 80 && record.prompt !== '最终正文'; i++) {
    await waitFor(50)
    record = await read()
  }
  assert.equal(record.prompt, '最终正文')
  assert.equal(record.enabled, false)
  await wait('!document.querySelector(".form-error")')
}

async function undoTodo({ click, api, fill, wait }) {
  await click('.rail-entry[aria-label=待办]')
  await click('.todo-header button', '新建待办')
  await fill('.todo-editor input[required]', '归还图书')
  await click('.todo-editor button[type=submit]')
  await wait('!document.querySelector(".todo-editor") && !!document.querySelector(".todo-check")')
  const [original] = await api('/todos')
  assert.equal(original.completed, false)
  await click('.todo-check')
  await wait('!!document.querySelector(".todo-feedback")')
  assert.equal((await api('/todos'))[0].completed, true)
  await click('.todo-feedback button', '撤销')
  await wait('!document.querySelector(".todo-feedback")')
  const [restored] = await api('/todos')
  assert.equal(restored.id, original.id)
  assert.equal(restored.completed, original.completed)
}

export async function desktopRegression(session) {
  assert.ok(session.port > 10240 && session.port <= 65535 && Number.isInteger(session.port))
  assert.equal(session.app.getPath('userData'), session.dir + '/user')
  assert.match(session.dir, /^\/(private\/)?tmp\/uikana-measure\.[^/]+\/regression-[^/]+$/)
  assert.equal((await session.api('/todos')).length, 0)
  for (const step of [extensions, separateCapabilities, suggestions, serialSaves, undoTodo]) {
    session.milestone(step.name)
    await step(session)
    session.report.ui[step.name] = true
  }
}
