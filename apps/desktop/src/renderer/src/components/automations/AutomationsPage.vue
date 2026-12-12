<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { storeToRefs } from 'pinia'
import {
  ArrowDownUp,
  ArrowLeft,
  Clock,
  CircleAlert,
  MessageSquare,
  Play,
  Plus,
  Repeat,
  Search,
  ShieldAlert,
  Trash2
} from '@lucide/vue'
import {
  automationApi,
  describeSchedule,
  formatDateTime,
  pad,
  weekdayLabels,
  type Automation,
  type AutomationNotify,
  type AutomationPatch,
  type AutomationRun,
  type AutomationRunStatus,
  type AutomationSchedule,
  type RunDays,
  type ScheduleKind
} from '../../lib/scheduleApi'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { useDelayedIndicator, useLatestRequest } from '../../lib/usePending'
import { useChatStore } from '../../stores/chat'
import { useSettingsStore } from '../../stores/settings'

const POLL_MS = 4000
const chat = useChatStore()
const settingsStore = useSettingsStore()
const { folders } = storeToRefs(chat)

const tasks = ref<Automation[]>([])
const runs = ref<AutomationRun[]>([])
const selectedId = ref<string | null>(null)
const query = ref('')
const newestFirst = ref(true)
const loadError = ref('')
const createError = ref('')
const runsError = ref('')
const deleteError = ref('')
const creating = ref(false)
const loading = ref(true)
let readingTasks = false
const showLoading = useDelayedIndicator(loading)
const taskRequest = useLatestRequest()
const runsRequest = useLatestRequest()
const deleteDialog = ref<HTMLElement | null>(null)
const confirmingDelete = ref(false)
const titleInput = ref<HTMLInputElement | null>(null)
const searchInput = ref<HTMLInputElement | null>(null)
let previousRow: HTMLElement | null = null
let selectionVersion = 0
let disposed = false
let readingRuns = false
let timer: ReturnType<typeof setInterval> | undefined
let textSave: ReturnType<typeof setTimeout> | undefined
let wasRunning = new Set<string>()

const frequencyOptions: { value: ScheduleKind; label: string }[] = [
  { value: 'interval', label: '每隔一段时间' },
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
  { value: 'monthly', label: '每月' },
  { value: 'once', label: '仅一次' }
]
const dayOptions: { value: RunDays; label: string }[] = [
  { value: 'everyday', label: '每天' },
  { value: 'weekdays', label: '工作日（周一至周五）' },
  { value: 'weekends', label: '周末（周六、周日）' },
  { value: 'custom', label: '自定义' }
]
const notifyOptions: { value: AutomationNotify; label: string }[] = [
  { value: 'always', label: '每次运行后' },
  { value: 'success', label: '仅成功时' },
  { value: 'error', label: '仅失败时' },
  { value: 'never', label: '不通知' }
]
// 与后端一致：连续失败达到此次数后任务自动暂停。
const MAX_FAILURES = 5
const statusLabels: Record<AutomationRunStatus, string> = {
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已停止'
}

const selected = computed(() => tasks.value.find((task) => task.id === selectedId.value) ?? null)
const visibleTasks = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  const items = tasks.value.filter(
    (task) =>
      !keyword ||
      task.title.toLowerCase().includes(keyword) ||
      task.prompt.toLowerCase().includes(keyword)
  )
  return items.sort((a, b) =>
    newestFirst.value ? b.createdAt - a.createdAt : a.createdAt - b.createdAt
  )
})
const channels = computed(() => settingsStore.channelSettings.channels)
const followedModel = computed(
  () => settingsStore.routeFor('agent')?.model ?? settingsStore.settings.model
)
const projectOptions = computed(() => folders.value.filter((folder) => !folder.missing))

interface TaskDraft extends Pick<
  Automation,
  'id' | 'title' | 'prompt' | 'schedule' | 'folderId' | 'channelId' | 'notify'
> {
  maxRuns: string
  textDirty: boolean
  titleTouched: boolean
  promptTouched: boolean
  checkSchedule: boolean
  checkLimit: boolean
  pending: AutomationPatch | null
  saving: Promise<void> | null
  saveError: string
  action: 'toggle' | 'run' | 'delete' | ''
  actionError: string
}

const edits = reactive(new Map<string, TaskDraft>())
const form = computed(() => edits.get(selectedId.value ?? ''))
const saving = computed(() => !!form.value?.saving)
const showSaving = useDelayedIndicator(saving)
const targetProject = computed(() =>
  form.value?.folderId
    ? (projectOptions.value.find((folder) => folder.id === form.value?.folderId)?.name ??
      '未分组（原项目不可用）')
    : '未分组'
)
const textIssue = computed(() => {
  if (!form.value?.title.trim()) return '请填写任务名称。'
  if (selected.value?.enabled && !form.value.prompt.trim()) return '已启用的任务需要填写描述。'
  return ''
})
const showTextIssue = computed(() => {
  const draft = form.value
  return (
    draft && (!draft.title.trim() ? draft.titleTouched : draft.promptTouched) && textIssue.value
  )
})
const scheduleIssue = computed(() => {
  const schedule = form.value?.schedule
  if (!schedule) return ''
  if (schedule.kind === 'interval') {
    const minutes = schedule.intervalMinutes
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > 10080)
      return '运行间隔应为 1 到 10080 的整数。'
    if (schedule.window && (!schedule.window.start || !schedule.window.end))
      return '请补全运行时段。'
  }
  if (schedule.kind === 'monthly') {
    const day = schedule.dayOfMonth
    if (!Number.isInteger(day) || day < 1 || day > 31) return '每月运行日应为 1 到 31 的整数。'
  }
  if (schedule.kind === 'once' && schedule.at === null) return '请填写有效的运行时间。'
  if (['daily', 'weekly', 'monthly'].includes(schedule.kind) && !schedule.time)
    return '请填写运行时间。'
  return ''
})
const limitValue = computed(() => form.value?.maxRuns.normalize('NFKC').trim() ?? '')
const limitInvalid = computed(() => {
  const value = limitValue.value
  return !!value && (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 100000)
})
const targetChanged = computed(
  () =>
    selected.value?.prompt !== form.value?.prompt ||
    selected.value?.folderId !== form.value?.folderId ||
    selected.value?.channelId !== form.value?.channelId
)
const canRun = computed(
  () =>
    !!form.value?.prompt.trim() &&
    !textIssue.value &&
    !scheduleIssue.value &&
    !limitInvalid.value &&
    !form.value.saveError &&
    !form.value.action
)

