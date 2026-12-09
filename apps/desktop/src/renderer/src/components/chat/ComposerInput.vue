<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import {
  AtSign,
  FileText,
  Folder,
  Hash,
  ListTodo,
  LoaderCircle,
  MessagesSquare,
  Quote,
  Sparkles,
  X
} from '@lucide/vue'
import { quoteExcerpt, quoteSourceLabel } from '../../lib/quotedSelection'
import { useChatStore } from '../../stores/chat'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import type { ImageDraft } from '../../stores/composerDrafts'
import { useExtensionsStore } from '../../stores/extensions'
import {
  composerTrigger,
  removeComposerTrigger,
  isTextContextFile,
  maxComposerFileBytes,
  maxComposerFiles,
  maxComposerTotalBytes
} from '../../lib/composerContext'
import {
  conversationReferenceType,
  parseWorkspaceReference,
  workspaceReferenceType
} from '../../lib/workspaceDrag'
import FloatingPanel from '../layout/FloatingPanel.vue'
import ChatAttachmentImage from './ChatAttachmentImage.vue'
import { quoteTodo, todoApi, type Todo } from '../../lib/todos'

const props = defineProps<{ disabled: boolean; placeholder: string; plain?: boolean }>()
const emit = defineEmits<{ send: []; busy: [value: boolean] }>()
const chat = useChatStore()
const drafts = useComposerDraftsStore()
const extensions = useExtensionsStore()
const current = computed(() => drafts.get(chat.activeConversationId))
const input = ref<HTMLTextAreaElement | null>(null)
const imagePicker = ref<HTMLInputElement | null>(null)
const caret = ref(0)
const composing = ref(false)
const dismissed = ref(false)
const index = ref(0)
const dragOver = ref(false)
const errors = ref<Record<string, string>>({})
const reading = ref<Record<string, number>>({})
const importing = new Set<string>()
const busy = computed(() => Boolean(reading.value[chat.activeConversationId]))
watch(busy, (value) => emit('busy', value), { immediate: true })
const tools = computed(() => (props.plain ? [] : current.value.tools))
const trigger = computed(() => {
  if (props.disabled || composing.value || dismissed.value) return null
  const token = composerTrigger(current.value.text, caret.value)
  return props.plain && token?.kind !== '&' ? null : token
})
type Candidate = {
  id: string
  name: string
  detail: string
  kind: 'file' | 'directory' | 'skill' | 'tool' | 'todo' | 'conversation'
  path?: string
  serverId?: string
  serverName?: string
  todo?: Todo
}
const files = ref<Candidate[]>([])
const todos = ref<Candidate[]>([])
const loading = ref(false)
const searchError = ref('')
let searchController: AbortController | null = null
let searchTimer: ReturnType<typeof setTimeout> | undefined
const candidates = computed<Candidate[]>(() => {
  const query = trigger.value?.query.toLowerCase() || ''
  if (trigger.value?.kind === '@') return [...todos.value, ...files.value]
  if (trigger.value?.kind === '&')
    return [...chat.conversations]
      .filter(
        (item) =>
          item.id !== chat.activeConversationId &&
          !current.value.conversations.some((entry) => entry.id === item.id) &&
          item.title.toLowerCase().includes(query)
      )
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .slice(0, 30)
      .map((item) => ({
        id: item.id,
        name: item.title || '新对话',
        detail: `${item.mode === 'chat' ? '对话' : 'Agent'} · ${new Date(item.updatedAt).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}`,
        kind: 'conversation' as const
      }))
  if (trigger.value?.kind === '/')
    return extensions.enabledSkills
      .filter(
        (item) =>
          !extensions.disabledSkillIds.includes(item.id) &&
          `${item.name} ${item.description}`.toLowerCase().includes(query)
      )
      .map((item) => ({
        id: item.id,
        name: item.name,
        detail: item.description,
        kind: 'skill' as const
      }))
      .slice(0, 30)
  if (trigger.value?.kind === '#')
    return extensions.mcpServers
      .filter((server) => server.enabled && !extensions.disabledMcpServerIds.includes(server.id))
      .flatMap((server) =>
        (extensions.mcpCapabilities[server.id]?.tool ?? []).map((tool) => ({
          id: `${server.id}:${tool.name}`,
          name: tool.name,
          detail: `${server.name} · ${tool.description}`,
          kind: 'tool' as const,
          serverId: server.id,
          serverName: server.name
        }))
      )
      .filter((item) => `${item.name} ${item.detail}`.toLowerCase().includes(query))
      .slice(0, 40)
  return []
})
watch(
  [
    () => trigger.value?.kind,
    () => trigger.value?.query,
    () => chat.activeConversationId,
    () => chat.activeWorkspace.workspacePath
  ],
  async () => {
    clearTimeout(searchTimer)
    searchController?.abort()
    files.value = []
    todos.value = []
    index.value = 0
    loading.value = false
    searchError.value = ''
    if (trigger.value?.kind === '#') {
      const servers = extensions.mcpServers.filter(
        (server) => server.enabled && !extensions.disabledMcpServerIds.includes(server.id)
      )
      await Promise.allSettled(
        servers
          .filter((server) => !extensions.mcpCapabilities[server.id]?.tool.length)
          .map((server) =>
            extensions.loadMcpCapabilities(
              server.id,
              'tool',
              chat.activeWorkspace.workspaceId ?? null
            )
          )
      )
      return
    }
    if (trigger.value?.kind !== '@') return
    const owner = chat.activeConversationId
    const workspace = chat.activeWorkspace.workspacePath
    const query = trigger.value.query
    const controller = new AbortController()
    searchController = controller
    loading.value = true
    searchTimer = setTimeout(
      async () => {
        const onlyTodos = /^(?:todo|待办)[:：]/i.test(query)
        const todoQuery = query.replace(/^(?:todo|待办)[:：]?/i, '').toLowerCase()
        const readTodos = todoApi
          .list(controller.signal)
          .then((items) => {
            if (controller.signal.aborted || owner !== chat.activeConversationId) return
            todos.value = items
              .filter((item) => item.title.toLowerCase().includes(todoQuery))
              .slice(0, 8)
              .map((item) => ({
                id: 'todo:' + item.id,
                name: item.title,
                kind: 'todo',
                todo: item,
                detail: item.completed ? '待办 · 已完成' : '待办 · 待完成'
              }))
          })
          .catch(() => {
            if (onlyTodos && !controller.signal.aborted) searchError.value = '读取待办失败。'
          })
        try {
          if (!workspace || onlyTodos) return
          const params = new URLSearchParams(
            query
              ? { q: query, kind: 'all', limit: '30' }
              : { path: '', depth: '1', includeHidden: 'false' }
          )
          const response = await fetch(
            `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(owner)}/workspace/${query ? 'search' : 'tree'}?${params}`,
            { signal: controller.signal }
          )
          if (!response.ok) throw new Error('读取工作区候选失败，请稍后重试。')
          const data = await response.json()
          if (
            controller.signal.aborted ||
            owner !== chat.activeConversationId ||
            workspace !== chat.activeWorkspace.workspacePath
          )
            return
          files.value = (
            Array.isArray(data.items ?? data.entries) ? (data.items ?? data.entries) : []
          )
            .filter(
              (item: Record<string, unknown>) =>
                ['file', 'directory'].includes(String(item.kind)) &&
                typeof item.path === 'string' &&
                typeof item.name === 'string'
            )
            .slice(0, 30)
            .map((item: { kind: 'file' | 'directory'; path: string; name: string }) => ({
              ...item,
              id: item.path,
              detail: item.path
            }))
        } catch {
          if (!controller.signal.aborted) searchError.value = '读取工作区候选失败，请稍后重试。'
        } finally {
          await readTodos
          if (!controller.signal.aborted) loading.value = false
        }
      },
      query ? 140 : 0
    )
  }
)

