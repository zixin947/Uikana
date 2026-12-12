<script lang="ts">
import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/common'
import katex from 'katex'
import texmath from 'markdown-it-texmath'
import taskLists from 'markdown-it-task-lists'
import 'highlight.js/styles/github-dark-dimmed.css'
import 'katex/dist/katex.min.css'
import 'markdown-it-texmath/css/texmath.css'
import { fileIconUrl } from '../../lib/fileIcons'
import { looksLikeFileName } from '../../lib/fileReference'
import { applyLinkRules } from '../../lib/markdownLinks'
import { alignOpeningPunctuation } from '../../lib/markdownTypography'
const languageAliases: Record<string, string> = {
  csharp: 'csharp',
  html: 'xml',
  js: 'javascript',
  jsx: 'javascript',
  py: 'python',
  shell: 'bash',
  sh: 'bash',
  ts: 'typescript',
  tsx: 'typescript',
  vue: 'xml',
  zsh: 'bash'
}

let mermaidId = 0
let mermaidModulePromise: Promise<(typeof import('mermaid'))['default']> | null = null

// 仅在消息包含 Mermaid 时加载图表库，避免增加普通消息的首屏负担。
async function getMermaid(): Promise<(typeof import('mermaid'))['default']> {
  if (!mermaidModulePromise) {
    mermaidModulePromise = import('mermaid').then(({ default: mermaid }) => {
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: 'strict',
        theme: 'dark',
        fontFamily: 'Inter, system-ui, sans-serif',
        suppressErrorRendering: true,
        themeVariables: {
          primaryColor: '#2a251d',
          primaryTextColor: '#f5efe2',
          primaryBorderColor: '#bb9955',
          lineColor: '#bb9955',
          secondaryColor: '#20242c',
          tertiaryColor: '#15171d'
        }
      })

      return mermaid
    })
  }

  return mermaidModulePromise
}

// 创建单例 MarkdownIt，统一处理 GFM、代码、公式、链接和 Mermaid 占位符。
function createMarkdownRenderer(): MarkdownIt {
  const renderer = new MarkdownIt({
    html: false,
    linkify: true,
    breaks: true,
    typographer: false
  })

  applyLinkRules(renderer)
  alignOpeningPunctuation(renderer)
  renderer.use(taskLists, {
    enabled: false,
    label: false
  })
  renderer.use(texmath, {
    engine: katex,
    delimiters: ['dollars', 'brackets', 'beg_end'],
    katexOptions: {
      throwOnError: false,
      strict: false,
      trust: false
    }
  })

  const defaultLinkOpen =
    renderer.renderer.rules.link_open ??
    ((tokens, index, options, _environment, self) => self.renderToken(tokens, index, options))

  renderer.renderer.rules.link_open = (tokens, index, options, environment, self) => {
    tokens[index]?.attrSet('target', '_blank')
    tokens[index]?.attrSet('rel', 'noopener noreferrer')

    return defaultLinkOpen(tokens, index, options, environment, self)
  }

  // 行内代码是文件名或路径时，显示为带文件图标的可点击标签。
  const defaultCodeInline = renderer.renderer.rules.code_inline
  renderer.renderer.rules.code_inline = (tokens, index, options, environment, self) => {
    const content = tokens[index]?.content ?? ''
    if (!looksLikeFileName(content))
      return defaultCodeInline
        ? defaultCodeInline(tokens, index, options, environment, self)
        : `<code>${renderer.utils.escapeHtml(content)}</code>`
    const name = content.slice(content.lastIndexOf('/') + 1)
    const theme = (environment as { theme?: 'light' | 'dark' } | undefined)?.theme ?? 'dark'
    const icon = escapeAttribute(fileIconUrl(name, false, false, theme))
    return `<code class="file-ref" role="button" tabindex="0" title="打开 ${escapeAttribute(content)}" data-file-ref="${escapeAttribute(content)}"><img class="file-ref-icon" src="${icon}" alt="" draggable="false">${renderer.utils.escapeHtml(content)}</code>`
  }

  renderer.renderer.rules.table_open = () => '<div class="markdown-table-scroll"><table>'
  renderer.renderer.rules.table_close = () => '</table></div>'

  renderer.renderer.rules.fence = (tokens, index) => {
    const token = tokens[index]

    if (!token) {
      return ''
    }

    const language = token.info.trim().split(/\s+/)[0]?.toLowerCase() ?? ''
    const escapedLanguage = renderer.utils.escapeHtml(language || 'text')
    const escapedCode = renderer.utils.escapeHtml(token.content)

    if (language === 'mermaid') {
      return [
        `<div class="markdown-mermaid" data-mermaid-source="${escapeAttribute(token.content)}">`,
        '<div class="markdown-mermaid-source">',
        '<span>Mermaid</span>',
        `<pre><code>${escapedCode}</code></pre>`,
        '</div>',
        '</div>'
      ].join('')
    }

    const highlightedCode = highlightCode(token.content, language)

    return [
      '<div class="markdown-code-block">',
      '<div class="markdown-code-header">',
      `<span>${escapedLanguage}</span>`,
      '<div class="markdown-code-actions"><button class="markdown-code-wrap" type="button" aria-pressed="false">折行</button><button class="markdown-code-copy" type="button">复制</button></div>',
      '</div>',
      `<pre><code class="hljs language-${escapedLanguage}">${highlightedCode}</code></pre>`,
      '</div>'
    ].join('')
  }

  return renderer
}