useDialogFocus(deleteDialog, confirmingDelete, cancelDelete)

// 任务对象来自 Vue 响应式代理，structuredClone 无法复制代理，按纯 JSON 深拷贝。
function cloneSchedule(schedule: AutomationSchedule): AutomationSchedule {
  return JSON.parse(JSON.stringify(schedule)) as AutomationSchedule
}

function newDraft(task: Automation): TaskDraft {
  return {
    id: task.id,
    title: task.title,
    prompt: task.prompt,
    schedule: cloneSchedule(task.schedule),
    maxRuns: task.maxRuns?.toString() ?? '',
    folderId: task.folderId,
    channelId: task.channelId,
    notify: task.notify,
    textDirty: false,
    titleTouched: false,
    promptTouched: false,
    checkSchedule: false,
    checkLimit: false,
    pending: null,
    saving: null,
    saveError: '',
    action: '',
    actionError: ''
  }
}

function releaseDraft(draft: TaskDraft): void {
  if (
    draft.id !== selectedId.value &&
    !draft.pending &&
    !draft.textDirty &&
    !draft.checkSchedule &&
    !draft.checkLimit &&
    !draft.action &&
    !draft.actionError
  ) {
    edits.delete(draft.id)
  }
}

function invalidateTasks(): void {
  taskRequest.cancel()
  readingTasks = false
  loading.value = false
}

function replaceTask(task: Automation): void {
  invalidateTasks()
  const index = tasks.value.findIndex((item) => item.id === task.id)
  if (index >= 0 && tasks.value[index].updatedAt <= task.updatedAt)
    tasks.value.splice(index, 1, task)
}

async function loadTasks(): Promise<void> {
  if (readingTasks || disposed) return
  const signal = taskRequest.begin()
  readingTasks = true
  try {
    const items = await automationApi.list()
    if (signal.aborted) return
    const running = new Set(items.filter((task) => task.running).map((task) => task.id))
    const finished = [...wasRunning].some((id) => !running.has(id))
    wasRunning = running
    tasks.value = items
    loadError.value = ''
    if (selectedId.value && !selected.value) selectTask(null)
    if (finished) {
      void chat.loadChatHistory()
      void loadRuns()
    }
  } catch (error) {
    if (!signal.aborted) loadError.value = (error as Error).message
  } finally {
    if (!signal.aborted) {
      readingTasks = false
      loading.value = false
    }
  }
}

async function loadRuns(): Promise<void> {
  const id = selectedId.value
  if (!id || readingRuns || disposed) return
  const signal = runsRequest.begin()
  readingRuns = true
  try {
    const items = await automationApi.runs(id)
    if (signal.aborted || selectedId.value !== id) return
    runs.value = items
    runsError.value = ''
  } catch (error) {
    if (!signal.aborted && selectedId.value === id) runsError.value = (error as Error).message
  } finally {
    if (!signal.aborted) readingRuns = false
  }
}

async function createTask(): Promise<void> {
  if (creating.value) return
  const version = selectionVersion
  const trigger = document.activeElement
  creating.value = true
  createError.value = ''
  try {
    const task = await automationApi.create({ title: `定时任务 ${tasks.value.length + 1}` })
    if (disposed) return
    invalidateTasks()
    if (!tasks.value.some((item) => item.id === task.id)) tasks.value.unshift(task)
    if (
      selectionVersion === version &&
      !confirmingDelete.value &&
      (document.activeElement === trigger || document.activeElement === document.body)
    )
      selectTask(task.id)
  } catch (error) {
    createError.value = (error as Error).message
    invalidateTasks()
    await loadTasks()
  } finally {
    creating.value = false
  }
}

async function persist(draft: TaskDraft): Promise<void> {
  while (draft.pending) {
    const patch = draft.pending
    try {
      const task = await automationApi.update(draft.id, patch)
      replaceTask(task)
      for (const key of Object.keys(patch) as (keyof AutomationPatch)[]) {
        if (draft.pending[key] === patch[key]) delete draft.pending[key]
      }
      if (!Object.keys(draft.pending).length) draft.pending = null
    } catch (error) {
      if (draft.pending !== patch) continue
      draft.saveError = (error as Error).message
      invalidateTasks()
      void loadTasks()
      break
    }
  }
  draft.saving = null
  releaseDraft(draft)
}

function save(patch: AutomationPatch): void {
  const draft = form.value
  if (!draft) return
  draft.pending = { ...draft.pending, ...patch }
  retrySave()
}

function retrySave(): void {
  const draft = form.value
  if (!draft?.pending || draft.saving) return
  draft.saveError = ''
  draft.saving = persist(draft)
}

function saveText(event: Event): void {
  const draft = form.value
  if (!draft || (event instanceof InputEvent && event.isComposing)) return
  draft.textDirty = true
  clearTimeout(textSave)
  textSave = setTimeout(() => {
    if (form.value === draft) flushText()
  }, 500)
}

function flushText(): void {
  clearTimeout(textSave)
  textSave = undefined
  const draft = form.value
  if (!draft?.textDirty || textIssue.value) return
  draft.textDirty = false
  save({ title: draft.title.trim(), prompt: draft.prompt })
}

function finishText(field: 'title' | 'prompt'): void {
  const draft = form.value
  if (!draft) return
  if (field === 'title') {
    draft.titleTouched = true
    draft.title = draft.title.trim()
  } else draft.promptTouched = true
  flushText()
}