watch(
  () => chat.activeConversationId,
  () => {
    dismissed.value = true
    caret.value = current.value.text.length
  }
)
function compositionEnd(): void {
  composing.value = false
  updateCaret()
}
function updateCaret(): void {
  caret.value = input.value?.selectionStart ?? 0
  dismissed.value = false
}
function select(item: Candidate): void {
  const token = trigger.value
  if (!token) return
  if (item.kind === 'file' || item.kind === 'directory')
    chat.addWorkspaceReference({ kind: item.kind, path: item.path || '', name: item.name })
  else if (item.kind === 'conversation') {
    const problem = drafts.referenceConversation(chat.activeConversationId, {
      id: item.id,
      title: item.name
    })
    if (problem) {
      searchError.value = problem
      return
    }
  } else if (item.kind === 'todo' && item.todo) {
    if (!quoteTodo(current.value, item.todo)) {
      searchError.value = '引用已达上限，请先移除一个引用。'
      return
    }
  } else if (item.kind === 'skill') {
    if (!current.value.skillIds.includes(item.id)) current.value.skillIds.push(item.id)
  } else if (!current.value.tools.some((tool) => tool.id === item.id))
    current.value.tools.push({
      id: item.id,
      name: item.name,
      serverId: item.serverId!,
      serverName: item.serverName!
    })
  current.value.text = removeComposerTrigger(current.value.text, token)
  dismissed.value = true
  void nextTick(() => {
    input.value?.focus()
    input.value?.setSelectionRange(token.start, token.start)
    caret.value = token.start
  })
}
function keydown(event: KeyboardEvent): void {
  if (event.isComposing || composing.value || event.keyCode === 229) return
  if (
    trigger.value &&
    ['ArrowDown', 'ArrowUp', 'Enter', 'Escape'].includes(event.key) &&
    !event.shiftKey
  ) {
    event.preventDefault()
    if (event.key === 'Escape') {
      event.stopPropagation()
      dismissed.value = true
    } else if (event.key === 'Enter') {
      if (candidates.value[index.value]) select(candidates.value[index.value])
    } else {
      index.value = Math.max(
        0,
        Math.min(candidates.value.length - 1, index.value + (event.key === 'ArrowDown' ? 1 : -1))
      )
      void nextTick(() =>
        document
          .getElementById(`composer-option-${index.value}`)
          ?.scrollIntoView({ block: 'nearest' })
      )
    }
    return
  }
  if (
    event.key === 'Enter' &&
    !event.shiftKey &&
    !event.ctrlKey &&
    !event.altKey &&
    !event.metaKey
  ) {
    event.preventDefault()
    if (!busy.value) emit('send')
  }
}

