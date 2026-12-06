<script setup lang="ts">
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { markdown } from '@codemirror/lang-markdown'
import { syntaxTree } from '@codemirror/language'
import { Compartment, EditorState } from '@codemirror/state'
import type { Range } from '@codemirror/state'
import { Decoration, EditorView, keymap, ViewPlugin, WidgetType } from '@codemirror/view'
import type { DecorationSet, ViewUpdate } from '@codemirror/view'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isMap, isScalar, isSeq, parseDocument } from 'yaml'
import { vaultImage, vaultQuery, vaultRequestJson } from '../../lib/vault'

const props = defineProps<{ vaultId: string; path: string; content: string; source: boolean }>()
const emit = defineEmits<{
  change: [content: string]
  follow: [link: string]
  save: []
  error: [cause: unknown]
}>()
const host = ref<HTMLElement | null>(null)
const preview = new Compartment()
let editor: EditorView | undefined

const scrollKey = 'uikana:vault:scroll:' + props.vaultId + ':' + props.path

interface Property {
  name: string
  value: string | boolean | number | null
  from: number
  to: number
}

const properties = computed<Property[]>(() => {
  const matched = props.content.match(/^\uFEFF?---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/)
  if (!matched) return []
  const offset = matched[0].indexOf('\n') + 1
  const yaml = parseDocument(matched[1])
  if (yaml.errors.length || !isMap(yaml.contents)) return []
  return yaml.contents.items.flatMap(({ key, value }) => {
    if (!isScalar(key) || typeof key.value !== 'string') return []
    if (isSeq(value)) {
      const labels = value.items.map((node) => (isScalar(node) ? String(node.value ?? '') : '…'))
      return [{ name: key.value, value: labels.join(', '), from: -1, to: -1 }]
    }
    if (!isScalar(value) || !value.range) return []
    const scalar = value.value
    const readable =
      scalar === null ||
      typeof scalar === 'boolean' ||
      typeof scalar === 'number' ||
      typeof scalar === 'string'
    if (!readable) return []
    return [
      {
        name: key.value,
        value: scalar,
        from: offset + value.range[0],
        to: offset + value.range[1]
      }
    ]
  })
})

function editProperty(property: Property, event: Event): void {
  const input = event.target
  if (!(input instanceof HTMLInputElement) || property.from < 0) return
  let value: string
  if (typeof property.value === 'boolean') {
    value = String(input.checked)
  } else if (typeof property.value === 'number') {
    if (input.value.trim() === '' || !Number.isFinite(input.valueAsNumber)) return
    value = String(input.valueAsNumber)
  } else {
    value = JSON.stringify(input.value)
  }
  const content = props.content.slice(0, property.from) + value + props.content.slice(property.to)
  emit('change', content)
}

class LinkPreview extends WidgetType {
  constructor(
    readonly link: string,
    readonly label: string
  ) {
    super()
  }

  eq(other: LinkPreview): boolean {
    return this.link === other.link && this.label === other.label
  }

  toDOM(): HTMLElement {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'vault-wiki-link'
    button.textContent = this.label
    button.title = this.link
    button.addEventListener('click', () => emit('follow', this.link))
    return button
  }
}

class ImagePreview extends WidgetType {
  private url?: string
  private released = false

  constructor(
    readonly source: string,
    readonly alt: string
  ) {
    super()
  }

  eq(other: ImagePreview): boolean {
    return this.source === other.source && this.alt === other.alt
  }

  toDOM(): HTMLElement {
    const figure = document.createElement('span')
    figure.className = 'vault-image-preview'
    figure.textContent = this.alt
    void vaultImage(props.vaultId, props.path, this.source)
      .then((blob) => {
        if (this.released) return
        this.url = URL.createObjectURL(blob)
        const image = document.createElement('img')
        image.alt = this.alt
        image.src = this.url
        figure.replaceChildren(image)
      })
      .catch(() => {
        if (!this.released) figure.textContent = '图片不可用 · ' + this.alt
      })
    return figure
  }

  destroy(): void {
    this.released = true
    if (this.url) URL.revokeObjectURL(this.url)
  }
}

const inlineStyles: Record<string, string> = {
  StrongEmphasis: 'vault-md-strong',
  Emphasis: 'vault-md-emphasis',
  Strikethrough: 'vault-md-strike',
  InlineCode: 'vault-md-code',
  Blockquote: 'vault-md-quote'
}
const endMarkers = new Set(['HeaderMark', 'EmphasisMark', 'QuoteMark', 'StrikethroughMark'])