function saveSchedule(): void {
  const draft = form.value
  if (!draft) return
  draft.checkSchedule = !!scheduleIssue.value
  if (!draft.checkSchedule) save({ schedule: cloneSchedule(draft.schedule) })
}

function setKind(kind: ScheduleKind): void {
  const draft = form.value
  if (!draft || !selected.value) return
  if (scheduleIssue.value)
    draft.schedule = cloneSchedule(draft.pending?.schedule ?? selected.value.schedule)
  draft.schedule.kind = kind
  if (kind === 'once' && draft.schedule.at === null) {
    const next = new Date()
    next.setMinutes(0, 0, 0)
    next.setHours(next.getHours() + 1)
    draft.schedule.at = next.getTime()
  }
  saveSchedule()
}

function toggleWindow(): void {
  const schedule = form.value?.schedule
  if (!schedule) return
  schedule.window = schedule.window ? null : { start: '09:00', end: '18:00' }
  saveSchedule()
}

function toggleDay(list: number[], day: number): void {
  const index = list.indexOf(day)
  if (index >= 0) {
    if (list.length === 1) return
    list.splice(index, 1)
  } else {
    list.push(day)
    list.sort()
  }
  saveSchedule()
}

function setDays(days: RunDays): void {
  const schedule = form.value?.schedule
  if (!schedule) return
  schedule.days = days
  if (days === 'custom' && !schedule.customDays.length) schedule.customDays = [0, 1, 2, 3, 4]
  saveSchedule()
}

const onceValue = computed({
  get(): string {
    const at = form.value?.schedule.at
    if (at == null) return ''
    const date = new Date(at)
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
  },
  set(value: string) {
    if (!form.value) return
    const ms = new Date(value).getTime()
    form.value.schedule.at = ms >= 0 ? ms : null
  }
})

function saveMaxRuns(): void {
  const draft = form.value
  if (!draft) return
  draft.checkLimit = limitInvalid.value
  if (draft.checkLimit) return
  const value = limitValue.value ? Number(limitValue.value) : null
  draft.maxRuns = value?.toString() ?? ''
  save({ maxRuns: value })
}

function resetDraft(): void {
  const task = selected.value
  const draft = form.value
  if (!task || !draft || draft.saving || draft.action) return
  clearTimeout(textSave)
  edits.set(task.id, newDraft(task))
  titleInput.value?.focus()
}

function confirmDelete(event: MouseEvent): void {
  if (!form.value || form.value.action || confirmingDelete.value) return
  if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus()
  deleteError.value = ''
  confirmingDelete.value = true
}

function cancelDelete(): void {
  if (form.value?.action !== 'delete') confirmingDelete.value = false
}

async function perform(action: 'toggle' | 'run' | 'delete'): Promise<void> {
  const task = selected.value
  const draft = form.value
  if (!task || !draft || draft.action || confirmingDelete.value !== (action === 'delete')) return
  const pausing = action === 'toggle' && task.enabled
  if (action !== 'delete' && !pausing && !canRun.value) return
  if (action === 'run' && task.running) return
  const version = selectionVersion
  const trigger = document.activeElement
  flushText()
  draft.action = action
  draft.actionError = ''
  deleteError.value = ''
  try {
    await draft.saving
    if (disposed || selectionVersion !== version || selected.value?.id !== task.id) return
    if (action === 'delete') {
      await automationApi.remove(task.id)
      invalidateTasks()
      tasks.value = tasks.value.filter((item) => item.id !== task.id)
      edits.delete(task.id)
      if (!disposed && selectedId.value === task.id) selectTask(null)
      return
    }
    if (draft.pending && !pausing) return
    if (!pausing && targetChanged.value) {
      draft.actionError = '任务内容或执行目标已变更，请核对后再操作。'
      return
    }
    if (action === 'toggle') {
      if (selected.value.enabled !== task.enabled) return
      replaceTask(await automationApi.update(task.id, { enabled: !task.enabled }))
      if (pausing && form.value === draft && !draft.saveError) flushText()
      return
    }
    if (selected.value.running) return
    const run = await automationApi.run(task.id)
    if (disposed) return
    const current = tasks.value.find((item) => item.id === task.id)
    if (current) replaceTask({ ...current, running: true })
    if (selectedId.value === task.id) {
      runsRequest.cancel()
      readingRuns = false
      runs.value = [run, ...runs.value.filter((item) => item.id !== run.id)]
      runsError.value = ''
    }
    wasRunning.add(task.id)
    void loadTasks()
    void chat.loadChatHistory()
  } catch (error) {
    if (action === 'delete') deleteError.value = (error as Error).message
    else
      draft.actionError =
        (action === 'run' ? '启动失败，' : '启停失败，') + (error as Error).message
    invalidateTasks()
    await loadTasks()
  } finally {
    draft.action = ''
    releaseDraft(draft)
    await nextTick()
    if (
      !disposed &&
      selectionVersion === version &&
      trigger instanceof HTMLElement &&
      trigger.isConnected &&
      document.activeElement === document.body &&
      !document.querySelector('[aria-modal="true"]')
    )
      trigger.focus({ preventScroll: true })
  }
}

async function openRun(run: AutomationRun): Promise<void> {
  const version = selectionVersion
  if (!chat.conversations.some((item) => item.id === run.conversationId)) {
    await chat.loadChatHistory()
  }
  if (!disposed && version === selectionVersion) chat.selectConversation(run.conversationId)
}

