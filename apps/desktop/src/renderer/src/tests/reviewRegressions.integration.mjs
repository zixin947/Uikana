/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { setTimeout as delay } from 'node:timers/promises'

const chat = 'window.measurement.getChat()'
const stores = 'document.getElementById("app").__vue_app__.config.globalProperties.$pinia._s'
const extension = stores + '.get("extensions")'
const drafts = stores + '.get("composer-drafts")'

async function pauseLocal(c, path, method, stage, start, whileHeld) {
  const inspector = c.wc.debugger
  if (!inspector.isAttached()) inspector.attach('1.3')
  const arrival = Promise.withResolvers()
  const resume = (id) => inspector.sendCommand('Fetch.continueRequest', { requestId: id })
  let paused, timeout
  const observe = (_event, event, info) => {
    if (event !== 'Fetch.requestPaused') return
    const request = new URL(info.request.url)
    if (paused || info.request.method !== method || request.pathname !== '/api/v1' + path) {
      void resume(info.requestId)
      return
    }
    paused = info.requestId
    arrival.resolve(info)
  }
  inspector.on('message', observe)
  try {
    await inspector.sendCommand('Fetch.enable', {
      patterns: [
        {
          urlPattern: 'http://127.0.0.1:' + c.port + '/api/v1' + path + '*',
          requestStage: stage
        }
      ]
    })
    await start()
    timeout = setTimeout(() => arrival.reject(new Error('本地请求未到达断点')), 18000)
    await whileHeld(await arrival.promise)
  } finally {
    clearTimeout(timeout)
    if (paused) await resume(paused)
    await inspector.sendCommand('Fetch.disable')
    inspector.off('message', observe)
  }
}

async function prepare(c, id, mode, messages) {
  await c.api('/conversations', { id, title: '借阅整理 ' + id, activate: false, mode })
  for (const [index, item] of messages.entries())
    await c.api('/conversations/' + id + '/messages', { id: id + '-' + index, ...item })
  await c.run(chat + '.loadChatHistory()')
}

async function select(c, id, count) {
  await c.run(chat + '.selectConversation(' + JSON.stringify(id) + ')')
  await c.wait(
    chat +
      '.activeConversationId===' +
      JSON.stringify(id) +
      '&&' +
      chat +
      '.activeMessages.length===' +
      count
  )
  await c.wait('!' + chat + '.isLoadingAgentRuns')
  await c.settle()
}

async function serialRemount(c, data) {
  const task = await c.api('/automations', { title: '批次整理', enabled: false })
  const open = async () => {
    await c.click('.rail-entry[aria-label=定时任务]')
    await c.click('.task-row', '批次整理')
  }
  const edit = async (value) => {
    await c.fill('.automations-page .editor textarea', value)
    await c.key('Tab')
  }
  const read = async () => (await c.api('/automations')).items.find((t) => t.id === task.id)
  await open()
  await pauseLocal(
    c,
    '/automations/' + task.id,
    'PATCH',
    'Response',
    () => edit('第一版'),
    async () => {
      await edit('第二版')
      await c.click('.rail-entry[aria-label=返回首页]')
      await c.wait('!document.querySelector(".automations-page")')
      await open()
      data.draftRetained = await c.run(
        'document.querySelector(".automations-page .editor textarea").value==="第二版"'
      )
      await edit('第三版')
      await delay(350)
      data.beforeRelease = (await read()).prompt
    }
  )
  await delay(250)
  const last = await read()
  data.final = last.prompt
  assert.equal(last.enabled, false)
  assert.equal(last.prompt, '第三版')
  assert.equal(data.draftRetained, true)
  await c.dump('review-automation')
}

