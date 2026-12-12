<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import {
  Archive,
  Camera,
  FileText,
  Globe,
  Search,
  MessageSquare,
  Plus,
  Settings,
  Terminal,
  X,
  Zap
} from '@lucide/vue'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'
import { useWorkspaceFilesStore, type WorkspaceEntry } from '../../stores/workspaceFiles'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { useDelayedIndicator, useLatestRequest } from '../../lib/usePending'
import { visibleIntegrationPages } from '../../lib/integrationPages'
import { useConversationPreferencesStore } from '../../stores/conversationPreferences'
import { useDesktopFeaturesStore } from '../../stores/desktopFeatures'

interface Match {
  id: string
  title: string
  detail?: string
  icon: typeof Search
  activate: () => void
}
interface MessageHit {
  conversationId: string
  messageId: string
  title: string
  excerpt: string
}

const ui = useInterfaceStore()
const chat = useChatStore()
const preferences = useConversationPreferencesStore()
const settings = useSettingsStore()
const workspace = useWorkspaceFilesStore()
const desktop = useDesktopFeaturesStore()
const { paletteOpen } = storeToRefs(ui)
const dialog = ref<HTMLElement | null>(null)
const query = ref('')
const selected = ref(0)
const messageHits = ref<MessageHit[]>([])
const fileHits = ref<WorkspaceEntry[]>([])
const searching = ref(false)
const indicator = useDelayedIndicator(searching, 300)
const search = useLatestRequest()
const facet = ref('')
const searchField = ref<HTMLInputElement | null>(null)
const retry = ref(0)
const partialError = ref(false)
const keyword = computed(() => query.value.trim().toLocaleLowerCase())
const base = 'http://127.0.0.1:8000/api/v1'
const sectionIndex = [
  { id: 'model', title: '模型设置', keywords: '模型 API Key 上下文 温度' },
  { id: 'channels', title: '模型渠道与用量', keywords: '供应商 路由 账号 登录 用量记录 统计' },
  { id: 'extensions', title: 'Skills 与 MCP', keywords: '技能 扩展 工具' },
  { id: 'permissions', title: '权限与审计', keywords: '允许 规则 审批' },
  { id: 'rag', title: '知识库', keywords: 'RAG 嵌入 检索' },
  { id: 'vault', title: '笔记空间', keywords: 'Obsidian Vault 笔记 收件箱' },
  { id: 'browser', title: '浏览器设置', keywords: '书签 网页 浏览' },
  { id: 'appearance', title: '外观', keywords: '主题 浅色 深色 系统' },
  { id: 'shortcuts', title: '快捷键', keywords: '键盘 命令' },
  { id: 'updates', title: '关于与更新', keywords: '版本 下载' },
  { id: 'proxy', title: '代理设置', keywords: '网络 系统代理 直连 手动 连接检查' },
  ...visibleIntegrationPages.map(({ id, title, description }) => ({
    id,
    title,
    keywords: description
  }))
]

function close(): void {
  ui.paletteOpen = false
}
function open(id: string, messageId?: string): void {
  if (messageId) ui.messageTarget = { conversationId: id, messageId }
  else ui.messageTarget = null
  chat.selectConversation(id)
  close()
}
function configure(page: string): void {
  ui.settingsPage = page
  close()
  settings.openSettings()
}
function openFile(entry: WorkspaceEntry): void {
  workspace.activateConversation(chat.activeConversationId)
  ui.setAppMode(chat.activeConversation?.mode ?? 'agent')
  ui.explorerOpen = true
  ui.explorerTab = 'files'
  close()
  void workspace.selectWorkspaceEntry(entry)
}
const actions: Match[] = [
  {
    id: 'quick-task',
    title: '快速任务',
    icon: Zap,
    activate: () => {
      close()
      desktop.quickOpen = true
    }
  },
  {
    id: 'screenshot',
    title: '截图发给 Agent',
    icon: Camera,
    activate: () => {
      close()
      desktop.captureOpen = true
    }
  },
  {
    id: 'archived',
    title: '查看已归档',
    icon: Archive,
    activate: () => {
      ui.showPage('archived')
      close()
    }
  },
  {
    id: 'new',
    title: '新建会话',
    detail: '⌘ N',
    icon: Plus,
    activate: () => {
      chat.createConversationInMode()
      close()
    }
  },
  {
    id: 'settings',
    title: '打开设置',
    detail: '⌘ ,',
    icon: Settings,
    activate: () => configure('model')
  },
  {
    id: 'terminal',
    title: '打开终端',
    detail: '⌘ J',
    icon: Terminal,
    activate: () => {
      ui.showPage('terminal-input')
      close()
    }
  },
  {
    id: 'browser',
    title: '打开内置浏览器',
    icon: Globe,
    activate: () => {
      ui.showPage('browser')
      close()
    }
  }
]