function selectTask(id: string | null, event?: MouseEvent): void {
  if (selectedId.value === id) return
  const previous = form.value
  if (selected.value) flushText()
  else clearTimeout(textSave)
  const version = ++selectionVersion
  confirmingDelete.value = false
  selectedId.value = id
  if (previous) releaseDraft(previous)
  if (id && selected.value && !edits.has(id)) edits.set(id, newDraft(selected.value))
  runsRequest.cancel()
  readingRuns = false
  runs.value = []
  runsError.value = ''
  void loadRuns()
  if (id) previousRow = event?.currentTarget instanceof HTMLElement ? event.currentTarget : null
  void nextTick(() => {
    if (disposed || version !== selectionVersion || document.querySelector('[aria-modal="true"]'))
      return
    if (id) titleInput.value?.focus()
    else if (previousRow?.isConnected) previousRow.focus()
    else searchInput.value?.focus()
  })
}

function editStatus(id: string): string {
  const draft = edits.get(id)
  if (draft?.saveError) return '保存失败'
  if (draft?.actionError) return '操作失败'
  if (draft?.pending) return '正在保存…'
  if (draft?.textDirty || draft?.checkLimit || draft?.checkSchedule) return '有未保存的修改'
  return ''
}

function taskStatus(task: Automation): string {
  if (task.running) return '运行中…'
  if (task.enabled && task.nextRunAt) return `下次 ${formatDateTime(task.nextRunAt)}`
  if (task.maxRuns && task.runCount >= task.maxRuns) return `已完成 ${task.runCount} 次`
  if (task.failureCount >= MAX_FAILURES) return '连续失败，已暂停'
  return '未启用'
}

onMounted(() => {
  void loadTasks()
  void settingsStore.loadChannels().catch(() => {})
  timer = setInterval(() => {
    void loadTasks()
    if (selected.value?.running || runs.value.some((run) => run.status === 'running')) {
      void loadRuns()
    }
  }, POLL_MS)
})

onBeforeUnmount(() => {
  disposed = true
  flushText()
  if (timer) clearInterval(timer)
})
</script>