// 已知语言使用 highlight.js；未知语言按纯文本安全展示。
function highlightCode(code: string, language: string): string {
  const normalizedLanguage = languageAliases[language] ?? language

  if (normalizedLanguage && hljs.getLanguage(normalizedLanguage)) {
    return hljs.highlight(code, {
      language: normalizedLanguage,
      ignoreIllegals: true
    }).value
  }

  return markdown.utils.escapeHtml(code)
}

// Mermaid 源码放在 data 属性中，需要额外转义引号和换行。
function escapeAttribute(value: string): string {
  return markdown.utils
    .escapeHtml(value)
    .replace(/\r/g, '&#13;')
    .replace(/\n/g, '&#10;')
    .replace(/'/g, '&#39;')
}

// Markdown 更新后重新渲染图表；流式阶段解析失败时保留源码等待下一次更新。

const markdown = createMarkdownRenderer()
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Maximize2, Minus, Plus, X } from '@lucide/vue'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { workspaceRelativePath } from '../../lib/fileReference'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useWorkspaceFilesStore } from '../../stores/workspaceFiles'

const props = defineProps<{
  content: string
}>()

const rootRef = ref<HTMLElement | null>(null)
const lightbox = ref<{ src: string; label: string; owned: boolean } | null>(null)
const lightboxRef = ref<HTMLElement | null>(null)
const zoom = ref(1)
const lightboxOpen = computed(() => Boolean(lightbox.value))
function closeLightbox(): void {
  if (lightbox.value?.owned) URL.revokeObjectURL(lightbox.value.src)
  lightbox.value = null
  zoom.value = 1
}
useDialogFocus(lightboxRef, lightboxOpen, closeLightbox)
function openMedia(target: Element): boolean {
  const graph = target.closest<HTMLElement>('.markdown-mermaid.rendered')
  const svg = graph?.querySelector('svg')
  const image = target.closest<HTMLImageElement>('img')
  if (!svg && !image) return false
  closeLightbox()
  if (svg)
    lightbox.value = {
      src: URL.createObjectURL(
        new Blob([new XMLSerializer().serializeToString(svg)], { type: 'image/svg+xml' })
      ),
      label: 'Mermaid 图表',
      owned: true
    }
  else if (image)
    lightbox.value = {
      src: image.currentSrc || image.src,
      label: image.alt || '图片',
      owned: false
    }
  return true
}
function mediaKey(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || !(event.target instanceof Element)) return
  const fileRef = event.target.closest<HTMLElement>('.file-ref')
  if (fileRef?.dataset.fileRef) {
    event.preventDefault()
    void openFileReference(fileRef.dataset.fileRef)
    return
  }
  if (openMedia(event.target)) event.preventDefault()
}
let mermaidRenderVersion = 0
let mermaidRenderTimer: number | null = null
const mermaidRenderDelayMs = 250

