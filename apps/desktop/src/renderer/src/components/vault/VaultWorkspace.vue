<script setup lang="ts">
import {
  ChevronLeft,
  ChevronRight,
  FileText,
  Folder,
  FolderPlus,
  PenLine,
  Plus,
  RefreshCw,
  Settings,
  Trash2
} from '@lucide/vue'
import {
  computed,
  defineAsyncComponent,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from 'vue'
import { parentDirectory, useVaultStore } from '../../stores/vault'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'
import { vaultQuery, vaultRequestJson } from '../../lib/vault'
import type { VaultEntry } from '../../lib/vault'
const loadEditor = (): Promise<typeof import('./VaultEditor.vue')> => import('./VaultEditor.vue')
const VaultEditor = defineAsyncComponent(loadEditor)

const props = withDefaults(defineProps<{ viewKey?: string; compact?: boolean }>(), {
  viewKey: 'library',
  compact: false
})
const vault = useVaultStore()
const ui = useInterfaceStore()
const settings = useSettingsStore()
const workspace = ref<HTMLElement | null>(null)
const workspaceWidth = ref(0)
const compact = computed(
  () => props.compact || (workspaceWidth.value > 0 && workspaceWidth.value < 560)
)
let workspaceObserver: ResizeObserver | undefined
const expanded = computed(() => vault.expandedDirectories.get(props.viewKey))
const showTree = ref(true)
const source = ref(false)
const action = ref<'rename' | 'remove' | 'directory' | 'reload' | null>(null)
const name = ref('')
const busy = ref(false)
const ambiguous = ref<string[]>([])
const editor = ref<InstanceType<typeof VaultEditor> | null>(null)
let warmup: number | undefined
function warmEditor(): void {
  window.clearTimeout(warmup)
  warmup = window.setTimeout(() => void loadEditor().catch(() => undefined), 120)
}
onBeforeUnmount(() => window.clearTimeout(warmup))

const currentPath = computed(() => vault.opened.get(props.viewKey) ?? '')
const note = computed(() => vault.notes.get(currentPath.value))
const directory = computed(() => vault.folders.get(props.viewKey) ?? '')
const selectedPath = computed(() => currentPath.value || directory.value)
const dirty = computed(() => !!note.value && note.value.content !== note.value.savedContent)
const rows = computed(() => {
  const result: { entry: VaultEntry; depth: number }[] = []
  function append(path: string, depth: number): void {
    for (const entry of vault.tree.get(path) ?? []) {
      result.push({ entry, depth })
      if (entry.kind === 'directory' && expanded.value?.has(entry.path))
        append(entry.path, depth + 1)
    }
  }
  append('', 0)
  return result
})

onMounted(() => {
  if (!workspace.value) return
  workspaceWidth.value = workspace.value.clientWidth
  workspaceObserver = new ResizeObserver(([entry]) => {
    workspaceWidth.value = entry.contentRect.width
  })
  workspaceObserver.observe(workspace.value)
})
onBeforeUnmount(() => workspaceObserver?.disconnect())

watch(
  () => vault.summary?.vaultId,
  () => {
    showTree.value = !currentPath.value
    action.value = null
  }
)
watch(
  () => vault.summary?.enabled,
  (enabled) => {
    if (enabled && !vault.tree.has('')) void vault.list()
  },
  { immediate: true }
)
watch(
  currentPath,
  (path) => {
    if (path) {
      showTree.value = false
      for (let branch = parentDirectory(path); branch; branch = parentDirectory(branch))
        vault.expandDirectory(props.viewKey, branch)
    }
    ambiguous.value = []
    action.value = null
  },
  { immediate: true }
)

function settingsPage(): void {
  ui.settingsPage = 'vault'
  settings.openSettings()
}

async function open(entry: VaultEntry): Promise<void> {
  vault.error = ''
  if (entry.kind === 'note') {
    showTree.value = false
    await vault.openNote(props.viewKey, entry.path)
    return
  }
  vault.folders.set(props.viewKey, entry.path)
  if (compact.value) vault.opened.delete(props.viewKey)
  if (expanded.value?.has(entry.path)) expanded.value.delete(entry.path)
  else vault.expandDirectory(props.viewKey, entry.path)
}

async function create(): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    vault.error = ''
    if (await vault.createNote(props.viewKey)) showTree.value = false
  } finally {
    busy.value = false
  }
}

async function reloadTree(): Promise<void> {
  vault.error = ''
  await Promise.all(['', ...(expanded.value ?? [])].map((path) => vault.list(path)))
}

function begin(next: NonNullable<typeof action.value>): void {
  vault.error = ''
  action.value = next
  name.value =
    next === 'rename' ? (currentPath.value.split('/').at(-1) ?? '').replace(/\.md$/i, '') : ''
}