function visibleDecorations(view: EditorView): DecorationSet {
  const syntax = syntaxTree(view.state)
  const found: Range<Decoration>[] = []
  function editingLine(from: number): boolean {
    const line = view.state.doc.lineAt(from)
    return view.state.selection.ranges.some(
      (range) => range.from <= line.to && range.to >= line.from
    )
  }

  for (const { from, to } of view.visibleRanges) {
    syntax.iterate({
      from,
      to,
      enter(node) {
        const tag = inlineStyles[node.name]
        if (tag && node.to > node.from) {
          found.push(Decoration.mark({ class: tag }).range(node.from, node.to))
        }
        if (node.name.startsWith('ATXHeading')) {
          found.push(
            Decoration.line({ class: 'vault-md-heading' + node.name.at(-1) }).range(
              view.state.doc.lineAt(node.from).from
            )
          )
        }
        if (endMarkers.has(node.name) && !editingLine(node.from)) {
          found.push(Decoration.replace({}).range(node.from, node.to))
        }
      }
    })
    const text = view.state.sliceDoc(from, to)
    const references = /(!?)\[\[([^\]\r\n]+)\]\]|!\[([^\]\r\n]*)\]\(([^)\r\n]+)\)/g
    for (const match of text.matchAll(references)) {
      const start = from + (match.index ?? 0)
      if (editingLine(start)) continue
      let node = syntax.resolveInner(start, 1)
      while (node.parent && !['InlineCode', 'FencedCode', 'CodeBlock'].includes(node.name)) {
        node = node.parent
      }
      if (['InlineCode', 'FencedCode', 'CodeBlock'].includes(node.name)) continue
      const wiki = match[2]
      const alt = wiki?.split('|')[1] ?? match[3]
      const target = wiki?.split('|')[0] ?? match[4] ?? ''
      if (!target || /^[a-z][a-z\d+.-]*:|^\//i.test(target)) continue
      const label = alt || target
      const widget =
        match[1] || !wiki ? new ImagePreview(target, label) : new LinkPreview(wiki, label)
      found.push(Decoration.replace({ widget }).range(start, start + match[0].length))
    }
  }
  return Decoration.set(found, true)
}

const livePreview = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet
    constructor(view: EditorView) {
      this.decorations = visibleDecorations(view)
    }
    update(update: ViewUpdate): void {
      if (
        update.docChanged ||
        update.viewportChanged ||
        update.selectionSet ||
        syntaxTree(update.startState) !== syntaxTree(update.state)
      ) {
        this.decorations = visibleDecorations(update.view)
      }
    }
  },
  { decorations: (plugin) => plugin.decorations }
)

async function insertImage(view: EditorView, file: File): Promise<void> {
  try {
    const result = await vaultRequestJson<{ path: string }>(
      vaultQuery('/' + props.vaultId + '/media', { path: props.path }),
      { method: 'POST', headers: { 'Content-Type': file.type }, body: file }
    )
    if (view === editor) view.dispatch(view.state.replaceSelection('![[' + result.path + ']]'))
  } catch (cause) {
    emit('error', cause)
  }
}

onMounted(() => {
  if (!host.value) return
  const crlf = props.content.includes('\r\n') && !/(?<!\r)\n/.test(props.content)
  editor = new EditorView({
    parent: host.value,
    state: EditorState.create({
      doc: props.content,
      extensions: [
        EditorState.lineSeparator.of(crlf ? '\r\n' : '\n'),
        markdown(),
        history(),
        keymap.of([
          {
            key: 'Mod-s',
            run: () => {
              emit('save')
              return true
            }
          },
          ...defaultKeymap,
          ...historyKeymap
        ]),
        preview.of(props.source ? [] : livePreview),
        EditorView.lineWrapping,
        EditorView.contentAttributes.of({ 'aria-label': '编辑笔记' }),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) emit('change', update.state.sliceDoc())
        }),
        EditorView.domEventHandlers({
          paste: (event, view) => {
            const file = Array.from(event.clipboardData?.files ?? []).find((item) =>
              item.type.startsWith('image/')
            )
            if (!file) return false
            void insertImage(view, file)
            return true
          }
        })
      ]
    })
  })
  try {
    const top = Number(localStorage.getItem(scrollKey))
    if (Number.isFinite(top) && top > 0) {
      const view = editor
      requestAnimationFrame(() => {
        if (view === editor) view.scrollDOM.scrollTop = top
      })
    }
  } catch {
    // 布局偏好不可用时，编辑功能仍可使用。
  }
})