interface CachedMermaidResult {
  svg: string
  bindFunctions?: (element: Element) => void
}

const mermaidRenderCache = new Map<string, CachedMermaidResult>()

const ui = useInterfaceStore()
const chatStore = useChatStore()
const workspaceFiles = useWorkspaceFilesStore()
const renderedHtml = computed(() =>
  markdown.render(props.content, { theme: ui.effectiveTheme === 'light' ? 'light' : 'dark' })
)

// 点击文件标签：有相对路径时直接预览；只有文件名时在工作区里搜索，唯一命中就打开。
async function openFileReference(text: string): Promise<void> {
  const root = chatStore.activeWorkspace.workspacePath
  if (!root) {
    ui.notify('当前会话没有工作文件夹，无法打开文件')
    return
  }
  const name = text.slice(text.lastIndexOf('/') + 1)
  const path = workspaceRelativePath(text, root)
  if (path) {
    await workspaceFiles.selectWorkspaceEntry({ kind: 'file', path, name, size: 0 })
    return
  }
  workspaceFiles.searchQuery = name
  await workspaceFiles.searchWorkspace()
  const matches = workspaceFiles.searchResults.filter(
    (entry) => entry.kind === 'file' && entry.name === name
  )
  if (matches.length === 1) {
    workspaceFiles.searchQuery = ''
    await workspaceFiles.selectWorkspaceEntry(matches[0])
    return
  }
  ui.explorerOpen = true
  ui.explorerTab = 'files'
  if (!matches.length) ui.notify(`工作区中没有找到 ${name}`)
}

async function renderMermaidBlocks(): Promise<void> {
  const root = rootRef.value

  if (!root) {
    return
  }

  const blocks = [...root.querySelectorAll<HTMLElement>('.markdown-mermaid')]

  if (blocks.length === 0) {
    return
  }

  const currentVersion = ++mermaidRenderVersion
  const mermaid = await getMermaid()

  for (const block of blocks) {
    if (currentVersion !== mermaidRenderVersion || !block.isConnected) {
      return
    }

    const source = block.dataset.mermaidSource?.trim() ?? ''

    if (!source) {
      continue
    }

    try {
      const cachedResult = mermaidRenderCache.get(source)

      if (cachedResult) {
        applyMermaidResult(block, cachedResult)
        continue
      }

      const parsed = await mermaid.parse(source, {
        suppressErrors: true
      })

      if (!parsed) {
        block.classList.add('invalid')
        continue
      }

      const result = await mermaid.render(`uikana-mermaid-${++mermaidId}`, source)

      if (currentVersion !== mermaidRenderVersion || !block.isConnected) {
        return
      }

      const cachedResultValue: CachedMermaidResult = {
        svg: result.svg,
        ...(result.bindFunctions ? { bindFunctions: result.bindFunctions } : {})
      }

      mermaidRenderCache.set(source, cachedResultValue)

      // 单条消息不应无限缓存用户生成的不同图表源码。
      if (mermaidRenderCache.size > 8) {
        const oldestSource = mermaidRenderCache.keys().next().value

        if (typeof oldestSource === 'string') {
          mermaidRenderCache.delete(oldestSource)
        }
      }

      applyMermaidResult(block, cachedResultValue)
    } catch {
      block.classList.add('invalid')
    }
  }
}

function applyMermaidResult(block: HTMLElement, result: CachedMermaidResult): void {
  block.innerHTML = result.svg
  block.classList.add('rendered')
  block.tabIndex = 0
  block.setAttribute('role', 'button')
  block.setAttribute('aria-label', '放大 Mermaid 图表')
  result.bindFunctions?.(block)
}