async function disableSkill(c, data, duringSave) {
  const id = duringSave ? 'skill-saving' : 'perf-498'
  if (duringSave) await prepare(c, id, 'agent', [])
  await select(c, id, 0)
  const skill = await c.api('/skills', {
    name: duringSave ? 'library-save' : 'library-rule',
    description: '借阅规则',
    instructions: '整理图书',
    enabled: true
  })
  await c.run(extension + '.refreshGlobalRegistry()')
  await c.wait(extension + '.overridesKnown && !' + extension + '.isLoadingOverrides')
  const owner = JSON.stringify(id)
  await c.run(
    extension + '.toggleConversationSkill(' + owner + ',' + JSON.stringify(skill.id) + ')'
  )
  const current = drafts + '.get(' + owner + ')'
  assert.equal(await c.run(current + '.skillIds.length'), 1)
  if (duringSave) await c.run(chat + '.draft="!"')
  else
    await c.run(
      chat +
        '.draft="请整理分类";' +
        current +
        '.snapshots.push({id:"sheet",name:"book.txt",content:"abc",size:3})'
    )
  const path = '/conversations/' + id + '/messages'
  await c.run('performance.clearResourceTimings()')
  await pauseLocal(
    c,
    duringSave ? path : '/attachments',
    'POST',
    'Response',
    () => c.run('void ' + chat + '.sendDraft()'),
    async () => {
      await c.api(
        '/skills/' + skill.id,
        { enabled: false, expectedRevision: skill.revision },
        'PATCH'
      )
      await c.run(extension + '.refreshGlobalRegistry()')
      assert.equal(await c.run(extension + '.selectedSkillIds(' + owner + ').length'), 0)
    }
  )
  await c.wait('!' + chat + '.isPreparingAttachments')
  await c.wait('!' + chat + '.isGenerating')
  data.streamRequests = await c.run(
    'performance.getEntriesByType("resource").filter(e=>new URL(e.name).pathname==="/api/v1/chat/stream").length'
  )
  assert.equal(data.streamRequests, 0)
  data.count = (await c.api(path)).messages.length
  if (duringSave) {
    data.started = await c.run(chat + '.latestAgentRunsByConversation.has(' + owner + ')')
    assert.equal(data.started, false)
    assert.equal(data.count, 1)
    assert.equal(await c.run(chat + '.activeMessages[0]?.content'), '!')
    assert.ok(await c.run(chat + '.runtimeError.includes("Skill")'))
    return
  }
  data.intact = await c.run(chat + '.draft==="请整理分类" && ' + current + '.snapshots.length===1')
  assert.equal(data.count, 0)
  assert.ok(data.intact)
  assert.ok(await c.run('!!' + chat + '.contextFileError'))
  await c.dump('review-skill')
}

async function switchAfterDisable(c, data) {
  const id = 'owner-skill'
  await prepare(c, id, 'agent', [])
  await select(c, id, 0)
  const skill = await c.api('/skills', {
    name: 'owner-check',
    description: '借阅',
    instructions: '整理',
    enabled: true
  })
  const key = JSON.stringify(skill.id)
  await c.run(extension + '.refreshGlobalRegistry()')
  await c.wait(
    extension + '.overridesKnown && ' + extension + '.activeConversationId==="owner-skill"'
  )
  await c.run(
    extension + '.toggleConversationSkill("owner-skill",' + key + ');' + chat + '.draft="!"'
  )
  assert.equal(await c.run(extension + '.selectedSkillIds("owner-skill").length'), 1)
  await c.run('performance.clearResourceTimings()')
  await pauseLocal(
    c,
    '/conversations/' + id + '/messages',
    'POST',
    'Response',
    () => c.run('void ' + chat + '.sendDraft()'),
    async () => {
      assert.equal(await c.run(extension + '.toggleSkillDisabled(' + key + ')'), true)
      assert.equal(await c.run(extension + '.isSkillDisabled(' + key + ')'), true)
      await select(c, 'perf-499', 0)
      await c.wait(extension + '.activeConversationId==="perf-499"')
    }
  )
  await c.wait('!' + chat + '.streamingConversationIds.has("owner-skill")')
  data.streamRequests = await c.run(
    'performance.getEntriesByType("resource").filter(e=>new URL(e.name).pathname==="/api/v1/chat/stream").length'
  )
  assert.equal(data.streamRequests, 0)
  await select(c, id, 1)
  assert.equal(await c.run(chat + '.activeMessages[0]?.content'), '!')
}

async function restoreReading(c, data) {
  const id = 'chat-reading'
  await prepare(
    c,
    id,
    'chat',
    Array.from({ length: 28 }, (_, index) => ({ role: 'user', content: '借阅清单 ' + index }))
  )
  await select(c, id, 28)
  const panel = '.chat-mode-log'
  await c.see(panel)
  await delay(400)
  const point = 'document.querySelector(".chat-mode-log")'
  await c.run(point + '.scrollTop=525')
  await delay(220)
  data.before = await c.run(point + '.scrollTop')
  assert.ok(data.before >= 500)
  await c.click('.rail-entry[aria-label=待办]')
  await c.wait('!document.querySelector(".chat-mode-log")')
  await c.click('.rail-entry[aria-label=返回首页]')
  await c.see(panel)
  await delay(550)
  data.after = await c.run(point + '.scrollTop')
  assert.ok(Math.abs(data.after - data.before) < 2)
  await c.dump('review-reader')
}

