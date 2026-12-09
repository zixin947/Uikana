<script setup lang="ts">
import { Brain, Pencil, Trash2, X } from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import HoldConfirm from '../layout/HoldConfirm.vue'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { deleteMemory, listMemory, memoryTypeLabels, updateMemory } from '../../lib/projectMemory'
import type { MemoryFact } from '../../lib/projectMemory'

// 查看和整理 Agent 为项目保存的记忆；记忆由 Agent 在对话中写入。
const props = defineProps<{ projectId: string | null; projectName: string }>()
const emit = defineEmits<{ close: [] }>()

const dialog = ref<HTMLElement | null>(null)
const open = computed(() => props.projectId !== null)
const facts = ref<MemoryFact[]>([])
const loading = ref(false)
const error = ref('')
const editing = ref<string | null>(null)
const removing = ref<string | null>(null)
const busy = ref(false)
const draftDescription = ref('')
const draftBody = ref('')

useDialogFocus(dialog, open, () => emit('close'))

const groups = computed(() =>
  (
    [
      ['project', '本项目'],
      ['global', '所有项目通用']
    ] as const
  )
    .map(([scope, label]) => ({
      scope,
      label,
      facts: facts.value.filter((fact) => fact.scope === scope)
    }))
    .filter((group) => group.facts.length)
)

function key(fact: MemoryFact): string {
  return `${fact.scope}/${fact.name}`
}

function updatedLabel(fact: MemoryFact): string {
  return fact.updatedAt ? new Date(fact.updatedAt).toLocaleString('zh-CN', { hour12: false }) : ''
}