// 流式文本会频繁变化，防抖后只在短暂停顿时执行昂贵的图表解析与渲染。
function scheduleMermaidRender(delay = mermaidRenderDelayMs): void {
  if (mermaidRenderTimer !== null) {
    window.clearTimeout(mermaidRenderTimer)
  }

  if (!renderedHtml.value.includes('class="markdown-mermaid"')) return
  mermaidRenderTimer = window.setTimeout(async () => {
    mermaidRenderTimer = null
    await nextTick()
    await renderMermaidBlocks()
  }, delay)
}

// 通过事件委托复制代码块，避免为流式更新中的每个代码块单独绑定监听器。
async function handleMarkdownClick(event: MouseEvent): Promise<void> {
  const target = event.target

  if (!(target instanceof Element)) {
    return
  }

  const wrapButton = target.closest<HTMLButtonElement>('.markdown-code-wrap')
  if (wrapButton) {
    const wrapped =
      wrapButton.closest('.markdown-code-block')?.classList.toggle('code-wrapped') ?? false
    wrapButton.setAttribute('aria-pressed', String(wrapped))
    wrapButton.textContent = wrapped ? '取消折行' : '折行'
    return
  }
  if (!target.closest('a') && openMedia(target)) return
  const fileRef = target.closest<HTMLElement>('.file-ref')
  if (fileRef?.dataset.fileRef) {
    await openFileReference(fileRef.dataset.fileRef)
    return
  }
  const copyButton = target.closest<HTMLButtonElement>('.markdown-code-copy')

  if (!copyButton) {
    return
  }

  const code = copyButton.closest('.markdown-code-block')?.querySelector('code')?.textContent ?? ''

  try {
    await navigator.clipboard.writeText(code)
    copyButton.textContent = '已复制'

    window.setTimeout(() => {
      if (copyButton.isConnected) {
        copyButton.textContent = '复制'
      }
    }, 2000)
  } catch {
    copyButton.textContent = '复制失败'
  }
}

onMounted(() => {
  scheduleMermaidRender(0)
})

onBeforeUnmount(() => {
  closeLightbox()
  mermaidRenderVersion += 1

  if (mermaidRenderTimer !== null) {
    window.clearTimeout(mermaidRenderTimer)
    mermaidRenderTimer = null
  }

  mermaidRenderCache.clear()
})

watch(
  renderedHtml,
  () => {
    mermaidRenderVersion += 1
    scheduleMermaidRender()
  },
  {
    flush: 'post'
  }
)
</script>

<template>
  <!-- MarkdownIt 已禁用原始 HTML，动态内容会在进入 v-html 前完成转义或安全渲染。 -->
  <!-- eslint-disable vue/no-v-html -->
  <div
    ref="rootRef"
    class="markdown-body"
    @click="handleMarkdownClick"
    @keydown="mediaKey"
    v-html="renderedHtml"
  />
  <!-- eslint-enable vue/no-v-html -->
  <Teleport to="body">
    <div v-if="lightbox" class="media-lightbox" @click.self="closeLightbox">
      <section
        ref="lightboxRef"
        role="dialog"
        aria-modal="true"
        :aria-label="lightbox.label"
        class="lightbox-dialog"
      >
        <header>
          <span>{{ lightbox.label }}</span
          ><button type="button" aria-label="缩小预览" @click="zoom = Math.max(0.25, zoom - 0.25)">
            <Minus :size="16" /></button
          ><small>{{ Math.round(zoom * 100) }}%</small
          ><button type="button" aria-label="放大预览" @click="zoom = Math.min(4, zoom + 0.25)">
            <Plus :size="16" /></button
          ><button type="button" aria-label="适应窗口" @click="zoom = 1">
            <Maximize2 :size="16" /></button
          ><button type="button" aria-label="关闭放大预览" @click="closeLightbox">
            <X :size="18" />
          </button>
        </header>
        <div class="lightbox-scroll">
          <img
            :src="lightbox.src"
            :alt="lightbox.label"
            :style="{ width: `${zoom * 100}%`, maxWidth: zoom === 1 ? '100%' : 'none' }"
          />
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.markdown-body :deep(.markdown-code-actions) {
  display: flex;
  align-items: center;
  gap: 6px;
}
.markdown-body :deep(.markdown-code-wrap) {
  border: 0;
  background: transparent;
  color: var(--ui-muted);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}