async function treeFocus(c, data) {
  await select(c, 'perf-499', 0)
  const files = 'window.measurement.getFiles()'
  if (await c.run('!!document.querySelector("[aria-label=展开右侧工作区]")'))
    await c.click('[aria-label=展开右侧工作区]')
  await c.wait(files + '.treeRows.length>=50')
  if (await c.run(files + '.treeRows.length===50')) {
    await c.focus('.tree-row[data-tree-index="0"]')
    await c.key('Right')
  }
  await c.wait(files + '.treeRows.length===150')
  await c.run('document.querySelector(".workspace-explorer .browser-panel").scrollTop=65*32')
  const row = '.tree-row[data-tree-index="76"]'
  await c.see(row)
  await c.focus(row)
  const focus = () => c.run('document.activeElement?.dataset.treeIndex??""')
  data.before = await focus()
  assert.equal(data.before, '76')
  c.win.setSize(1280, 550)
  await delay(450)
  data.after = await focus()
  assert.equal(data.after, '76')
  await c.key('Down')
  assert.equal(await focus(), '77')
  await c.dump('review-tree')
}

async function importBatch(c, data) {
  await select(c, 'perf-499', 0)
  const draft = drafts + '.get("perf-499")'
  const paste = async () => {
    const transfer = new DataTransfer()
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 8
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'))
    transfer.items.add(new File([blob], 'cover.png', { type: 'image/png' }))
    transfer.items.add(new File(['分类'], 'list.txt', { type: 'text/plain' }))
    document
      .querySelector('.composer-panel textarea')
      .dispatchEvent(
        new ClipboardEvent('paste', { clipboardData: transfer, bubbles: true, cancelable: true })
      )
  }
  await pauseLocal(
    c,
    '/conversations/perf-499/images',
    'POST',
    'Response',
    () => c.run('(' + paste.toString() + ')()'),
    async () => {
      data.blocked = await c.run(drafts + '.importing.has("perf-499")')
      assert.equal(data.blocked, true)
      await c.run(chat + '.selectConversation("perf-498")')
      await c.wait(chat + '.activeConversationId==="perf-498"')
    }
  )
  await c.wait('!' + drafts + '.importing.has("perf-499")')
  assert.equal(await c.run(drafts + '.get("perf-498").images.length'), 0)
  await select(c, 'perf-499', 0)
  await c.wait('!document.querySelector(".input-notice[role=status]")')
  data.image = await c.run(draft + '.images.some(i=>i.name==="cover.png")')
  data.text = await c.run(draft + '.snapshots.some(i=>i.name==="list.txt")')
  assert.ok(data.blocked && data.image && data.text)
  await c.dump('review-import')
}

export async function reviewRegressions(c) {
  assert.ok(c.port > 10240 && c.port <= 65535 && Number.isInteger(c.port))
  assert.equal(c.app.getPath('userData'), c.dir + '/user')
  assert.match(c.dir, /^\/(private\/)?tmp\/uikana-measure\.[^/]+\/review-[^/]+$/)
  assert.equal((await c.api('/todos')).length, 0)
  const tests = {
    serialRemount,
    disabledDuringUpload: (s, d) => disableSkill(s, d, false),
    disabledDuringSave: (s, d) => disableSkill(s, d, true),
    switchAfterDisable,
    restoreReading,
    treeFocus,
    importBatch
  }
  const failures = []
  for (const [name, check] of Object.entries(tests)) {
    c.milestone(name)
    const data = (c.report.ui[name] = {})
    try {
      if (await c.run('!!document.querySelector(".rail-entry[aria-label=返回首页]")'))
        await c.click('.rail-entry[aria-label=返回首页]')
      await check(c, data)
      data.ok = true
    } catch (error) {
      data.ok = false
      data.reason = error.code || error.name
      data.line = error.stack?.match(/review\.mjs:(\d+):/)?.[1]
      failures.push(name)
    } finally {
      c.save()
    }
  }
  assert.deepEqual(failures, [])
}