const activeConversations = computed(() =>
  chat.conversations.filter((item) => !preferences.isConversationArchived(item))
)
const activeIds = computed(() => new Set(activeConversations.value.map((item) => item.id)))

const matchesByGroup = computed(() => {
  const term = keyword.value
  const matches = (value: string): boolean => !term || value.toLocaleLowerCase().includes(term)
  return [
    { name: '快捷动作', items: actions.filter((item) => matches(item.title)) },
    {
      name: '会话',
      items: activeConversations.value
        .filter((item) => matches(item.title))
        .slice(0, 20)
        .map((item): Match => ({
          id: 'conversation-' + item.id,
          title: item.title,
          icon: MessageSquare,
          activate: () => open(item.id)
        }))
    },
    {
      name: '历史消息',
      items: messageHits.value
        .filter((hit) => activeIds.value.has(hit.conversationId))
        .map((hit): Match => ({
          id: 'message-' + hit.conversationId + '-' + hit.messageId,
          title: hit.excerpt,
          detail: hit.title,
          icon: MessageSquare,
          activate: () => open(hit.conversationId, hit.messageId)
        }))
    },
    {
      name: '工作区文件',
      items: fileHits.value.map((entry): Match => ({
        id: 'file-' + entry.path,
        title: entry.name,
        detail: entry.path,
        icon: FileText,
        activate: () => openFile(entry)
      }))
    },
    {
      name: '设置项',
      items: term
        ? sectionIndex
            .filter((item) => matches(item.title + ' ' + item.keywords))
            .map((item): Match => ({
              id: 'settings-' + item.id,
              title: item.title,
              icon: Settings,
              activate: () => configure(item.id)
            }))
        : []
    }
  ].filter((group) => group.items.length)
})
const groups = computed(() =>
  facet.value
    ? matchesByGroup.value.filter((group) => group.name === facet.value)
    : matchesByGroup.value
)
function setFacet(name: string): void {
  facet.value = name
  selected.value = 0
  searchField.value?.focus()
}
function resetSearch(): void {
  query.value = ''
  setFacet('')
}
const results = computed(() => groups.value.flatMap((group) => group.items))

async function get<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(6000)])
  })
  if (!response.ok) throw new Error('检索失败')
  return response.json() as Promise<T>
}

watch(paletteOpen, () => {
  query.value = ''
  facet.value = ''
  selected.value = 0
})
watch(
  [
    paletteOpen,
    keyword,
    () => chat.activeConversationId,
    () => chat.activeWorkspace.workspacePath,
    retry
  ],
  ([visible, term, id], _, onCleanup) => {
    messageHits.value = []
    fileHits.value = []
    partialError.value = false
    selected.value = 0
    facet.value = ''
    searching.value = Boolean(visible && term)
    if (!visible || !term) return
    const signal = search.begin()
    const timer = setTimeout(async () => {
      const scope = base + '/conversations/' + encodeURIComponent(id) + '/workspace/search'
      const q = encodeURIComponent(term)
      const [messages, files] = await Promise.allSettled([
        get<MessageHit[]>(base + '/workbench/search?q=' + q, signal),
        activeIds.value.has(id) && chat.activeWorkspace.workspacePath
          ? get<{ items: WorkspaceEntry[] }>(scope + '?kind=file&limit=20&q=' + q, signal)
          : Promise.resolve({ items: [] as WorkspaceEntry[] })
      ])
      if (signal.aborted) return
      if (messages.status === 'fulfilled') messageHits.value = messages.value
      if (files.status === 'fulfilled') fileHits.value = files.value.items
      partialError.value = messages.status === 'rejected' || files.status === 'rejected'
      searching.value = false
    }, 170)
    onCleanup(() => {
      clearTimeout(timer)
      search.cancel()
    })
  }
)

function keydown(event: KeyboardEvent): void {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === 'Enter' && event.target instanceof HTMLInputElement) {
    event.preventDefault()
    results.value[selected.value]?.activate()
  }
  if (!['ArrowDown', 'ArrowUp'].includes(event.key) || !results.value.length) return
  event.preventDefault()
  if (event.target instanceof HTMLElement && event.target.matches('[data-palette-result]'))
    selected.value = Array.from(
      dialog.value?.querySelectorAll('[data-palette-result]') ?? []
    ).indexOf(event.target)
  selected.value =
    (selected.value + (event.key === 'ArrowDown' ? 1 : -1) + results.value.length) %
    results.value.length
  const target =
    dialog.value?.querySelectorAll<HTMLElement>('[data-palette-result]')[selected.value]
  if (event.target !== searchField.value) target?.focus()
  target?.scrollIntoView({ block: 'nearest' })
}
useDialogFocus(dialog, paletteOpen, close)
</script>