.markdown-body :deep(.code-wrapped pre),
.markdown-body :deep(.code-wrapped code) {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.markdown-body :deep(img),
.markdown-body :deep(.markdown-mermaid.rendered) {
  cursor: zoom-in;
}
.media-lightbox {
  position: fixed;
  inset: 0;
  z-index: 1500;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(0, 0, 0, 0.72);
}
.lightbox-dialog {
  display: flex;
  flex-direction: column;
  width: min(1100px, 100%);
  max-height: calc(100vh - 48px);
  min-height: 0;
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 12px;
  overflow: hidden;
  box-shadow: var(--ui-shadow);
}
.lightbox-dialog header {
  display: flex;
  align-items: center;
  padding: 10px;
  gap: 8px;
  flex-shrink: 0;
}
.lightbox-dialog header span {
  flex: 1;
  font-size: 12px;
  color: var(--ui-muted);
}
.lightbox-dialog button {
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  background: transparent;
  color: var(--ui-text);
  border: 0;
  border-radius: 5px;
  cursor: pointer;
}
.lightbox-dialog button:hover {
  background: var(--ui-hover);
}
.lightbox-dialog small {
  font-size: 11px;
  color: var(--ui-muted);
}
.lightbox-scroll {
  overflow: auto;
  min-height: 0;
  padding: 16px;
}
.lightbox-scroll img {
  display: block;
  height: auto;
  margin: auto;
}

.markdown-body {
  min-width: 0;
  color: inherit;
  font-size: 14px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.markdown-body :deep(> :first-child) {
  margin-top: 0;
}

.markdown-body :deep(> :last-child) {
  margin-bottom: 0;
}

.markdown-body :deep(p) {
  margin: 0.55em 0;
}
@supports not (hanging-punctuation: first allow-end) {
  .markdown-body :deep(p.leading-punctuation) {
    text-indent: -0.35em;
  }
}

.markdown-body :deep(h1),
.markdown-body :deep(h2),
.markdown-body :deep(h3),
.markdown-body :deep(h4) {
  margin: 1em 0 0.45em;
  color: var(--ui-text);
  line-height: 1.35;
}

.markdown-body :deep(h1) {
  font-size: 20px;
}

.markdown-body :deep(h2) {
  font-size: 18px;
}

.markdown-body :deep(h3) {
  font-size: 16px;
}

.markdown-body :deep(h4) {
  font-size: 14px;
}

.markdown-body :deep(ul),
.markdown-body :deep(ol) {
  margin: 0.55em 0;
  padding-left: 1.6em;
}

.markdown-body :deep(li + li) {
  margin-top: 0.24em;
}

.markdown-body :deep(.task-list-item) {
  list-style: none;
}

.markdown-body :deep(.task-list-item input) {
  margin: 0 7px 0 -1.35em;
  accent-color: var(--ui-accent);
}

.markdown-body :deep(blockquote) {
  margin: 0.75em 0;
  border-left: 3px solid rgba(var(--ui-accent-rgb), 0.62);
  background: rgba(var(--ui-accent-rgb), 0.07);
  color: var(--ui-text);
  padding: 0.45em 0.85em;
}

.markdown-body :deep(a) {
  color: var(--ui-accent);
  text-decoration-color: rgba(var(--ui-accent-rgb), 0.45);
  text-underline-offset: 3px;
}

.markdown-body :deep(a:hover) {
  color: var(--ui-accent);
}

.markdown-body :deep(code:not(pre code)) {
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.055);
  color: rgba(var(--ui-text-rgb), 0.9);
  font-family:
    ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New',
    monospace;
  font-size: 0.875em;
  padding: 0 5px;
}

.markdown-body :deep(code.file-ref) {
  display: inline-flex;
  align-items: center;
  gap: 0.25em;
  max-width: 100%;
  padding: 0 0.35em;
  vertical-align: -0.1em;
  overflow-wrap: anywhere;
  cursor: pointer;
  transition: background-color 120ms ease;
}

.markdown-body :deep(code.file-ref:hover),
.markdown-body :deep(code.file-ref:focus-visible) {
  background: rgba(var(--ui-text-rgb), 0.1);
  outline: none;
}

.markdown-body :deep(.file-ref-icon) {
  display: inline-block;
  width: 1.05em;
  height: 1.05em;
  flex: none;
  margin: 0;
  border: 0;
  border-radius: 0;
  pointer-events: none;
}

.markdown-body :deep(.markdown-code-block) {
  min-width: 0;
  overflow: hidden;
  margin: 0.85em 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: var(--ui-bg);
}

.markdown-body :deep(.markdown-code-header) {
  display: flex;
  min-height: 34px;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-subtle);
  font-size: 11px;
  font-weight: 750;
  padding: 0 10px 0 12px;
}

