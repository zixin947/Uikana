<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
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
const formError = ref('')
const busy = ref(false)
const confirmingDelete = ref(false)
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

// 正在编辑的副本：文本字段延迟保存，其余字段立即保存。
const form = reactive({
  title: '',
  prompt: '',
  schedule: null as AutomationSchedule | null,
  // type="number" 的 v-model 会把输入转成数字，清空时仍为空字符串。
  maxRuns: '' as string | number,
  folderId: null as string | null,
  channelId: null as string | null,
  notify: 'always' as AutomationNotify
})

// 任务对象来自 Vue 响应式代理，structuredClone 无法复制代理，按纯 JSON 深拷贝。
function cloneSchedule(schedule: AutomationSchedule): AutomationSchedule {
  return JSON.parse(JSON.stringify(schedule)) as AutomationSchedule
}

function syncForm(task: Automation | null): void {
  formError.value = ''
  confirmingDelete.value = false
  if (!task) return
  form.title = task.title
  form.prompt = task.prompt
  form.schedule = cloneSchedule(task.schedule)
  form.maxRuns = task.maxRuns ? String(task.maxRuns) : ''
  form.folderId = task.folderId
  form.channelId = task.channelId
  form.notify = task.notify
}

watch(selectedId, () => {
  syncForm(selected.value)
  runs.value = []
  void loadRuns()
})

function replaceTask(task: Automation): void {
  const index = tasks.value.findIndex((item) => item.id === task.id)
  if (index >= 0) tasks.value.splice(index, 1, task)
  else tasks.value.unshift(task)
}

async function loadTasks(): Promise<void> {
  try {
    const items = await automationApi.list()
    const running = new Set(items.filter((task) => task.running).map((task) => task.id))
    const finished = [...wasRunning].some((id) => !running.has(id))
    wasRunning = running
    tasks.value = items
    loadError.value = ''
    if (finished) {
      void chat.loadChatHistory()
      void loadRuns()
    }
  } catch (error) {
    loadError.value = (error as Error).message
  }
}

async function loadRuns(): Promise<void> {
  const id = selectedId.value
  if (!id) return
  try {
    const items = await automationApi.runs(id)
    if (selectedId.value === id) runs.value = items
  } catch {
    if (selectedId.value === id) runs.value = []
  }
}

async function createTask(): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    const task = await automationApi.create({ title: `定时任务 ${tasks.value.length + 1}` })
    replaceTask(task)
    selectedId.value = task.id
  } catch (error) {
    loadError.value = (error as Error).message
  } finally {
    busy.value = false
  }
}

async function save(patch: AutomationPatch): Promise<void> {
  const task = selected.value
  if (!task) return
  try {
    replaceTask(await automationApi.update(task.id, patch))
    formError.value = ''
  } catch (error) {
    formError.value = (error as Error).message
    // 失败时回到服务端状态，例如启用条件不满足。
    const fresh = tasks.value.find((item) => item.id === task.id)
    if (fresh && 'schedule' in patch) form.schedule = cloneSchedule(fresh.schedule)
    if (fresh && 'channelId' in patch) form.channelId = fresh.channelId
  }
}

function saveText(): void {
  if (textSave) clearTimeout(textSave)
  textSave = setTimeout(() => {
    void save({ title: form.title, prompt: form.prompt })
  }, 500)
}

function flushText(): void {
  if (!textSave) return
  clearTimeout(textSave)
  textSave = undefined
  const task = selected.value
  if (task && (task.title !== form.title || task.prompt !== form.prompt)) {
    void save({ title: form.title, prompt: form.prompt })
  }
}

function saveSchedule(): void {
  if (form.schedule) void save({ schedule: cloneSchedule(form.schedule) })
}

function setKind(kind: ScheduleKind): void {
  if (!form.schedule) return
  form.schedule.kind = kind
  if (kind === 'once' && !form.schedule.at) {
    const next = new Date()
    next.setMinutes(0, 0, 0)
    next.setHours(next.getHours() + 1)
    form.schedule.at = next.getTime()
  }
  saveSchedule()
}

function toggleWindow(): void {
  if (!form.schedule) return
  form.schedule.window = form.schedule.window ? null : { start: '09:00', end: '18:00' }
  saveSchedule()
}

function toggleDay(list: number[], day: number): void {
  const index = list.indexOf(day)
  if (index >= 0) {
    if (list.length > 1) list.splice(index, 1)
  } else {
    list.push(day)
    list.sort()
  }
  saveSchedule()
}

function setDays(days: RunDays): void {
  if (!form.schedule) return
  form.schedule.days = days
  if (days === 'custom' && !form.schedule.customDays.length)
    form.schedule.customDays = [0, 1, 2, 3, 4]
  saveSchedule()
}

const onceValue = computed({
  get(): string {
    const at = form.schedule?.at
    if (!at) return ''
    const date = new Date(at)
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
  },
  set(value: string) {
    if (!form.schedule) return
    const ms = new Date(value).getTime()
    if (Number.isFinite(ms)) {
      form.schedule.at = ms
      saveSchedule()
    }
  }
})

function saveMaxRuns(): void {
  const value = String(form.maxRuns).trim()
  const parsed = value ? Math.max(1, Math.floor(Number(value))) : null
  if (value && !Number.isFinite(parsed)) return
  form.maxRuns = parsed ? String(parsed) : ''
  void save({ maxRuns: parsed })
}