<template>
  <Teleport to="body">
    <div v-if="paletteOpen" class="palette-layer" @click.self="close">
      <section
        ref="dialog"
        class="palette"
        role="dialog"
        aria-modal="true"
        aria-label="搜索与命令"
        tabindex="-1"
        @keydown="keydown"
      >
        <div class="search-field">
          <Search :size="19" /><input
            ref="searchField"
            v-model="query"
            maxlength="160"
            placeholder="搜索会话、消息、文件和命令…"
            aria-label="搜索会话、消息、文件和命令"
          />
          <button aria-label="关闭搜索" @click="close"><X :size="17" /></button>
        </div>
        <nav v-if="keyword && matchesByGroup.length > 1" class="filters" aria-label="搜索类别">
          <button type="button" :aria-pressed="!facet" @click="setFacet('')">全部</button>
          <button
            v-for="group in matchesByGroup"
            :key="group.name"
            type="button"
            :aria-pressed="facet === group.name"
            @click="setFacet(group.name)"
          >
            {{ group.name }} {{ group.items.length }}
          </button>
        </nav>
        <div class="palette-content" :aria-busy="searching">
          <section v-for="group in groups" :key="group.name" class="result-group">
            <h2 class="results-label">{{ group.name }}</h2>
            <button
              v-for="item in group.items"
              :key="item.id"
              data-palette-result
              class="result"
              :class="{ chosen: results[selected]?.id === item.id }"
              @click="item.activate"
              @pointermove="selected = results.indexOf(item)"
            >
              <component :is="item.icon" :size="16" />
              <span>{{ item.title }}</span
              ><small v-if="item.detail" :title="item.detail">{{ item.detail }}</small>
            </button>
          </section>
          <p v-if="indicator" class="empty-search" role="status">正在检索…</p>
          <p v-if="partialError" class="empty-search" role="status">
            部分结果暂不可用。<button @click="retry++">重试</button>
          </p>
          <p v-if="!searching && !results.length" class="empty-search" role="status">
            没有匹配结果。试试较短的关键词。<button @click="resetSearch">清空并查看快捷动作</button>
          </p>
        </div>
        <footer>↑ ↓ 选择 · Enter 打开 · Esc 关闭</footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.filters {
  display: flex;
  flex-wrap: wrap;
  padding: 6px 10px 0;
  gap: 4px;
}
.filters button,
.empty-search button {
  border: 0;
  padding: 6px 9px;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-secondary);
  font-size: 12px;
}
.filters button:is([aria-pressed='true'], :hover),
.empty-search button {
  background: var(--ui-hover);
}
.empty-search button {
  margin-left: 6px;
}
.result.chosen {
  background: var(--ui-hover);
}
.result small {
  color: var(--ui-muted);
  min-width: 0;
  max-width: 42%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.result span {
  flex: 1;
  min-width: 0;
  text-align: left;
}
.results-label {
  margin: 5px 0 2px;
}
.palette-layer {
  position: fixed;
  inset: 0;
  z-index: 400;
  background: var(--ui-overlay);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: min(16vh, 120px) 16px 16px;
}
.palette {
  width: min(580px, 100%);
  max-height: 75dvh;
  background: var(--ui-elevated);
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 14px;
  box-shadow: var(--ui-shadow);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.search-field {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 17px;
  border-bottom: 1px solid var(--ui-border);
}
.search-field input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  outline: none;
}
.search-field button {
  border: 0;
  background: transparent;
  color: var(--ui-muted);
}
.palette-content {
  min-height: 72px;
  overflow: auto;
  padding: 10px;
}
.quick-actions button,
.result {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  border-radius: 8px;
  padding: 11px;
  text-align: left;
}
.quick-actions button:hover,
.result:hover {
  background: var(--ui-hover);
}
.result span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
kbd {
  margin-left: auto;
  font-size: 11px;
  color: var(--ui-muted);
}
.results-label,
.empty-search {
  margin: 10px;
  color: var(--ui-muted);
  font-size: 12px;
}
footer {
  border-top: 1px solid var(--ui-border);
  padding: 10px 18px;
  color: var(--ui-muted);
  font-size: 11px;
}
</style>