async function completeAction(): Promise<void> {
  if (busy.value) return
  const operation = action.value
  const input = name.value.trim()
  if (operation === 'directory' && (!input || input.includes('/') || input.includes('\\'))) {
    vault.report(new Error('请输入单个文件夹名称。'))
    return
  }
  busy.value = true
  try {
    if (operation === 'directory') {
      if (await vault.createDirectory(directory.value, input)) action.value = null
    } else if (operation === 'rename' && input) {
      if (await vault.rename(currentPath.value, input)) action.value = null
    } else if (operation === 'remove') {
      if (await vault.trash(currentPath.value)) {
        showTree.value = true
        action.value = null
      }
    } else if (operation === 'reload') {
      await vault.openNote(props.viewKey, currentPath.value, true)
      action.value = null
    }
  } finally {
    busy.value = false
  }
}

async function follow(link: string): Promise<void> {
  if (!vault.summary || !note.value) return
  try {
    const target = await vaultRequestJson<{ paths: string[]; fragment: string }>(
      vaultQuery('/' + vault.summary.vaultId + '/resolve-link', { path: note.value.path, link })
    )
    if (target.paths.length === 1) {
      await vault.openNote(props.viewKey, target.paths[0])
      await nextTick()
      if (target.fragment) editor.value?.revealHeading(target.fragment)
    } else if (target.paths.length) {
      ambiguous.value = target.paths
    } else {
      vault.report(new Error('未找到双链指向的笔记。'))
    }
  } catch (cause) {
    vault.report(cause)
  }
}
</script>