async function acceptFiles(files: File[], owner: string, names?: string[]): Promise<void> {
  if (importing.has(owner)) {
    errors.value[owner] = '正在添加附件，请等当前批次处理完再试。'
    return
  }
  importing.add(owner)
  reading.value[owner] = (reading.value[owner] || 0) + 1
  errors.value[owner] = ''
  const failures: string[] = []
  try {
    for (const [index, file] of files.slice(0, maxComposerFiles).entries()) {
      if (!chat.conversations.some((conversation) => conversation.id === owner)) break
      const draft = drafts.get(owner)
      const name = names?.[index] || file.name
      if (draft.snapshots.length + draft.images.length >= maxComposerFiles) {
        failures.push('每份草稿最多添加 20 个文件。')
        break
      }
      const mediaType = supportedImageType(file, name)
      if (mediaType) {
        const imageBytes = draft.images.reduce((sum, entry) => sum + entry.size, 0)
        if (
          !file.size ||
          file.size > 8 * 1024 * 1024 ||
          imageBytes + file.size > 16 * 1024 * 1024 ||
          draft.images.length >= 4
        ) {
          failures.push(`${name}：单张限 8 MiB，总计限 16 MiB，最多 4 张图片。`)
          continue
        }
        try {
          const image = await chat.uploadComposerImage(owner, file, name, mediaType)
          if (drafts.drafts[owner] === draft) draft.images.push(image)
        } catch (error) {
          failures.push(error instanceof Error ? error.message : '图片上传失败。')
        }
      } else {
        if (!isTextContextFile(name, file.type)) {
          failures.push(`${name}：请选择 UTF-8 文本或 PNG、JPEG、WebP 图片。`)
          continue
        }
        if (
          file.size > maxComposerFileBytes ||
          draft.snapshots.reduce((sum, item) => sum + item.size, 0) + file.size >
            maxComposerTotalBytes
        ) {
          failures.push(`${name}：单文件限 100KB，文本总量限 256KB。`)
          continue
        }
        const content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
        if (content.includes('\0')) {
          failures.push(`${name}：不是文本文件。`)
          continue
        }
        draft.snapshots.push({ id: crypto.randomUUID(), name, size: file.size, content })
      }
    }
    if (files.length > maxComposerFiles) failures.push('单次最多添加 20 个文件，其余未读取。')
  } catch {
    failures.push('部分文件无法读取，请确认文件为 UTF-8 文本。')
  } finally {
    importing.delete(owner)
    reading.value[owner] -= 1
    errors.value[owner] = failures.join(' ')
  }
}
function supportedImageType(file: File, name: string): ImageDraft['mediaType'] | undefined {
  if (file.type === 'image/png' || file.type === 'image/jpeg' || file.type === 'image/webp')
    return file.type
  if (file.type && file.type !== 'application/octet-stream') return
  const extension = name.split('.').at(-1)?.toLowerCase()
  if (extension === 'png') return 'image/png'
  if (extension === 'jpeg' || extension === 'jpg') return 'image/jpeg'
  if (extension === 'webp') return 'image/webp'
  return undefined
}
async function selectImages(): Promise<void> {
  if (props.disabled || busy.value) return
  const owner = chat.activeConversationId
  const select = window.api?.fileContext?.selectImageFiles
  if (!select) {
    imagePicker.value?.click()
    return
  }
  reading.value[owner] = 1
  try {
    const files = (await select()).map(
      ({ name, mediaType, data }) => new File([new Uint8Array(data)], name, { type: mediaType })
    )
    if (files.length) await acceptFiles(files, owner)
  } catch (error) {
    errors.value[owner] = error instanceof Error ? error.message : '无法读取所选图片。'
  } finally {
    reading.value[owner] -= 1
  }
}
function pickImages(event: Event): void {
  const target = event.target as HTMLInputElement
  const files = [...(target.files ?? [])]
  target.value = ''
  if (files.length) void acceptFiles(files, chat.activeConversationId)
}
defineExpose({ selectImages })