<template>
  <section class="automations-page" :class="{ 'editing-task': !!selected && !!form }">
    <aside class="task-panel">
      <header class="panel-head" data-window-drag><h1>定时任务</h1></header>
      <button
        type="button"
        class="create"
        :disabled="creating"
        @click="$event.detail < 2 && createTask()"
      >
        <Plus :size="16" />创建定时任务
      </button>
      <div class="filter">
        <label class="search">
          <Search :size="14" />
          <input ref="searchInput" v-model="query" placeholder="搜索任务" aria-label="搜索任务" />
        </label>
        <button
          type="button"
          class="icon"
          :title="newestFirst ? '最近创建在前' : '最早创建在前'"
          :aria-label="newestFirst ? '最近创建在前' : '最早创建在前'"
          @click="newestFirst = !newestFirst"
        >
          <ArrowDownUp :size="15" />
        </button>
      </div>
      <p v-if="loadError" class="panel-error" role="alert">{{ loadError }}</p>

      <p v-if="createError" class="panel-error" role="alert">创建失败，{{ createError }}</p>
      <p v-if="!tasks.length && showLoading" role="status">正在读取定时任务…</p>
      <div v-if="!tasks.length && !loading && !loadError" class="panel-empty">
        <span class="empty-icon"><Clock :size="18" /></span>
        <strong>还没有定时任务</strong>
        <p>让 Uikana 定期执行检查、汇总与跟进工作，也可以在会话里让 Agent 创建。</p>
        <button
          type="button"
          class="create small"
          :disabled="creating"
          @click="$event.detail < 2 && createTask()"
        >
          <Plus :size="15" />新建定时任务
        </button>
      </div>

      <ul v-if="tasks.length" class="task-list">
        <li v-for="task in visibleTasks" :key="task.id">
          <button
            type="button"
            class="task-row"
            :class="{ active: task.id === selectedId }"
            :aria-current="task.id === selectedId ? 'true' : undefined"
            @click="selectTask(task.id, $event)"
          >
            <span class="task-dot" :class="{ on: task.enabled, running: task.running }" />
            <span class="task-text">
              <strong>{{ task.title }}</strong>
              <small>{{ taskStatus(task) }}</small>
              <small v-if="editStatus(task.id)">{{ editStatus(task.id) }}</small>
            </span>
          </button>
          <p v-if="task.id === selectedId && runsError" class="panel-error" role="alert">
            运行记录读取失败，{{ runsError }}
            <button type="button" class="ghost" @click="loadRuns">重试</button>
          </p>
          <ul v-if="task.id === selectedId && runs.length" class="run-list">
            <li v-for="run in runs" :key="run.id">
              <button type="button" class="run-row" @click="openRun(run)">
                <MessageSquare :size="13" />
                <span>{{ formatDateTime(run.startedAt) }}</span>
                <small :class="`status-${run.status}`">{{ statusLabels[run.status] }}</small>
              </button>
            </li>
          </ul>
        </li>
        <li v-if="!visibleTasks.length" class="no-match">没有匹配的任务</li>
      </ul>
    </aside>

    <main v-if="!selected || !form" class="intro" data-window-drag>
      <div class="intro-body">
        <span class="intro-icon"><Clock :size="26" /></span>
        <h2>把重复的工作交给定时任务</h2>
        <p class="lead">
          按你设定的时间，让 Agent 自动执行工作，并将过程和结果保存在会话里。执行时需要 Uikana
          保持运行，且模型与所需工具可用。
        </p>
        <ul>
          <li>
            <Clock :size="18" />
            <div>
              <strong>按间隔、日期或指定次数运行</strong>
              <p>支持固定间隔、每天、每周、每月，也可以指定时间只运行一次，或设置最多运行几次。</p>
            </div>
          </li>
          <li>
            <MessageSquare :size="18" />
            <div>
              <strong>结果保存在会话里</strong>
              <p>每次运行都会在所选项目下新建一个结果会话，可以在左侧运行记录或项目里打开查看。</p>
            </div>
          </li>
          <li>
            <Repeat :size="18" />
            <div>
              <strong>在结果会话里，继续迭代任务</strong>
              <p>任务结束不是终点。直接在结果会话里追问，或回到这里调整任务描述和运行频率。</p>
            </div>
          </li>
        </ul>
        <button
          type="button"
          class="create inline"
          :disabled="creating"
          @click="$event.detail < 2 && createTask()"
        >
          <Plus :size="16" />新建定时任务
        </button>
      </div>
    </main>

    <main v-else :key="selected.id" class="editor">
      <header class="editor-bar" data-window-drag>
        <button type="button" class="back" @click="selectTask(null)">
          <ArrowLeft :size="15" />定时任务
        </button>
        <Clock :size="16" class="title-icon" />
        <input
          ref="titleInput"
          v-model="form.title"
          :readonly="!!form.action"
          :aria-invalid="form.titleTouched && !form.title.trim()"
          :aria-describedby="
            form.titleTouched && !form.title.trim() ? 'task-text-error' : undefined
          "
          class="title-input"
          aria-label="任务名称"
          maxlength="120"
          @input="saveText"
          @blur="finishText('title')"
        />
        <button
          :disabled="!!form.action"
          type="button"
          class="icon"
          title="删除任务"
          aria-label="删除任务"
          @click="confirmDelete"
        >
          <Trash2 :size="15" />
        </button>
      </header>
      <Teleport to="body">
        <div v-if="confirmingDelete" class="delete-overlay">
          <div
            ref="deleteDialog"
            class="confirm-delete"
            role="alertdialog"
            aria-modal="true"
            aria-label="确认删除定时任务"
            aria-describedby="task-delete-description"
            tabindex="-1"
          >
            <span id="task-delete-description">
              删除「{{
                form.title.trim() || selected.title
              }}」及其运行记录？任务如在运行也会停止，此操作无法撤销。
            </span>
            <p v-if="deleteError" class="panel-error" role="alert">{{ deleteError }}</p>
            <div>
              <button
                type="button"
                class="ghost"
                :aria-disabled="!!form.action"
                @click="cancelDelete"
              >
                取消
              </button>
              <button
                type="button"
                class="danger"
                :aria-disabled="!!form.action"
                @click="perform('delete')"
              >
                {{ form.action ? '删除中…' : '确认删除' }}
              </button>
            </div>
          </div>
        </div>
      </Teleport>

      <div class="editor-body" :inert="!!form.action">
        <section class="compose">
          <span class="section-label">任务编写</span>
          <div class="hint-card">
            <strong>手动编写时，只写任务本身</strong>
            <p>
              例：检查当前项目新增的 TODO
              与失败的测试，把需要处理的问题整理成清单，并标出优先级；没有变化就只回复"无新增"。
            </p>
          </div>
          <textarea
            v-model="form.prompt"
            class="prompt"
            placeholder="写下 Agent 每次运行要完成的工作…"
            aria-label="任务描述"
            :aria-invalid="form.promptTouched && selected.enabled && !form.prompt.trim()"
            :aria-describedby="
              form.promptTouched && selected.enabled && !form.prompt.trim()
                ? 'task-text-error'
                : undefined
            "
            maxlength="20000"
            @input="saveText"
            @blur="finishText('prompt')"
          />
        </section>

        <aside class="config">
          <header>配置</header>
          <div class="config-scroll">
            <div class="row switch-row">
              <div>
                <strong>启用</strong>
                <small>{{
                  selected.enabled
                    ? selected.nextRunAt
                      ? `下次运行：${formatDateTime(selected.nextRunAt)}`
                      : '已启用'
                    : selected.maxRuns && selected.runCount >= selected.maxRuns
                      ? `已运行 ${selected.runCount} 次，达到上限；提高上限后可再次启用`
                      : selected.failureCount >= MAX_FAILURES
                        ? `已连续失败 ${selected.failureCount} 次，任务已暂停；处理后可重新启用`
                        : form.title.trim() && form.prompt.trim()
                          ? '开启后按运行频率自动执行'
                          : '补全任务名称和任务描述后方可启用'
                }}</small>
              </div>
              <button
                type="button"
                class="switch"
                role="switch"
                :aria-checked="selected.enabled"
                aria-describedby="task-target task-permission"
                aria-label="启用任务"
                :disabled="!!form.action || (!selected.enabled && !canRun)"
                @keydown.enter="$event.repeat && $event.preventDefault()"
                @click="$event.detail < 2 && perform('toggle')"
              />
            </div>

            <label class="field">
              <span>运行频率</span>
              <select
                :value="form.schedule.kind"
                @change="setKind(($event.target as HTMLSelectElement).value as ScheduleKind)"
              >
                <option
                  v-for="option in frequencyOptions"
                  :key="option.value"
                  :value="option.value"
                >
                  {{ option.label }}
                </option>
              </select>
            </label>

            <template v-if="form.schedule.kind === 'interval'">
              <label class="field">
                <span>运行间隔（分钟）</span>
                <div class="suffix-input">
                  <input
                    v-model.number="form.schedule.intervalMinutes"
                    type="number"
                    min="1"
                    max="10080"
                    @change="saveSchedule"
                  />
                  <em>分钟一次</em>
                </div>
              </label>
              <div class="row switch-row">
                <div>
                  <strong>仅在每日时段内运行</strong>
                  <small>关闭则全天按间隔运行</small>
                </div>
                <button
                  type="button"
                  class="switch"
                  role="switch"
                  :aria-checked="!!form.schedule.window"
                  aria-label="仅在每日时段内运行"
                  @click="toggleWindow"
                />
              </div>
              <div v-if="form.schedule.window" class="time-pair">
                <input
                  v-model="form.schedule.window.start"
                  type="time"
                  aria-label="开始时间"
                  @change="saveSchedule"
                />
                <span>至</span>
                <input
                  v-model="form.schedule.window.end"
                  type="time"
                  aria-label="结束时间"
                  @change="saveSchedule"
                />
              </div>
            </template>

            <label v-if="['daily', 'weekly', 'monthly'].includes(form.schedule.kind)" class="field">
              <span>运行时间</span>
              <input v-model="form.schedule.time" type="time" @change="saveSchedule" />
            </label>

            <div v-if="form.schedule.kind === 'weekly'" class="field">
              <span>每周的哪几天</span>
              <div class="day-chips">
                <button
                  v-for="(label, day) in weekdayLabels"
                  :key="day"
                  type="button"
                  :class="{ active: form.schedule.weekdays.includes(day) }"
                  :aria-pressed="form.schedule.weekdays.includes(day)"
                  @click="toggleDay(form.schedule.weekdays, day)"
                >
                  {{ label }}
                </button>
              </div>
            </div>

            <label v-if="form.schedule.kind === 'monthly'" class="field">
              <span>每月第几日</span>
              <div class="suffix-input">
                <input
                  v-model.number="form.schedule.dayOfMonth"
                  type="number"
                  min="1"
                  max="31"
                  @change="saveSchedule"
                />
                <em>日（超出当月取月末）</em>
              </div>
            </label>

            <label v-if="form.schedule.kind === 'once'" class="field">
              <span>运行时间</span>
              <input v-model="onceValue" type="datetime-local" @change="saveSchedule" />
            </label>

            <template v-if="['interval', 'daily'].includes(form.schedule.kind)">
              <label class="field inline-field">
                <span>运行日</span>
                <select
                  :value="form.schedule.days"
                  @change="setDays(($event.target as HTMLSelectElement).value as RunDays)"
                >
                  <option v-for="option in dayOptions" :key="option.value" :value="option.value">
                    {{ option.label }}
                  </option>
                </select>
              </label>
              <div v-if="form.schedule.days === 'custom'" class="day-chips">
                <button
                  v-for="(label, day) in weekdayLabels"
                  :key="day"
                  type="button"
                  :class="{ active: form.schedule.customDays.includes(day) }"
                  :aria-pressed="form.schedule.customDays.includes(day)"
                  @click="toggleDay(form.schedule.customDays, day)"
                >
                  {{ label }}
                </button>
              </div>
            </template>

            <label class="field">
              <span>运行次数上限</span>
              <div class="suffix-input">
                <input
                  v-model="form.maxRuns"
                  type="text"
                  inputmode="numeric"
                  :aria-invalid="form.checkLimit && limitInvalid"
                  :aria-describedby="
                    form.checkLimit && limitInvalid ? 'task-limit-error' : undefined
                  "
                  placeholder="不限"
                  @change="saveMaxRuns"
                />
                <em>次后停止</em>
              </div>
              <small
                v-if="form.checkLimit && limitInvalid"
                id="task-limit-error"
                class="field-error"
                role="alert"
              >
                请填写 1 到 100000 的整数，或留空。
              </small>
              <small
                >留空表示不限次。按实际执行次数计（成功 /
                失败都算），达到上限后任务自动停用。</small
              >
            </label>

            <label class="field">
              <span>模型</span>
              <select
                :value="form.channelId ?? ''"
                @change="
                  ((form.channelId = ($event.target as HTMLSelectElement).value || null),
                  save({ channelId: form.channelId }))
                "
              >
                <option value="">沿用模型设置 · {{ followedModel }}</option>
                <option value="default">默认模型 · {{ settingsStore.settings.model }}</option>
                <option
                  v-for="channel in channels"
                  :key="channel.id"
                  :value="channel.id"
                  :disabled="!channel.hasCredential"
                >
                  {{ channel.title }} · {{ channel.model
                  }}{{ channel.hasCredential ? '' : '（缺少凭据）' }}
                </option>
              </select>
            </label>

            <label class="field">
              <span>系统通知</span>
              <select v-model="form.notify" @change="save({ notify: form.notify })">
                <option v-for="option in notifyOptions" :key="option.value" :value="option.value">
                  {{ option.label }}
                </option>
              </select>
            </label>

            <label class="field">
              <span>项目</span>
              <select
                :value="form.folderId ?? ''"
                @change="
                  ((form.folderId = ($event.target as HTMLSelectElement).value || null),
                  save({ folderId: form.folderId }))
                "
              >
                <option value="">不指定（结果放在未分组）</option>
                <option v-for="folder in projectOptions" :key="folder.id" :value="folder.id">
                  {{ folder.name }}
                </option>
              </select>
            </label>

            <p id="task-permission" class="warning">
              <ShieldAlert :size="15" />
              <span
                >此任务将以完全自动权限无人值守运行，可自主读写文件、执行命令。请确认任务内容安全可信。</span
              >
            </p>
            <p v-if="!scheduleIssue" class="schedule-summary">
              {{ describeSchedule(form.schedule) }}
            </p>
          </div>
        </aside>
      </div>
      <footer class="editor-footer">
        <p v-if="showTextIssue" id="task-text-error" class="form-error" role="alert">
          {{ textIssue }}
        </p>
        <p v-if="form.checkSchedule && scheduleIssue" class="form-error" role="alert">
          {{ scheduleIssue }}
        </p>
        <p v-if="form.saveError" class="form-error" role="alert">
          <CircleAlert :size="14" />未保存，{{ form.saveError }}
          <button
            type="button"
            class="ghost"
            :disabled="!!form.action || !!scheduleIssue || limitInvalid || !!textIssue"
            @click="retrySave"
          >
            重试
          </button>
        </p>
        <p v-if="form.actionError" class="form-error" role="alert">{{ form.actionError }}</p>
        <button
          v-if="form.saveError || (form.actionError && targetChanged)"
          type="button"
          class="ghost"
          :disabled="!!form.action || saving"
          @click="resetDraft"
        >
          放弃修改并恢复已保存内容
        </button>
        <small v-if="form.action === 'toggle' || showSaving" role="status">正在保存…</small>
        <small id="task-target">
          完全自动 · 可读写文件、执行命令
          <span :title="targetProject">项目 · {{ targetProject }}</span>
        </small>
        <button
          type="button"
          class="run-once"
          aria-describedby="task-target task-permission"
          :disabled="!canRun || selected.running"
          @keydown.enter="$event.repeat && $event.preventDefault()"
          @click="$event.detail < 2 && perform('run')"
        >
          <Play :size="14" />{{
            selected.running ? '运行中…' : form.action === 'run' ? '正在启动…' : '运行一次'
          }}
        </button>
      </footer>
    </main>
  </section>