<template>
  <section
    ref="workspace"
    class="vault-workspace"
    :class="{ 'vault-compact': compact }"
    aria-label="Obsidian 笔记空间"
  >
    <header class="vault-toolbar">
      <button
        v-if="compact && !showTree"
        type="button"
        aria-label="返回笔记列表"
        title="返回笔记列表"
        @click="showTree = true"
      >
        <ChevronLeft :size="16" />
      </button>
      <strong>{{ vault.summary?.displayName ?? '笔记与文档' }}</strong>
      <button
        v-if="vault.summary?.enabled"
        type="button"
        aria-label="新建笔记"
        title="新建笔记"
        :disabled="busy"
        @click="create"
      >
        <Plus :size="16" /><span v-if="!compact">新建笔记</span>
      </button>
      <button
        v-if="vault.summary?.enabled"
        type="button"
        aria-label="新建笔记文件夹"
        title="新建笔记文件夹"
        @click="begin('directory')"
      >
        <FolderPlus :size="16" />
      </button>
      <button type="button" aria-label="Vault 设置" title="Vault 设置" @click="settingsPage">
        <Settings :size="16" />
      </button>
    </header>
    <p v-if="vault.error" class="vault-error" role="alert">{{ vault.error }}</p>
    <section v-if="!vault.summary?.enabled" class="vault-empty">
      <Folder :size="25" />
      <p>{{ vault.summary ? '笔记库已停用' : '选择一个 Obsidian 笔记库' }}</p>
      <button type="button" @click="settingsPage">打开笔记库设置</button>
    </section>
    <template v-else>
      <form v-if="action" class="vault-action" @submit.prevent="completeAction">
        <label v-if="action === 'rename' || action === 'directory'">
          {{ action === 'rename' ? '笔记名称' : '文件夹名称' }}
          <input v-model="name" required maxlength="240" />
        </label>
        <span v-else-if="action === 'remove'">将当前笔记移到库内回收站？</span>
        <span v-else>丢弃当前未保存的内容，从磁盘重新读取？</span>
        <button type="submit" :disabled="busy">
          {{ action === 'remove' ? '移到回收站' : '确认' }}
        </button>
        <button type="button" @click="action = null">取消</button>
      </form>
      <div class="vault-body">
        <aside v-if="!compact || showTree" class="vault-tree" aria-label="笔记文件">
          <header>
            <span>笔记文件</span>
            <button
              type="button"
              title="刷新笔记文件"
              aria-label="刷新笔记文件"
              @click="reloadTree"
            >
              <RefreshCw :size="14" />
            </button>
          </header>
          <p v-if="!rows.length" class="vault-tree-empty">这里还没有笔记。</p>
          <button
            v-for="{ entry, depth } in rows"
            :key="entry.path"
            type="button"
            class="vault-tree-row"
            :class="{ active: selectedPath === entry.path }"
            :style="{ paddingInlineStart: 7 + Math.min(depth, 12) * 13 + 'px' }"
            :aria-current="selectedPath === entry.path ? 'true' : undefined"
            :aria-expanded="entry.kind === 'directory' ? !!expanded?.has(entry.path) : undefined"
            :title="entry.path"
            @focus="warmEditor"
            @pointerenter="warmEditor"
            @click="open(entry)"
          >
            <template v-if="entry.kind === 'directory'">
              <ChevronRight :size="12" :class="{ 'folder-open': expanded?.has(entry.path) }" />
              <Folder :size="15" />
            </template>
            <FileText v-else :size="15" />
            <span>{{ entry.name }}</span>
          </button>
        </aside>
        <article v-if="!compact || !showTree" class="vault-document">
          <p v-if="vault.loading.has(currentPath)" class="vault-empty" role="status">
            正在读取笔记…
          </p>
          <p v-else-if="!note" class="vault-empty">选择一篇笔记开始编辑。</p>
          <template v-else>
            <header class="vault-document-tools">
              <h2 :title="note.path">{{ note.path.split('/').at(-1)?.replace(/\.md$/i, '') }}</h2>
              <button
                type="button"
                aria-label="重命名笔记"
                title="重命名笔记"
                :disabled="note.saving"
                @click="begin('rename')"
              >
                <PenLine :size="14" />
              </button>
              <button
                type="button"
                aria-label="删除笔记"
                title="删除笔记"
                :disabled="note.saving"
                @click="begin('remove')"
              >
                <Trash2 :size="14" />
              </button>
              <button type="button" :aria-pressed="source" @click="source = !source">
                {{ source ? '实时预览' : '源码' }}
              </button>
              <button
                type="button"
                :disabled="!dirty || note.saving"
                @click="vault.save(note.path)"
              >
                {{ note.saving ? '保存中…' : '保存笔记' }}
              </button>
              <span class="vault-save-state" role="status">{{
                dirty ? '有未保存的修改' : '已保存'
              }}</span>
            </header>
            <section v-if="note.conflict" class="vault-action" aria-label="笔记保存冲突">
              <span>磁盘内容已更新，当前草稿已保留。</span>
              <button type="button" @click="begin('reload')">重新读取笔记</button>
            </section>
            <section v-if="ambiguous.length" class="vault-action" aria-label="同名双链">
              <span>选择双链指向的笔记</span>
              <button
                v-for="path in ambiguous"
                :key="path"
                type="button"
                @click="vault.openNote(viewKey, path)"
              >
                {{ path }}
              </button>
            </section>
            <VaultEditor
              :key="vault.summary.vaultId + ':' + note.path"
              ref="editor"
              :vault-id="vault.summary.vaultId"
              :path="note.path"
              :content="note.content"
              :source="source"
              @change="note.content = $event"
              @save="vault.save(note.path)"
              @follow="follow"
              @error="vault.report"
            />
          </template>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.vault-workspace {
  min-width: 0;
  min-height: 0;
  height: 100%;
  flex: 1;
  display: flex;
  flex-direction: column;
  color: var(--ui-text);
}
.vault-toolbar,
.vault-document-tools,
.vault-action {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--ui-border);
}
.vault-toolbar strong,
.vault-document-tools h2 {
  flex: 1;
  min-width: 50px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.vault-document-tools {
  flex-wrap: wrap;
}
.vault-document-tools h2 {
  margin: 0;
  font-size: 15px;
}
.vault-workspace button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 7px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.vault-workspace button:hover,
.vault-workspace button.active,
.vault-workspace button[aria-pressed='true'] {
  background: var(--ui-hover);
  border-color: var(--ui-border);
}
.vault-workspace button:disabled {
  opacity: 0.45;
  cursor: default;
}
.vault-body {
  flex: 1;
  min-height: 0;
  display: flex;
}
.vault-tree {
  width: clamp(150px, 29%, 270px);
  flex-shrink: 0;
  min-width: 0;
  overflow: auto;
  padding: 5px;
  border-right: 1px solid var(--ui-border);
}
.vault-tree header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 5px;
  color: var(--ui-muted);
  font-size: 12px;
}
.vault-tree .vault-tree-row {
  width: 100%;
  text-align: start;
}
.vault-tree-row span {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.vault-tree-row svg {
  flex-shrink: 0;
}
.folder-open {
  transform: rotate(90deg);
}
.vault-document {
  min-height: 0;
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
}
.vault-empty {
  margin: auto;
  padding: 12px;
  text-align: center;
  color: var(--ui-muted);
}
.vault-tree-empty,
.vault-save-state {
  color: var(--ui-muted);
  font-size: 12px;
  padding: 3px 6px;
}
.vault-error {
  margin: 0;
  padding: 6px 10px;
  color: var(--ui-danger);
  font-size: 13px;
}
.vault-action {
  flex-wrap: wrap;
  font-size: 13px;
}
.vault-action input {
  max-width: 100%;
  margin-inline: 6px;
  padding: 4px 6px;
  background: var(--ui-hover);
  color: inherit;
  border: 1px solid var(--ui-border);
  border-radius: 5px;
}
.vault-compact .vault-tree {
  width: 100%;
  border: 0;
}
</style>