.markdown-body :deep(.markdown-code-copy) {
  min-height: 26px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
  font-size: 11px;
  padding: 0 7px;
}

.markdown-body :deep(.markdown-code-copy:hover) {
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
}

.markdown-body :deep(.markdown-code-block pre) {
  max-width: 100%;
  margin: 0;
  overflow: auto;
}

.markdown-body :deep(.markdown-code-block code) {
  display: block;
  min-width: max-content;
  background: transparent;
  font-family: 'SFMono-Regular', Consolas, monospace;
  font-size: 12px;
  line-height: 1.65;
  padding: 13px 14px;
}

.markdown-body :deep(.markdown-table-scroll) {
  max-width: 100%;
  overflow-x: auto;
  margin: 0.85em 0;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
}

.markdown-body :deep(table) {
  width: 100%;
  min-width: 420px;
  border-collapse: collapse;
  background: transparent;
}

.markdown-body :deep(th),
.markdown-body :deep(td) {
  border-bottom: 1px solid var(--ui-border);
  padding: 8px 12px;
  text-align: left;
  vertical-align: top;
}

.markdown-body :deep(tr:last-child td) {
  border-bottom: 0;
}

.markdown-body :deep(th) {
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  font-size: 0.875em;
  font-weight: 600;
}

.markdown-body :deep(td) {
  color: rgba(var(--ui-text-rgb), 0.9);
  font-size: 0.875em;
}

.markdown-body :deep(hr) {
  margin: 1em 0;
  border: 0;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.2);
}

.markdown-body :deep(img) {
  display: block;
  max-width: 100%;
  height: auto;
  margin: 0.85em 0;
  border-radius: 8px;
}

.markdown-body :deep(.katex-display) {
  max-width: 100%;
  overflow-x: auto;
  overflow-y: hidden;
  padding: 0.35em 0;
}

.markdown-body :deep(.markdown-mermaid) {
  max-width: 100%;
  overflow: auto;
  margin: 0.85em 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: var(--ui-bg);
  padding: 12px;
}

.markdown-body :deep(.markdown-mermaid.rendered) {
  background: var(--ui-bg);
}

.markdown-body :deep(.markdown-mermaid svg) {
  display: block;
  max-width: 100%;
  height: auto;
  margin: 0 auto;
}

.markdown-body :deep(.markdown-mermaid-source > span) {
  display: block;
  margin-bottom: 8px;
  color: var(--ui-accent);
  font-size: 11px;
  font-weight: 800;
}

.markdown-body :deep(.markdown-mermaid-source pre) {
  margin: 0;
  overflow: auto;
  color: var(--ui-text);
  font-family: 'SFMono-Regular', Consolas, monospace;
  font-size: 12px;
  white-space: pre;
}

.markdown-body :deep(.markdown-mermaid.invalid) {
  border-color: rgba(var(--ui-danger-rgb), 0.28);
}
</style>
