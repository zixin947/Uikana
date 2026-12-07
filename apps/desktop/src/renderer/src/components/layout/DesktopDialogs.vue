<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Camera, X, Zap } from '@lucide/vue'
import { storeToRefs } from 'pinia'
import MarkdownRenderer from '../chat/MarkdownRenderer.vue'
import { useChatStore, type Conversation } from '../../stores/chat'
import { useChildSessionsStore } from '../../stores/childSessions'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import { useDesktopFeaturesStore } from '../../stores/desktopFeatures'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { maxComposerFiles } from '../../lib/composerContext'
import type { ScreenshotSource } from '../../../../preload/desktopFeatureTypes'

const desktop = useDesktopFeaturesStore()
const chat = useChatStore()
const ui = useInterfaceStore()
const settings = useSettingsStore()
const sessions = useChildSessionsStore()
const drafts = useComposerDraftsStore()
const { captureOpen, introOpen, quickOpen } = storeToRefs(desktop)
const quickDialog = ref<HTMLElement | null>(null)
const captureDialog = ref<HTMLElement | null>(null)
const introDialog = ref<HTMLElement | null>(null)
const quickText = ref('')
const quickWorkspace = ref(false)
const quickRecord = ref<Conversation | null>(null)
const quickTurn = computed(() => (quickRecord.value ? sessions.thread(quickRecord.value.id) : null))
const busy = ref(false)
const quickError = ref('')
const captureError = ref('')
const preview = ref('')
const sources = ref<ScreenshotSource[]>([])
const captureSource = ref('uikana-window')
const captureOwner = ref('')
const capturing = ref(false)
const adding = ref(false)
const returningFromSettings = ref(false)
const modelReady = computed(
  () => settings.isModelReady || Boolean(settings.routeFor('agent')?.hasCredential)
)

useDialogFocus(quickDialog, quickOpen, () => {
  desktop.quickOpen = false
})
useDialogFocus(captureDialog, captureOpen, () => {
  if (!adding.value) desktop.captureOpen = false
})
useDialogFocus(introDialog, introOpen, desktop.finishIntro)

watch(captureOpen, (open) => {
  preview.value = ''
  sources.value = []
  captureSource.value = 'uikana-window'
  captureError.value = ''
  if (open) {
    captureOwner.value = chat.activePersistedConversationId
    void desktop.refresh().catch((error: unknown) => {
      captureError.value = readable(error)
    })
  }
})
watch(
  () => settings.isSettingsOpen,
  (open) => {
    if (!open && returningFromSettings.value) {
      returningFromSettings.value = false
      desktop.introOpen = true
    }
  }
)

function readable(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败，请重试。'
}

function configure(): void {
  returningFromSettings.value = true
  desktop.introOpen = false
  settings.openSettings('model')
}

async function runQuick(): Promise<void> {
  const text = quickText.value.trim()
  if (!text || busy.value || quickTurn.value?.running) return
  busy.value = true
  quickError.value = ''
  try {
    const scope = quickWorkspace.value ? chat.activeConversation : undefined
    const record = await sessions.prepareQuickTask(text, scope)
    quickRecord.value = record
    quickText.value = ''
    await sessions.send(record)
    await chat.loadChatHistory()
  } catch (error) {
    quickError.value = readable(error)
  } finally {
    busy.value = false
  }
}

async function openQuickHistory(): Promise<void> {
  const record = quickRecord.value
  if (!record || quickTurn.value?.running) return
  await chat.loadChatHistory()
  if (!chat.conversations.some((entry) => entry.id === record.id)) {
    quickError.value = '会话暂未加载，请稍后重试。'
    return
  }
  ui.showPage('chat')
  chat.selectConversation(record.id)
  desktop.markRead(record.id)
  desktop.quickOpen = false
}

async function listSources(): Promise<void> {
  try {
    await desktop.refresh()
    if (desktop.state?.screenAccess === 'granted')
      sources.value = await window.api.desktop.sources()
  } catch (error) {
    captureError.value = readable(error)
  }
}

async function capture(): Promise<void> {
  if (capturing.value || !captureOpen.value) return
  captureError.value = ''
  capturing.value = true
  try {
    await nextTick()
    await new Promise<void>((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve()))
    )
    const result = await window.api.desktop.capture(captureSource.value)
    if (captureOpen.value) preview.value = result.dataUrl
  } catch (error) {
    captureError.value = readable(error)
  } finally {
    capturing.value = false
  }
}