</template>

<style scoped>
.automations-page {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  container-type: inline-size;
  background: var(--ui-bg);
  color: var(--ui-text);
}

/* ---- 左侧任务列表 ---- */
.task-panel {
  display: flex;
  width: 300px;
  flex: 0 0 300px;
  min-height: 0;
  flex-direction: column;
  gap: 10px;
  padding: 0 14px 14px;
  border-right: 1px solid var(--ui-border);
}
.panel-head {
  display: flex;
  align-items: center;
  height: 52px;
  padding-left: 6px;
}
.panel-head h1 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.create {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 40px;
  border: 0;
  border-radius: 6px;
  background: var(--ui-text);
  color: var(--ui-bg);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}
.create:disabled {
  opacity: 0.6;
  cursor: default;
}
.create.small {
  height: 36px;
  padding: 0 14px;
  font-size: 13px;
}
.create.inline {
  justify-self: start;
  height: 38px;
  padding: 0 16px;
}
.filter {
  display: flex;
  gap: 6px;
}
.search {
  display: flex;
  flex: 1;
  min-width: 0;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 10px;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.05);
  color: rgba(var(--ui-text-rgb), 0.5);
}
.search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  font-size: 13px;
  outline: none;
}
.icon,
.ghost,
.danger {
  display: inline-grid;
  place-items: center;
  height: 30px;
  min-width: 30px;
  padding: 0 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
  cursor: pointer;
}
.filter .icon {
  height: 34px;
  min-width: 34px;
}
.icon:hover,
.ghost:hover {
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-text);
}
.danger {
  background: var(--ui-danger);
  color: #fff;
}
.panel-error {
  margin: 0;
  color: var(--ui-danger);
  font-size: 12px;
}
.panel-empty {
  display: grid;
  justify-items: center;
  gap: 8px;
  margin-top: 40px;
  text-align: center;
}
.panel-empty p {
  margin: 0 0 8px;
  color: rgba(var(--ui-text-rgb), 0.55);
  font-size: 13px;
  line-height: 20px;
}
.empty-icon,
.intro-icon {
  display: grid;
  width: 36px;
  height: 36px;
  place-items: center;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: rgba(var(--ui-text-rgb), 0.6);
}
.task-list,
.run-list {
  margin: 0;
  padding: 0;
  list-style: none;
}
.task-list {
  display: grid;
  align-content: start;
  gap: 2px;
  min-height: 0;
  overflow-y: auto;
}
.task-row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}
.task-row:hover {
  background: rgba(var(--ui-text-rgb), 0.04);
}
.task-row.active {
  background: rgba(var(--ui-text-rgb), 0.07);
}
.task-dot {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  border-radius: 999px;
  background: rgba(var(--ui-text-rgb), 0.25);
}
.task-dot.on {
  background: #22c55e;
}
.task-dot.running {
  background: #3b82f6;
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.25);
}
.task-text {
  display: grid;
  min-width: 0;
  gap: 2px;
}
.task-text strong {
  overflow: hidden;
  font-size: 14px;
  font-weight: 400;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-text small {
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 12px;
}
.run-list {
  display: grid;
  gap: 1px;
  padding: 2px 0 6px 22px;
}
.run-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 5px 8px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.7);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.run-row:hover {
  background: rgba(var(--ui-text-rgb), 0.05);
  color: var(--ui-text);
}
.run-row small {
  margin-left: auto;
  color: rgba(var(--ui-text-rgb), 0.5);
}
.run-row small.status-failed {
  color: var(--ui-danger);
}
.run-row small.status-running {
  color: #3b82f6;
}
.no-match {
  padding: 12px;
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 13px;
}