async function toggleEnabled(): Promise<void> {
  const task = selected.value
  if (!task) return
  // 一并提交未保存的文本，后端先更新描述再判断能否启用。
  if (textSave) clearTimeout(textSave)
  textSave = undefined
  await save({ enabled: !task.enabled, title: form.title, prompt: form.prompt })
}

async function runOnce(): Promise<void> {
  const task = selected.value
  if (!task || busy.value) return
  flushText()
  busy.value = true
  try {
    if (task.prompt !== form.prompt || task.title !== form.title) {
      replaceTask(await automationApi.update(task.id, { title: form.title, prompt: form.prompt }))
    }
    const run = await automationApi.run(task.id)
    runs.value = [run, ...runs.value]
    wasRunning.add(task.id)
    formError.value = ''
    await Promise.all([loadTasks(), chat.loadChatHistory()])
  } catch (error) {
    formError.value = (error as Error).message
  } finally {
    busy.value = false
  }
}

async function deleteTask(): Promise<void> {
  const task = selected.value
  if (!task) return
  try {
    await automationApi.remove(task.id)
    tasks.value = tasks.value.filter((item) => item.id !== task.id)
    selectedId.value = null
  } catch (error) {
    formError.value = (error as Error).message
  }
}

async function openRun(run: AutomationRun): Promise<void> {
  if (!chat.conversations.some((item) => item.id === run.conversationId)) {
    await chat.loadChatHistory()
  }
  chat.selectConversation(run.conversationId)
}

function selectTask(id: string | null): void {
  flushText()
  selectedId.value = id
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
  flushText()
  if (timer) clearInterval(timer)
})
</script>

<template>
  <section class="automations-page" :class="{ 'editing-task': selected && form.schedule }">
    <aside class="task-panel">
      <header class="panel-head" data-window-drag><h1>定时任务</h1></header>
      <button type="button" class="create" :disabled="busy" @click="createTask">
        <Plus :size="16" />创建定时任务
      </button>
      <div class="filter">
        <label class="search">
          <Search :size="14" />
          <input v-model="query" placeholder="搜索任务" aria-label="搜索任务" />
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

      <div v-if="!tasks.length" class="panel-empty">
        <span class="empty-icon"><Clock :size="18" /></span>
        <strong>还没有定时任务</strong>
        <p>让 Uikana 定期执行检查、汇总与跟进工作，也可以在会话里让 Agent 创建。</p>
        <button type="button" class="create small" :disabled="busy" @click="createTask">
          <Plus :size="15" />新建定时任务
        </button>
      </div>

      <ul v-else class="task-list">
        <li v-for="task in visibleTasks" :key="task.id">
          <button
            type="button"
            class="task-row"
            :class="{ active: task.id === selectedId }"
            @click="selectTask(task.id)"
          >
            <span class="task-dot" :class="{ on: task.enabled, running: task.running }" />
            <span class="task-text">
              <strong>{{ task.title }}</strong>
              <small>{{ taskStatus(task) }}</small>
            </span>
          </button>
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

    <main v-if="!selected" class="intro" data-window-drag>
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
        <button type="button" class="create inline" :disabled="busy" @click="createTask">
          <Plus :size="16" />新建定时任务
        </button>
      </div>
    </main>

    <main v-else-if="form.schedule" class="editor">
      <header class="editor-bar" data-window-drag>
        <button type="button" class="back" @click="selectTask(null)">
          <ArrowLeft :size="15" />定时任务
        </button>
        <Clock :size="16" class="title-icon" />
        <input
          v-model="form.title"
          class="title-input"
          aria-label="任务名称"
          maxlength="120"
          @input="saveText"
          @blur="flushText"
        />
        <button
          v-if="!confirmingDelete"
          type="button"
          class="icon"
          title="删除任务"
          aria-label="删除任务"
          @click="confirmingDelete = true"
        >
          <Trash2 :size="15" />
        </button>
        <span v-else class="confirm-delete">
          确认删除？
          <button type="button" class="danger" @click="deleteTask">删除</button>
          <button type="button" class="ghost" @click="confirmingDelete = false">取消</button>
        </span>
      </header>

      <div class="editor-body">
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
            maxlength="20000"
            @input="saveText"
            @blur="flushText"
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
                aria-label="启用任务"
                @click="toggleEnabled"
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
              <input v-model="onceValue" type="datetime-local" />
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
                  type="number"
                  min="1"
                  placeholder="不限"
                  @change="saveMaxRuns"
                />
                <em>次后停止</em>
              </div>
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

            <p class="warning">
              <ShieldAlert :size="15" />
              <span
                >此任务将以完全自动权限无人值守运行，可自主读写文件、执行命令。请确认任务内容安全可信。</span
              >
            </p>
            <p v-if="formError" class="form-error" role="alert">
              <CircleAlert :size="14" />{{ formError }}
            </p>
            <p class="schedule-summary">{{ describeSchedule(form.schedule) }}</p>
          </div>
        </aside>
      </div>
      <footer class="editor-footer">
        <button
          type="button"
          class="run-once"
          :disabled="busy || selected.running || !form.prompt.trim()"
          @click="runOnce"
        >
          <Play :size="14" />{{ selected.running ? '运行中…' : '运行一次' }}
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
.confirm-delete {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: rgba(var(--ui-text-rgb), 0.7);
  font-size: 13px;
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
  grid-column: 2;
  padding: 12px 18px 16px;
  border-top: 1px solid var(--ui-border);
  border-left: 1px solid var(--ui-border);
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