function paste(event: ClipboardEvent): void {
  const files = Array.from(event.clipboardData?.files ?? [])
  if (!files.length) return
  event.preventDefault()
  void acceptFiles(files, chat.activeConversationId)
}
function drag(event: DragEvent): void {
  if (props.disabled) return
  if (
    event.dataTransfer?.types.some(
      (type) =>
        type === 'Files' ||
        type === conversationReferenceType ||
        (!props.plain && type === workspaceReferenceType)
    )
  ) {
    event.preventDefault()
    dragOver.value = true
  }
}
async function drop(event: DragEvent): Promise<void> {
  dragOver.value = false
  event.preventDefault()
  if (props.disabled || !event.dataTransfer) return
  const owner = chat.activeConversationId
  const conversationId = event.dataTransfer.getData(conversationReferenceType)
  if (conversationId) {
    const conversation = chat.conversations.find((item) => item.id === conversationId)
    errors.value[owner] = conversation
      ? drafts.referenceConversation(owner, { id: conversation.id, title: conversation.title })
      : '找不到这个会话。'
    return
  }
  const reference = event.dataTransfer.getData(workspaceReferenceType)
  if (reference) {
    if (props.plain) return
    const entry = parseWorkspaceReference(
      reference,
      owner,
      chat.activeWorkspace.workspacePath || ''
    )
    if (entry) chat.addWorkspaceReference(entry)
    else errors.value[owner] = '只能引用当前会话工作区中的文件。'
    return
  }
  const entries = Array.from(event.dataTransfer.items)
    .map((item) => item.webkitGetAsEntry?.())
    .filter((item): item is FileSystemEntry => Boolean(item))
  const fallback = Array.from(event.dataTransfer.files)
  if (!entries.some((entry) => entry.isDirectory)) {
    await acceptFiles(fallback, owner)
    return
  }
  const files: File[] = []
  const names: string[] = []
  let visited = 0
  async function visit(entry: FileSystemEntry, prefix = '', depth = 0): Promise<void> {
    if (++visited > 200 || depth > 6 || files.length >= maxComposerFiles) return
    const path = `${prefix}${entry.name}`
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) =>
        (entry as FileSystemFileEntry).file(resolve, reject)
      )
      files.push(file)
      names.push(path)
      return
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader()
    while (visited < 200 && files.length < maxComposerFiles) {
      const batch = await new Promise<FileSystemEntry[]>((resolve, reject) =>
        reader.readEntries(resolve, reject)
      )
      if (!batch.length) break
      for (const child of batch) await visit(child, `${path}/`, depth + 1)
    }
  }
  reading.value[owner] = (reading.value[owner] || 0) + 1
  try {
    for (const entry of entries) await visit(entry)
    await acceptFiles(files, owner, names)
    if (visited >= 200 || files.length >= maxComposerFiles)
      errors.value[owner] += ' 文件夹导入已达上限，其余文件未读取。'
  } catch {
    errors.value[owner] = '文件夹读取失败，请改为拖入单个文件。'
  } finally {
    reading.value[owner] -= 1
  }
}
onBeforeUnmount(() => {
  searchController?.abort()
  clearTimeout(searchTimer)
})
</script>