async function load(): Promise<void> {
  if (!props.projectId) return
  const projectId = props.projectId
  loading.value = true
  error.value = ''
  try {
    const result = await listMemory(projectId)
    if (props.projectId === projectId) facts.value = result
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取项目记忆失败。'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.projectId,
  () => {
    facts.value = []
    editing.value = null
    removing.value = null
    void load()
  },
  { immediate: true }
)

function edit(fact: MemoryFact): void {
  editing.value = key(fact)
  removing.value = null
  draftDescription.value = fact.description
  draftBody.value = fact.body
}

async function save(fact: MemoryFact): Promise<void> {
  if (!props.projectId || busy.value) return
  if (!draftDescription.value.trim() || !draftBody.value.trim()) {
    error.value = '摘要和内容都不能为空。'
    return
  }
  busy.value = true
  error.value = ''
  try {
    const saved = await updateMemory(
      props.projectId,
      fact,
      draftDescription.value.trim(),
      draftBody.value
    )
    facts.value = facts.value.map((item) => (key(item) === key(fact) ? saved : item))
    editing.value = null
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '保存失败。'
  } finally {
    busy.value = false
  }
}

async function remove(fact: MemoryFact): Promise<void> {
  if (!props.projectId || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await deleteMemory(props.projectId, fact)
    facts.value = facts.value.filter((item) => key(item) !== key(fact))
    removing.value = null
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除失败。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="memory-backdrop" @click.self="emit('close')">
      <section
        ref="dialog"
        class="memory-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="memory-title"
      >
        <header class="memory-head">
          <Brain :size="18" aria-hidden="true" />
          <div>
            <h2 id="memory-title">项目记忆</h2>
            <p>{{ projectName }} · Agent 在对话中记下的事实和偏好，之后的会话会自动参考。</p>
          </div>
          <button type="button" class="icon-button" aria-label="关闭" @click="emit('close')">
            <X :size="16" />
          </button>
        </header>

        <p v-if="error" class="memory-error" role="alert">{{ error }}</p>
        <p v-if="loading" class="memory-empty">正在读取…</p>
        <p v-else-if="!facts.length" class="memory-empty">
          还没有记忆。在对话中告诉 Agent 需要记住的事，比如“记住：发布前先运行 make dist”。
        </p>

        <section v-for="group in groups" :key="group.scope" class="memory-group">
          <h3>{{ group.label }}</h3>
          <article v-for="fact in group.facts" :key="key(fact)" class="memory-fact">
            <template v-if="editing === key(fact)">
              <label>
                <span>摘要</span>
                <input v-model="draftDescription" maxlength="500" />
              </label>
              <label>
                <span>内容</span>
                <textarea v-model="draftBody" rows="5" maxlength="20000" />
              </label>
              <footer>
                <button type="button" :disabled="busy" @click="editing = null">取消</button>
                <button type="button" class="primary" :disabled="busy" @click="save(fact)">
                  保存
                </button>
              </footer>
            </template>
            <template v-else>
              <div class="fact-head">
                <strong>{{ fact.title }}</strong>
                <span class="fact-type">{{ memoryTypeLabels[fact.type] ?? fact.type }}</span>
                <button
                  type="button"
                  class="icon-button"
                  :aria-label="`编辑「${fact.title}」`"
                  @click="edit(fact)"
                >
                  <Pencil :size="14" />
                </button>
                <button
                  type="button"
                  class="icon-button"
                  :aria-label="`删除「${fact.title}」`"
                  @click="removing = removing === key(fact) ? null : key(fact)"
                >
                  <Trash2 :size="14" />
                </button>
              </div>
              <p class="fact-description">{{ fact.description }}</p>
              <p class="fact-body">{{ fact.body }}</p>
              <small v-if="fact.updatedAt">更新于 {{ updatedLabel(fact) }}</small>
              <footer v-if="removing === key(fact)" class="fact-remove">
                <span>删除后 Agent 不再参考这条记忆，原文会归档保留。</span>
                <button type="button" :disabled="busy" @click="removing = null">取消</button>
                <HoldConfirm :disabled="busy" @confirm="remove(fact)">按住删除</HoldConfirm>
              </footer>
            </template>
          </article>
        </section>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.memory-backdrop {
  position: fixed;
  inset: 0;
  z-index: 80;
  display: grid;
  place-items: center;
  background: var(--ui-overlay);
}

.memory-dialog {
  display: flex;
  width: min(620px, calc(100vw - 32px));
  max-height: 80vh;
  flex-direction: column;
  gap: 12px;
  overflow: auto;
  padding: 18px;
  border: 1px solid var(--ui-border);
  border-radius: 12px;
  background: var(--ui-surface);
  color: var(--ui-text);
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.18);
}

.memory-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.memory-head > svg {
  margin-top: 3px;
  color: var(--ui-accent);
}

.memory-head div {
  flex: 1;
  min-width: 0;
}

.memory-head h2 {
  margin: 0;
  font-size: 16px;
}

.memory-head p,
.memory-empty {
  margin: 4px 0 0;
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.5;
}

.memory-error {
  margin: 0;
  color: var(--ui-danger);
  font-size: 12px;
}

.memory-group h3 {
  margin: 0 0 6px;
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 700;
}

.memory-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.memory-fact {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--ui-border);
  border-radius: 10px;
}

.fact-head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.fact-head strong {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fact-type {
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-accent);
  font-size: 11px;
}

.fact-description {
  margin: 0;
  color: var(--ui-muted);
  font-size: 12px;
}

.fact-body {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.memory-fact small {
  color: var(--ui-subtle);
  font-size: 11px;
}

.memory-fact label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.memory-fact label span {
  color: var(--ui-muted);
}

.memory-fact input,
.memory-fact textarea {
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  padding: 7px 9px;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 13px;
  resize: vertical;
}

.memory-fact footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.fact-remove span {
  flex: 1;
  color: var(--ui-muted);
  font-size: 12px;
}

.memory-fact footer button {
  border: 1px solid var(--ui-border);
  border-radius: 7px;
  padding: 5px 12px;
  background: transparent;
  color: inherit;
  font-size: 12px;
}

.memory-fact footer button.primary {
  border-color: var(--ui-accent);
  background: var(--ui-accent);
  color: #fff;
}

.icon-button {
  display: grid;
  width: 26px;
  height: 26px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
}

.icon-button:hover {
  background: var(--ui-hover);
  color: var(--ui-text);
}

button:disabled {
  cursor: default;
  opacity: 0.5;
}
</style>