watch(
  () => props.content,
  (content) => {
    if (editor && editor.state.sliceDoc() !== content) {
      editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: content } })
    }
  }
)
watch(
  () => props.source,
  (source) => {
    editor?.dispatch({ effects: preview.reconfigure(source ? [] : livePreview) })
  }
)

onBeforeUnmount(() => {
  if (!editor) return
  try {
    localStorage.setItem(scrollKey, String(editor.scrollDOM.scrollTop))
  } catch {
    // 窗口存储可能不可用。
  }
  editor.destroy()
  editor = undefined
})

function revealHeading(fragment: string): void {
  if (!editor) return
  const expected = fragment.trim().toLocaleLowerCase()
  for (let index = 1; index <= editor.state.doc.lines; index += 1) {
    const line = editor.state.doc.line(index)
    const heading = line.text.match(/^#{1,6}\s+(.*?)(?:\s+#+)?$/)?.[1]
    if (heading?.toLocaleLowerCase() === expected) {
      editor.dispatch({ selection: { anchor: line.from }, scrollIntoView: true })
      return
    }
  }
}

defineExpose({ revealHeading })
</script>

<template>
  <div class="vault-editor">
    <details v-if="!source && properties.length" class="vault-properties" open>
      <summary>属性</summary>
      <label v-for="property in properties" :key="property.name">
        <span>{{ property.name }}</span>
        <input
          v-if="typeof property.value === 'boolean'"
          type="checkbox"
          :checked="property.value"
          @change="editProperty(property, $event)"
        />
        <input
          v-else
          :value="property.value ?? ''"
          :type="typeof property.value === 'number' ? 'number' : 'text'"
          :readonly="property.from < 0"
          @change="editProperty(property, $event)"
        />
      </label>
    </details>
    <div ref="host" class="vault-codemirror" />
  </div>
</template>

<style scoped>
.vault-editor {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex: 1;
  flex-direction: column;
}
.vault-properties {
  margin: 12px 20px 2px;
  padding: 8px 12px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  color: var(--ui-muted);
  font-size: 13px;
}
.vault-properties summary {
  cursor: pointer;
}
.vault-properties label {
  display: grid;
  grid-template-columns: minmax(65px, 1fr) minmax(100px, 2fr);
  align-items: center;
  gap: 8px;
  margin-block: 7px;
}
.vault-properties input {
  min-width: 0;
  color: inherit;
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 4px;
  padding: 4px 6px;
  font: inherit;
}
.vault-properties input[type='checkbox'] {
  justify-self: start;
}
.vault-codemirror {
  flex: 1;
  min-height: 0;
}
.vault-codemirror :deep(.cm-editor) {
  height: 100%;
  color: inherit;
}
.vault-codemirror :deep(.cm-focused) {
  outline: none;
}
.vault-codemirror :deep(.cm-content) {
  font-family: inherit;
  font-size: 15px;
  line-height: 1.65;
  padding: 16px clamp(12px, 4vw, 42px) 48px;
}
.vault-codemirror :deep(.cm-cursor) {
  border-color: currentColor;
}
.vault-codemirror :deep(.vault-md-heading1) {
  font-size: 1.75em;
  font-weight: 700;
}
.vault-codemirror :deep(.vault-md-heading2) {
  font-size: 1.4em;
  font-weight: 680;
}
.vault-codemirror :deep(.vault-md-heading3),
.vault-codemirror :deep(.vault-md-strong) {
  font-weight: 680;
}
.vault-codemirror :deep(.vault-md-emphasis) {
  font-style: italic;
}
.vault-codemirror :deep(.vault-md-strike) {
  text-decoration: line-through;
}
.vault-codemirror :deep(.vault-md-code) {
  font-family: ui-monospace, monospace;
  background: var(--ui-surface);
  border-radius: 3px;
}
.vault-codemirror :deep(.vault-md-quote) {
  opacity: 0.75;
}
.vault-codemirror :deep(.vault-wiki-link) {
  border: 0;
  background: transparent;
  padding: 0 1px;
  color: var(--ui-accent);
  text-decoration: underline;
  cursor: pointer;
  font: inherit;
}
.vault-codemirror :deep(.vault-image-preview) {
  display: inline-block;
  max-width: 100%;
}
.vault-codemirror :deep(.vault-image-preview img) {
  display: block;
  max-width: 100%;
  max-height: 400px;
  border-radius: 6px;
  object-fit: contain;
}
</style>