<template>
  <div
    class="composer-input"
    :class="{ dragging: dragOver }"
    @dragover="drag"
    @dragleave.self="dragOver = false"
    @drop.stop="drop"
  >
    <div
      v-if="
        tools.length ||
        current.snapshots.length ||
        current.images.length ||
        current.quotes.length ||
        current.conversations.length
      "
      class="draft-items"
    >
      <span
        v-for="item in current.conversations"
        :key="item.id"
        class="draft-chip conversation-chip"
        :title="`引用会话：${item.title}`"
        ><MessagesSquare :size="13" /><span class="draft-name">{{ item.title }}</span
        ><small>会话</small
        ><button
          type="button"
          :aria-label="`移除会话引用 ${item.title}`"
          @click="
            current.conversations = current.conversations.filter((entry) => entry.id !== item.id)
          "
        >
          <X :size="13" /></button
      ></span>
      <span
        v-for="quote in current.quotes"
        :key="quote.id"
        class="draft-chip quote-chip"
        :title="quote.text"
        ><Quote :size="13" /><span class="quote-copy"
          ><span class="draft-name">{{ quoteExcerpt(quote.text, 60) }}</span
          ><small>{{ quoteSourceLabel(quote) }}</small></span
        ><button
          type="button"
          :aria-label="`移除引用 ${quoteExcerpt(quote.text, 20)}`"
          @click="current.quotes = current.quotes.filter((item) => item.id !== quote.id)"
        >
          <X :size="13" /></button
      ></span>
      <span
        v-for="tool in tools"
        :key="tool.id"
        class="draft-chip"
        :title="`${tool.serverName} / ${tool.name}`"
        ><Hash :size="13" /><span class="draft-name">{{ tool.name }}</span
        ><button
          type="button"
          :aria-label="`移除工具 ${tool.name}`"
          @click="current.tools = current.tools.filter((item) => item.id !== tool.id)"
        >
          <X :size="13" /></button
      ></span>
      <span
        v-for="file in current.snapshots"
        :key="file.id"
        class="draft-chip"
        :title="`${file.name} · 文本附件`"
        ><FileText :size="13" /><span class="draft-name">{{ file.name }}</span
        ><small>{{ file.attachmentId ? '已上传' : '文本快照' }}</small
        ><button
          type="button"
          :aria-label="`移除快照 ${file.name}`"
          @click="current.snapshots = current.snapshots.filter((item) => item.id !== file.id)"
        >
          <X :size="13" /></button
      ></span>
      <span v-for="image in current.images" :key="image.id" class="image-draft"
        ><ChatAttachmentImage
          :id="image.id"
          :conversation-id="chat.activeConversationId"
          :name="image.name" /><span class="draft-name" :title="image.name">{{ image.name }}</span
        ><button
          type="button"
          :aria-label="`移除图片 ${image.name}`"
          @click="current.images = current.images.filter((item) => item.id !== image.id)"
        >
          <X :size="14" /></button
      ></span>
    </div>
    <p v-if="busy" class="input-notice" role="status">
      <LoaderCircle class="spin" :size="13" />正在读取文件…
    </p>
    <p
      v-if="errors[chat.activeConversationId] || drafts.persistenceError"
      class="input-notice error"
      role="alert"
    >
      {{ errors[chat.activeConversationId] || drafts.persistenceError }}
    </p>
    <input
      ref="imagePicker"
      type="file"
      accept="image/png,image/jpeg,image/webp"
      hidden
      multiple
      @change="pickImages"
    />
    <textarea
      ref="input"
      v-model="current.text"
      rows="1"
      :disabled="disabled"
      :placeholder="placeholder"
      aria-label="输入消息"
      :aria-expanded="Boolean(trigger)"
      aria-controls="composer-suggestions"
      :aria-activedescendant="trigger && candidates.length ? `composer-option-${index}` : undefined"
      @input="updateCaret"
      @click="updateCaret"
      @keyup.left="updateCaret"
      @keyup.right="updateCaret"
      @keydown="keydown"
      @compositionstart="composing = true"
      @compositionend="compositionEnd"
      @paste="paste"
      @blur="dismissed = true"
    />
    <div v-if="dragOver" class="drop-label">
      {{ plain ? '放开以添加附件或引用会话' : '放开以引用文件 · 支持多文件与文件夹' }}
    </div>
    <FloatingPanel :open="Boolean(trigger)" :anchor="input" :width="420">
      <div id="composer-suggestions" class="suggestions" role="listbox" aria-label="上下文联想">
        <header>
          <AtSign v-if="trigger?.kind === '@'" :size="14" /><Sparkles
            v-else-if="trigger?.kind === '/'"
            :size="14"
          /><MessagesSquare v-else-if="trigger?.kind === '&'" :size="14" /><Hash
            v-else
            :size="14"
          />{{
            trigger?.kind === '@'
              ? '文件和待办'
              : trigger?.kind === '/'
                ? '已安装 Skill'
                : trigger?.kind === '&'
                  ? '引用会话'
                  : '已配置 MCP 工具'
          }}<small>↑↓ 选择 · Enter 引用</small>
        </header>
        <p v-if="loading">正在搜索…</p>
        <p v-else-if="searchError">{{ searchError }}</p>
        <p v-else-if="!candidates.length">
          {{
            trigger?.kind === '#' && extensions.loadingCapabilityKeys.length
              ? '正在读取工具列表…'
              : '没有匹配项，可继续输入或按 Esc 关闭。'
          }}
        </p>
        <button
          v-for="(item, at) in candidates"
          :id="`composer-option-${at}`"
          :key="item.id"
          type="button"
          role="option"
          :aria-selected="at === index"
          :class="{ selected: at === index }"
          @mousedown.prevent="select(item)"
          @mouseenter="index = at"
        >
          <Folder v-if="item.kind === 'directory'" :size="15" /><FileText
            v-else-if="item.kind === 'file'"
            :size="15"
          /><Sparkles v-else-if="item.kind === 'skill'" :size="15" /><MessagesSquare
            v-else-if="item.kind === 'conversation'"
            :size="15"
          /><ListTodo v-else-if="item.kind === 'todo'" :size="15" /><Hash v-else :size="15" /><span
            ><strong>{{ item.name }}</strong
            ><small>{{ item.detail }}</small></span
          >
        </button>
      </div>
    </FloatingPanel>
  </div>