async function attachScreenshot(): Promise<void> {
  const owner = captureOwner.value
  if (!preview.value || adding.value) return
  if (
    !owner ||
    chat.activePersistedConversationId !== owner ||
    chat.activeConversation?.mode === 'chat'
  ) {
    captureError.value = '请打开要接收截图的 Agent 会话。'
    return
  }
  const draft = drafts.get(owner)
  if (draft.images.length >= 4) {
    captureError.value = '每条消息最多附带 4 张图片。'
    return
  }
  adding.value = true
  try {
    const prefix = 'data:image/jpeg;base64,'
    if (!preview.value.startsWith(prefix)) throw new Error('截图格式无效。')
    const bytes = Uint8Array.from(atob(preview.value.slice(prefix.length)), (char) =>
      char.charCodeAt(0)
    )
    const fits = (): boolean =>
      draft.images.length < 4 &&
      draft.snapshots.length + draft.images.length < maxComposerFiles &&
      draft.images.reduce((total, item) => total + item.size, bytes.length) <= 16 * 1024 * 1024
    if (!fits()) throw new Error('附件已达草稿容量上限。')
    const item = await chat.uploadComposerImage(
      owner,
      new File([bytes], '工作台截图.jpg', { type: 'image/jpeg' }),
      '工作台截图.jpg',
      'image/jpeg'
    )
    if (owner !== chat.activePersistedConversationId || drafts.drafts[owner] !== draft || !fits()) {
      captureError.value = '目标会话已切换，或截图附件已达上限。'
      return
    }
    draft.images.push(item)
    ui.showPage('chat')
    ui.notify('截图已加入当前 Agent 输入框')
    desktop.captureOpen = false
  } catch (error) {
    captureError.value = readable(error)
  } finally {
    adding.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="introOpen" class="desktop-overlay">
      <section
        ref="introDialog"
        class="desktop-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="开始使用 Uikana"
        tabindex="-1"
      >
        <header>
          <h2>开始使用 Uikana</h2>
          <button type="button" aria-label="关闭引导" @click="desktop.finishIntro">
            <X :size="17" />
          </button>
        </header>
        <p>
          {{
            modelReady
              ? '模型已配置。打开本地项目运行任务，也可以在 Chat 里直接提问。'
              : '先保存模型服务地址、模型和 API Key。配置完成后即可发送第一条消息。'
          }}
        </p>
        <footer>
          <button v-if="!modelReady" type="button" @click="desktop.finishIntro">以后设置</button>
          <button v-if="!modelReady" type="button" @click="configure">配置模型</button>
          <button v-else type="button" @click="desktop.finishIntro">完成引导</button>
        </footer>
      </section>
    </div>
    <div v-if="quickOpen" class="desktop-overlay">
      <section
        ref="quickDialog"
        class="desktop-dialog quick-task"
        role="dialog"
        aria-modal="true"
        aria-label="快速任务"
        tabindex="-1"
      >
        <header>
          <h2><Zap :size="17" />快速任务</h2>
          <button type="button" aria-label="关闭快速任务" @click="quickOpen = false">
            <X :size="17" />
          </button>
        </header>
        <p v-if="quickError || quickTurn?.error" role="alert" class="desktop-error">
          {{ quickError || quickTurn?.error }}
        </p>
        <div v-if="quickTurn" class="quick-output" role="log">
          <p v-if="quickTurn.running" role="status">
            运行中{{ quickTurn.activity ? ' · ' + quickTurn.activity : '' }}
          </p>
          <MarkdownRenderer
            v-if="quickTurn.output || quickTurn.messages.at(-1)?.role === 'assistant'"
            :content="quickTurn.output || quickTurn.messages.at(-1)?.content || ''"
          />
          <p v-else-if="quickTurn.feedback">{{ quickTurn.feedback }}</p>
        </div>
        <div v-if="quickRecord && quickTurn?.approval" class="quick-approval">
          <span>{{ quickTurn.approval.subject }}</span>
          <button
            type="button"
            @click="
              sessions
                .resolve(quickRecord.id, false)
                .catch((error) => (quickError = readable(error)))
            "
          >
            拒绝
          </button>
          <button
            type="button"
            @click="
              sessions
                .resolve(quickRecord.id, true)
                .catch((error) => (quickError = readable(error)))
            "
          >
            {{ quickTurn.approval.tool === 'install_extension' ? '确认安装' : '允许一次' }}
          </button>
        </div>
        <form class="quick-form" @submit.prevent="runQuick">
          <label
            >任务<textarea
              v-model="quickText"
              :disabled="busy"
              rows="3"
              maxlength="32000"
              placeholder="描述想完成的任务"
            />
          </label>
          <label v-if="chat.activeConversation?.workspacePath" class="quick-scope">
            <input v-model="quickWorkspace" type="checkbox" :disabled="busy" />使用当前工作文件夹
          </label>
          <footer>
            <button
              v-if="quickRecord && quickTurn?.running"
              type="button"
              @click="
                sessions.stop(quickRecord.id).catch((error) => (quickError = readable(error)))
              "
            >
              停止
            </button>
            <button
              v-if="quickRecord && !quickTurn?.running"
              :disabled="busy"
              type="button"
              @click="openQuickHistory"
            >
              打开会话
            </button>
            <button type="submit" :disabled="busy || !quickText.trim()">运行任务</button>
          </footer>
        </form>
      </section>
    </div>
    <div v-if="captureOpen" class="desktop-overlay" :class="{ capturing }">
      <section
        ref="captureDialog"
        class="desktop-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="截图发给 Agent"
        tabindex="-1"
      >
        <header>
          <h2><Camera :size="17" />截图发给 Agent</h2>
          <button
            type="button"
            :disabled="adding"
            aria-label="关闭截图"
            @click="captureOpen = false"
          >
            <X :size="17" />
          </button>
        </header>
        <p v-if="captureError" role="alert" class="desktop-error">{{ captureError }}</p>
        <template v-if="preview">
          <img class="capture-preview" :src="preview" alt="将加入 Agent 草稿的截图" />
          <footer>
            <button type="button" :disabled="adding" @click="preview = ''">重拍</button
            ><button type="button" :disabled="adding" @click="attachScreenshot">加入输入框</button>
          </footer>
        </template>
        <template v-else>
          <label
            >截图来源<select v-model="captureSource">
              <option value="uikana-window">Uikana 当前窗口</option>
              <option v-for="item in sources" :key="item.id" :value="item.id">
                {{ item.name }}
              </option>
            </select></label
          >
          <button
            v-if="desktop.state?.screenAccess === 'granted' && !sources.length"
            type="button"
            @click="listSources"
          >
            选择其他窗口或屏幕
          </button>
          <p v-else-if="desktop.state?.screenAccess && desktop.state.screenAccess !== 'granted'">
            截取其他窗口或屏幕需在 macOS 系统设置中允许屏幕录制。
          </p>
          <footer>
            <button type="button" :disabled="capturing" @click="capture">截图</button>
          </footer>
        </template>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.desktop-overlay {
  position: fixed;
  z-index: 500;
  inset: 0;
  display: grid;
  place-items: center;
  background: var(--ui-overlay);
  padding: 12px;
}
.desktop-overlay.capturing {
  visibility: hidden;
}
.desktop-dialog {
  box-sizing: border-box;
  display: grid;
  align-content: start;
  gap: 12px;
  width: min(100%, 560px);
  max-height: 85dvh;
  overflow: auto;
  padding: 16px;
  color: var(--ui-text);
  background: var(--ui-elevated);
  border: 1px solid var(--ui-border);
  border-radius: var(--ui-radius);
  box-shadow: var(--ui-shadow);
  font-size: 13px;
}
header,
h2,
footer,
.quick-approval {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  justify-content: space-between;
}
h2 {
  font-size: 16px;
  margin: 0;
}
p {
  margin: 0;
  color: var(--ui-secondary);
  overflow-wrap: anywhere;
}
footer {
  justify-content: flex-end;
}
.quick-form,
label {
  display: grid;
  gap: 8px;
}
.quick-form .quick-scope {
  display: flex;
  gap: 6px;
  align-items: center;
}
.quick-output {
  overflow: auto;
  max-height: 34dvh;
  min-width: 0;
  overflow-wrap: anywhere;
}
.quick-approval {
  flex-wrap: wrap;
}
.quick-approval span {
  flex: 1;
  overflow-wrap: anywhere;
}
.desktop-error {
  color: var(--ui-danger);
}
select,
button,
textarea {
  background: var(--ui-surface);
  color: var(--ui-text);
  font: inherit;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  padding: 6px 8px;
  min-width: 0;
}
button {
  cursor: pointer;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
button:hover:not(:disabled) {
  background: var(--ui-hover);
}
textarea {
  resize: vertical;
  max-height: 30dvh;
}
.capture-preview {
  max-width: 100%;
  max-height: 56dvh;
  object-fit: contain;
  border: 1px solid var(--ui-border);
}
</style>