/* ---- 介绍页 ---- */
.intro {
  display: flex;
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  justify-content: center;
  padding: 72px 32px;
}
.intro-body {
  display: grid;
  align-content: start;
  gap: 18px;
  width: min(100%, 640px);
}
.intro-icon {
  width: 42px;
  height: 42px;
}
.intro h2 {
  margin: 4px 0 0;
  font-size: 24px;
  font-weight: 600;
}
.lead {
  margin: 0;
  color: rgba(var(--ui-text-rgb), 0.65);
  font-size: 15px;
  line-height: 24px;
}
.intro ul {
  display: grid;
  gap: 18px;
  margin: 10px 0 12px;
  padding: 0;
  list-style: none;
}
.intro li {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr);
  gap: 12px;
  color: rgba(var(--ui-text-rgb), 0.6);
}
.intro li strong {
  color: var(--ui-text);
  font-size: 15px;
  font-weight: 500;
}
.intro li p {
  margin: 6px 0 0;
  font-size: 14px;
  line-height: 22px;
}

/* ---- 编辑页 ---- */
.editor {
  display: grid;
  flex: 1;
  grid-template-columns: minmax(0, 1fr) 340px;
  grid-template-rows: auto minmax(0, 1fr) auto;
  min-width: 0;
  min-height: 0;
}
.editor-bar {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 52px;
  padding: 0 16px 0 20px;
  flex: 0 0 auto;
}
.back {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  white-space: nowrap;
  gap: 6px;
  border: 0;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
  cursor: pointer;
}
.back:hover {
  color: var(--ui-text);
}
.title-icon {
  color: rgba(var(--ui-text-rgb), 0.8);
}
.title-input {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  font-size: 15px;
  font-weight: 600;
  outline: none;
}
.title-input:hover,
.title-input:focus {
  border-color: var(--ui-border);
}
.delete-overlay {
  position: fixed;
  z-index: 500;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 16px;
  background: rgb(0 0 0 / 30%);
}
.confirm-delete {
  display: grid;
  gap: 12px;
  width: min(100%, 360px);
  max-height: 80vh;
  overflow: auto;
  padding: 16px;
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-bg);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.confirm-delete > div {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
}
.confirm-delete button[aria-disabled='true'],
.switch:disabled {
  opacity: 0.55;
  cursor: default;
}
.editor-body {
  display: contents;
}
.compose {
  grid-row: 2 / 4;
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 10px;
  padding: 6px 20px 20px;
}
.section-label {
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
}
.hint-card {
  padding: 14px 16px;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.035);
}
.hint-card strong {
  font-size: 14px;
  font-weight: 500;
}
.hint-card p {
  margin: 6px 0 0;
  color: rgba(var(--ui-text-rgb), 0.55);
  font-size: 13px;
  line-height: 20px;
}
.prompt {
  flex: 1;
  min-height: 200px;
  padding: 14px 16px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.035);
  color: var(--ui-text);
  font: inherit;
  font-size: 14px;
  line-height: 22px;
  resize: none;
  outline: none;
}
.prompt:focus {
  border-color: var(--ui-border);
}
.config {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  border-left: 1px solid var(--ui-border);
}
.config > header {
  padding: 14px 18px 10px;
  font-size: 15px;
  font-weight: 600;
}
.config-scroll {
  display: grid;
  flex: 1;
  align-content: start;
  gap: 18px;
  min-height: 0;
  overflow-y: auto;
  padding: 4px 18px 18px;
}
.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.switch-row strong,
.field > span {
  font-size: 14px;
  font-weight: 500;
}
.switch-row small,
.field small {
  display: block;
  margin-top: 4px;
  color: rgba(var(--ui-text-rgb), 0.5);
  font-size: 12px;
  line-height: 18px;
}
.switch {
  position: relative;
  width: 36px;
  height: 20px;
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: rgba(var(--ui-text-rgb), 0.15);
  cursor: pointer;
  transition: background 150ms ease;
}
.switch::after {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 999px;
  background: var(--ui-bg);
  content: '';
  transition: transform 150ms ease;
}
.switch[aria-checked='true'] {
  background: var(--ui-text);
}
.switch[aria-checked='true']::after {
  transform: translateX(16px);
}
.field {
  min-width: 0;
  display: grid;
  gap: 8px;
}
.inline-field {
  grid-template-columns: auto minmax(0, 190px);
  align-items: center;
  justify-content: space-between;
}
.field select,
.field input,
.time-pair input {
  min-width: 0;
  height: 36px;
  padding: 0 10px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  font-size: 14px;
  outline: none;
  color-scheme: light dark;
}
.automations-page :is(input, textarea, select):focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 1px;
}
.field small.field-error {
  color: var(--ui-danger);
}
.field select option {
  background: var(--ui-surface);
}
.suffix-input {
  display: flex;
  align-items: center;
  gap: 10px;
}
.suffix-input input {
  flex: 1;
  min-width: 0;
}
.suffix-input em {
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
  font-style: normal;
  white-space: nowrap;
}
.time-pair {
  display: flex;
  align-items: center;
  gap: 8px;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
}
.time-pair input {
  flex: 1;
  min-width: 0;
}
.day-chips {
  display: flex;
  gap: 6px;
}
.day-chips button {
  width: 32px;
  height: 30px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.7);
  font-size: 13px;
  cursor: pointer;
}
.day-chips button.active {
  border-color: var(--ui-text);
  background: var(--ui-text);
  color: var(--ui-bg);
}
.warning,
.form-error {
  display: flex;
  gap: 8px;
  margin: 0;
  padding: 10px 12px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 18px;
}
.warning {
  background: rgba(245, 158, 11, 0.1);
  color: rgba(var(--ui-text-rgb), 0.75);
}
.warning svg {
  flex: 0 0 auto;
  margin-top: 1px;
  color: #f59e0b;
}
.form-error {
  align-items: center;
  background: rgba(var(--ui-danger-rgb, 239, 68, 68), 0.1);
  color: var(--ui-danger);
}
.schedule-summary {
  margin: 0;
  color: rgba(var(--ui-text-rgb), 0.45);
  font-size: 12px;
}
.editor-footer {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-column: 2;
  min-width: 0;
  gap: 6px;
  overflow-wrap: anywhere;
  padding: 12px 18px 16px;
  border-top: 1px solid var(--ui-border);
  border-left: 1px solid var(--ui-border);
}
.editor-footer small {
  color: var(--ui-muted);
  font-size: 12px;
}
.editor-footer #task-target span {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.editor-footer .form-error {
  max-height: 5rem;
  overflow-y: auto;
  padding: 4px 8px;
}
.form-error button {
  flex: none;
}
.run-once {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  height: 40px;
  border: 0;
  border-radius: 6px;
  background: var(--ui-text);
  color: var(--ui-bg);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}
.run-once:disabled {
  opacity: 0.4;
  cursor: default;
}

/* ---- 窄窗口：配置排到任务描述下方，列表收窄 ---- */
@container (max-width: 960px) {
  .editor {
    grid-template-columns: minmax(0, 1fr);
  }
  .editor-body {
    display: flex;
    flex-direction: column;
    min-height: 0;
    overflow-y: auto;
  }
  .compose {
    flex: 0 0 auto;
  }
  .config {
    flex: 0 0 auto;
    border-top: 1px solid var(--ui-border);
    border-left: 0;
  }
  .config-scroll {
    flex: none;
    overflow: visible;
  }
  .editor-footer {
    grid-column: 1;
    border-left: 0;
  }
}
@container (max-width: 700px) {
  .task-panel {
    width: 210px;
    flex-basis: 210px;
  }
}
@container (max-width: 480px) {
  .automations-page.editing-task .task-panel,
  .intro {
    display: none;
  }
  .task-panel {
    flex: 1;
    min-width: 0;
    border-right: 0;
  }
}
</style>