</template>

<style scoped>
.composer-input {
  --composer-input-padding: 9px;
  --composer-input-min-height: calc(1lh + 2 * var(--composer-input-padding));
  position: relative;
  display: flex;
  min-width: 0;
  min-height: var(--composer-input-min-height);
  flex-direction: column;
  border-radius: var(--ui-radius);
  font-size: 14px;
  line-height: 22px;
}
.composer-input.dragging {
  outline: 1px solid var(--ui-accent);
  background: rgba(var(--ui-accent-rgb), 0.06);
}
textarea {
  display: block;
  width: 100%;
  min-height: var(--composer-input-min-height);
  max-height: min(27dvh, 220px);
  field-sizing: content;
  flex: 0 1 auto;
  overflow-y: auto;
  overscroll-behavior: contain;
  resize: none;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  padding: var(--composer-input-padding) var(--composer-gutter, 12px);
}
textarea:placeholder-shown {
  white-space: nowrap;
}
textarea::placeholder {
  color: var(--ui-muted);
}
textarea:disabled {
  cursor: not-allowed;
  opacity: 0.72;
}
.draft-items {
  display: flex;
  min-height: 0;
  max-height: var(--composer-attachments-max-height);
  flex: 0 1 auto;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 6px;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 10px var(--composer-gutter, 12px) 0;
}
.draft-chip,
.image-draft {
  display: inline-flex;
  min-width: 0;
  max-width: min(320px, 100%);
  min-height: 28px;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--composer-chip-border, var(--ui-border));
  border-radius: 6px;
  background: var(--composer-chip-bg, transparent);
  color: var(--ui-secondary);
  padding: 2px 4px 2px 7px;
  font-size: 12px;
}
.draft-chip > svg,
.draft-chip small {
  flex: 0 0 auto;
  color: var(--ui-muted);
}
.draft-chip small {
  font-size: 10px;
}
.conversation-chip > svg {
  color: var(--ui-accent);
}
.quote-chip {
  border-color: rgba(var(--ui-accent-rgb), 0.28);
  background: rgba(var(--ui-accent-rgb), 0.06);
}
.quote-chip > svg {
  color: var(--ui-accent);
}
.quote-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  line-height: 1.25;
}
.draft-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.draft-items button {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  place-items: center;
  padding: 0;
  color: var(--ui-muted);
  border: 0;
  border-radius: 4px;
  background: transparent;
  cursor: pointer;
}
.draft-items button:hover {
  color: var(--ui-text);
  background: var(--ui-hover);
}
.image-draft :deep(img) {
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  border-radius: 4px;
  object-fit: contain;
}
.input-notice {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 4px var(--composer-gutter, 12px);
  font-size: 11px;
  color: var(--ui-muted);
}
.input-notice.error {
  color: var(--ui-danger);
}
.drop-label {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: var(--ui-elevated);
  opacity: 0.95;
  border-radius: 10px;
  pointer-events: none;
  color: var(--ui-accent);
  font-size: 12px;
}
.suggestions {
  padding: 5px;
}
.suggestions header {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--ui-muted);
  font-size: 12px;
  padding: 8px;
}
.suggestions header small {
  margin-left: auto;
  font-size: 10px;
  color: var(--ui-subtle);
}
.suggestions button {
  display: flex;
  width: 100%;
  gap: 9px;
  align-items: center;
  text-align: left;
  padding: 8px;
  background: none;
  border: 0;
  border-radius: 7px;
  color: var(--ui-text);
  cursor: pointer;
}
.suggestions button.selected {
  background: var(--ui-hover);
}
.suggestions button > span {
  min-width: 0;
  display: grid;
  gap: 3px;
}
.suggestions strong {
  font-weight: 500;
  font-size: 12px;
}
.suggestions small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ui-subtle);
  font-size: 10px;
}
.suggestions p {
  margin: 10px;
  font-size: 12px;
  color: var(--ui-muted);
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
