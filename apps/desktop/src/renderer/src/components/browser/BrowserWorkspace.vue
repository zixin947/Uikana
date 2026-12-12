<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Bookmark,
  Download,
  Globe,
  LoaderCircle,
  Link2,
  Minus,
  Plus,
  RotateCw,
  Search,
  ShieldCheck,
  X
} from '@lucide/vue'
import BrowserDownloads from './BrowserDownloads.vue'
import { useBrowserStore } from '../../stores/browser'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'

const props = defineProps<{ active: boolean }>()
const browser = useBrowserStore()
const ui = useInterfaceStore()
const settings = useSettingsStore()
const chat = useChatStore()
const surface = ref<HTMLElement | null>(null)
const address = ref<HTMLInputElement | null>(null)
const draft = ref('')
const addressFocused = ref(false)
const overlayVisible = ref(false)
const showBookmarks = ref(false)
const showDownloads = ref(false)
const findOpen = ref(false)
const findQuery = ref('')
const findField = ref<HTMLInputElement | null>(null)
const zoom = computed(() => browser.activeTab?.zoom ?? 1)
const bookmarked = computed(() =>
  browser.bookmarks.some((item) => item.url === browser.activeTab?.url)
)
const downloading = computed(() =>
  browser.state.downloads.some((item) => item.status === 'downloading')
)
watch(
  () => browser.state.downloads[0]?.id,
  (id) => {
    if (id && props.active) showDownloads.value = true
  }
)
let findTimer: ReturnType<typeof setTimeout> | undefined
const blocked = computed(
  () =>
    !props.active ||
    settings.isSettingsOpen ||
    ui.paletteOpen ||
    (ui.compact && ui.sidebarOpen) ||
    overlayVisible.value
)
const canNavigate = computed(() => browser.ready && draft.value.trim().length > 0)
let resizeObserver: ResizeObserver | null = null
let overlayObserver: MutationObserver | null = null
let frame = 0
let alive = true

function syncSurface(): void {
  frame = 0
  const rect = surface.value?.getBoundingClientRect()
  const visible = !blocked.value && rect && rect.width > 0 && rect.height > 0
  void browser.setSurface(
    Boolean(visible),
    visible
      ? {
          x: rect.x,
          y: rect.y,
          width: rect.width,
          height: rect.height
        }
      : undefined
  )
}

function scheduleSurface(): void {
  if (!alive) return
  if (blocked.value) {
    if (frame) cancelAnimationFrame(frame)
    frame = 0
    void browser.setSurface(false)
    return
  }
  if (!frame) frame = requestAnimationFrame(syncSurface)
}

function checkOverlays(): void {
  overlayVisible.value = [
    ...document.querySelectorAll<HTMLElement>(
      '[aria-modal="true"], [data-composer-overlay], [role="menu"], dialog[open]'
    )
  ].some(
    (element) =>
      element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden'
  )
  scheduleSurface()
}

function focusAddress(): void {
  void nextTick(() => {
    address.value?.focus()
    address.value?.select()
  })
}

function cancelAddress(): void {
  draft.value = browser.activeTab?.url ?? ''
  address.value?.blur()
}

function openFind(): void {
  if (!browser.activeTab?.url) return
  findOpen.value = true
  void nextTick(() => {
    findField.value?.focus()
    findField.value?.select()
  })
}

function closeFind(): void {
  clearTimeout(findTimer)
  findOpen.value = false
  findQuery.value = ''
  if (browser.activeTab?.url) void browser.find('')
}

function findNext(direction: 'next' | 'previous'): void {
  clearTimeout(findTimer)
  if (findQuery.value.trim()) void browser.find(findQuery.value, direction)
}

function bookmarkCurrent(toggle = false): void {
  const removing = toggle && bookmarked.value
  if (browser.bookmarkCurrent(removing)) {
    ui.notify(removing ? '书签已移除' : '已添加书签')
    if (!removing) showBookmarks.value = true
  } else if (!bookmarked.value) ui.notify('书签已达到上限', 'error')
}

function referencePage(): void {
  const tab = browser.activeTab
  if (!tab?.url || !chat.activeConversationId) {
    ui.notify('请先打开一个会话，再引用网页。', 'error')
    return
  }
  const title = tab.title.replace(/[\r\n\t]/g, ' ').trim()
  chat.draft = [chat.draft.trimEnd(), title + '\n' + tab.url].filter(Boolean).join('\n\n')
  ui.returnToConversation()
  ui.notify('网页已引用到当前对话')
  void nextTick(() =>
    document.querySelector<HTMLTextAreaElement>('[aria-label="输入消息"]')?.focus()
  )
}

async function navigate(): Promise<void> {
  if (!canNavigate.value) return
  address.value?.blur()
  await browser.navigate(draft.value)
}

async function createTab(): Promise<void> {
  await browser.createTab()
  focusAddress()
}

function keydown(event: KeyboardEvent): void {
  if (blocked.value || event.defaultPrevented || event.isComposing) return
  if (event.key === 'Escape' && findOpen.value) {
    event.preventDefault()
    closeFind()
    return
  }
  if ((!event.metaKey && !event.ctrlKey) || event.altKey) return
  const key = event.key.toLowerCase()
  if (!['l', 't', 'w', 'r', 'f', '+', '=', '-', '0'].includes(key)) return
  event.preventDefault()
  if (key === 'l') focusAddress()
  if (key === 't') void createTab()
  if (key === 'w' && browser.activeTab) void browser.closeTab(browser.activeTab.id)
  if (key === 'r') void browser.reload()
  if (key === 'f') openFind()
  if (['+', '=', '-', '0'].includes(key))
    void browser.setZoom(key === '0' ? 1 : zoom.value + (key === '-' ? -0.1 : 0.1))
}

watch(findQuery, (value) => {
  clearTimeout(findTimer)
  if (findOpen.value) findTimer = setTimeout(() => void browser.find(value), 120)
})
watch(
  () => browser.activeTab?.id,
  () => {
    if (findOpen.value) closeFind()
  }
)
watch(
  () => [browser.activeTab?.id, browser.activeTab?.url],
  () => {
    if (!addressFocused.value) draft.value = browser.activeTab?.url ?? ''
    scheduleSurface()
  }
)
watch(
  () => browser.shortcut,
  (value) => {
    if (!props.active) return
    if (value?.kind === 'address') focusAddress()
    if (value?.kind === 'find') openFind()
    if (value?.kind === 'escape' && findOpen.value) closeFind()
    if (value?.kind === 'reference') referencePage()
    if (value?.kind === 'bookmark') bookmarkCurrent()
  }
)
watch(blocked, scheduleSurface, { flush: 'sync' })
watch(() => [browser.ready, browser.state.epoch], scheduleSurface)
watch(
  () => props.active,
  (active) => {
    observeSurface(active)
    if (active) {
      if (!browser.ready) void browser.initialize().then(scheduleSurface)
      checkOverlays()
      if (!browser.activeTab?.url) focusAddress()
    }
  },
  { flush: 'post' }
)

function observeSurface(active: boolean): void {
  resizeObserver?.disconnect()
  overlayObserver?.disconnect()
  window.removeEventListener('resize', scheduleSurface)
  window.removeEventListener('scroll', scheduleSurface, true)
  document.removeEventListener('keydown', keydown)
  if (!active) return
  resizeObserver ??= new ResizeObserver(scheduleSurface)
  if (surface.value) resizeObserver.observe(surface.value)
  overlayObserver ??= new MutationObserver(checkOverlays)
  overlayObserver.observe(document.body, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ['class', 'style', 'open', 'aria-modal']
  })
  window.addEventListener('resize', scheduleSurface)
  window.addEventListener('scroll', scheduleSurface, true)
  document.addEventListener('keydown', keydown)
}
onMounted(async () => {
  observeSurface(props.active)
  await browser.initialize()
  if (!alive) return
  if (browser.ready && !browser.state.tabs.length) await browser.createTab()
  if (alive && props.active) checkOverlays()
})

onBeforeUnmount(() => {
  alive = false
  observeSurface(false)
  clearTimeout(findTimer)
  cancelAnimationFrame(frame)
  browser.dispose()
})
</script>

<template>
  <section class="browser-workspace" aria-label="内置浏览器">
    <div class="browser-tabs" role="tablist" aria-label="网页标签" data-window-drag>
      <div
        v-for="tab in browser.state.tabs"
        :key="tab.id"
        class="browser-tab"
        :class="{ active: tab.id === browser.state.activeTabId }"
      >
        <button
          class="tab-select"
          role="tab"
          :aria-selected="tab.id === browser.state.activeTabId"
          :title="tab.title"
          @click="browser.selectTab(tab.id)"
        >
          <LoaderCircle v-if="tab.loading" :size="14" class="spin" /><Globe v-else :size="14" />
          <span>{{ tab.title }}</span>
        </button>
        <button
          class="tab-close"
          :aria-label="`关闭标签 ${tab.title}`"
          @click="browser.closeTab(tab.id)"
        >
          <X :size="13" />
        </button>
      </div>
      <button
        class="browser-icon new-tab"
        :disabled="!browser.ready"
        title="新建标签 ⌘/Ctrl+T"
        aria-label="新建网页标签"
        @click="createTab"
      >
        <Plus :size="17" />
      </button>
    </div>
    <form class="browser-toolbar" aria-label="网页导航" @submit.prevent="navigate">
      <button
        type="button"
        class="browser-icon"
        :disabled="!browser.activeTab?.canGoBack"
        aria-label="后退"
        title="后退"
        @click="browser.back"
      >
        <ArrowLeft :size="17" />
      </button>
      <button
        type="button"
        class="browser-icon"
        :disabled="!browser.activeTab?.canGoForward"
        aria-label="前进"
        title="前进"
        @click="browser.forward"
      >
        <ArrowRight :size="17" />
      </button>
      <button
        type="button"
        class="browser-icon"
        :disabled="!browser.activeTab?.url"
        :aria-label="browser.activeTab?.loading ? '停止加载' : '刷新网页'"
        @click="browser.activeTab?.loading ? browser.stop() : browser.reload()"
      >
        <X v-if="browser.activeTab?.loading" :size="16" /><RotateCw v-else :size="16" />
      </button>
      <label class="browser-address">
        <ShieldCheck v-if="browser.activeTab?.url.startsWith('https:')" :size="15" /><Globe
          v-else
          :size="15"
        />
        <input
          ref="address"
          v-model="draft"
          aria-label="网页地址"
          placeholder="输入网址…"
          autocomplete="off"
          autocapitalize="off"
          spellcheck="false"
          :disabled="!browser.ready"
          @focus="addressFocused = true"
          @blur="addressFocused = false"
          @keydown.esc="cancelAddress"
        />
        <button type="submit" class="address-go" :disabled="!canNavigate" aria-label="访问网页">
          <ArrowRight :size="15" />
        </button>
      </label>
      <button
        type="button"
        class="browser-icon external-open"
        :disabled="!browser.activeTab?.url"
        aria-label="在系统浏览器中打开"
        title="在系统浏览器中打开"
        @click="browser.openExternal"
      >
        <ArrowUpRight :size="18" />
      </button>
      <button
        type="button"
        class="browser-icon"
        aria-label="引用当前网页"
        title="引用到当前对话"
        :disabled="!browser.activeTab?.url"
        @click="referencePage"
      >
        <Link2 :size="16" />
      </button>
      <button
        type="button"
        class="browser-icon"
        aria-label="书签栏"
        title="书签与常用地址"
        :aria-expanded="showBookmarks"
        @click="showBookmarks = !showBookmarks"
      >
        <Bookmark :size="16" />
      </button>
      <button
        type="button"
        class="browser-icon download-toggle"
        :class="{ downloading }"
        aria-label="下载"
        title="查看下载"
        :aria-expanded="showDownloads"
        aria-controls="browser-downloads"
        @click="showDownloads = !showDownloads"
      >
        <Download :size="16" />
      </button>
    </form>
    <BrowserDownloads
      v-if="showDownloads"
      :downloads="browser.state.downloads"
      @cancel="browser.cancelDownload"
      @open="browser.openDownload"
      @show="browser.showDownload"
      @close="showDownloads = false"
    />
    <div v-if="showBookmarks" class="browser-bookmarks" aria-label="书签与常用开发地址">
      <button
        v-for="bookmark in browser.bookmarks"
        :key="bookmark.url"
        :title="bookmark.url"
        type="button"
        @click="browser.navigate(bookmark.url)"
      >
        {{ bookmark.title }}
      </button>
      <button type="button" :disabled="!browser.activeTab?.url" @click="bookmarkCurrent(true)">
        {{ bookmarked ? '移除当前书签' : '添加当前网页' }}
      </button>
    </div>
    <div v-if="browser.activeTab?.url" class="browser-page-tools">
      <button
        type="button"
        class="browser-icon"
        aria-label="页内查找"
        title="页内查找 ⌘/Ctrl F"
        @click="openFind"
      >
        <Search :size="14" />
      </button>
      <button
        type="button"
        class="browser-icon"
        aria-label="缩小网页"
        :disabled="zoom <= 0.5"
        @click="browser.setZoom(zoom - 0.1)"
      >
        <Minus :size="14" />
      </button>
      <button
        type="button"
        class="zoom-value"
        aria-label="重置网页缩放"
        title="重置缩放"
        @click="browser.setZoom(1)"
      >
        {{ Math.round(zoom * 100) }}%
      </button>
      <button
        type="button"
        class="browser-icon"
        aria-label="放大网页"
        :disabled="zoom >= 3"
        @click="browser.setZoom(zoom + 0.1)"
      >
        <Plus :size="14" />
      </button>
      <form
        v-if="findOpen"
        class="find-in-page"
        aria-label="网页查找"
        @submit.prevent="findNext('next')"
      >
        <input
          ref="findField"
          v-model="findQuery"
          aria-label="查找网页文字"
          maxlength="256"
          placeholder="查找网页文字…"
          @keydown.esc.stop.prevent="closeFind"
          @keydown.shift.enter.stop.prevent="findNext('previous')"
        />
        <output aria-live="polite"
          >{{ browser.activeTab.find?.active ?? 0 }}/{{
            browser.activeTab.find?.total ?? 0
          }}</output
        >
        <button
          class="browser-icon"
          type="button"
          aria-label="上一处匹配"
          @click="findNext('previous')"
        >
          <ArrowLeft :size="14" />
        </button>
        <button class="browser-icon" type="submit" aria-label="下一处匹配">
          <ArrowRight :size="14" />
        </button>
        <button class="browser-icon" type="button" aria-label="关闭页内查找" @click="closeFind">
          <X :size="14" />
        </button>
      </form>
    </div>
    <p v-if="browser.error && browser.available" class="browser-error" role="alert">
      {{ browser.error
      }}<button aria-label="关闭提示" @click="browser.error = null"><X :size="13" /></button>
    </p>
    <p v-if="browser.activeTab?.notice" class="browser-notice" role="status">
      {{ browser.activeTab.notice }}
    </p>
    <div class="loading-track">
      <div
        v-if="browser.activeTab?.loading"
        class="loading-line"
        role="progressbar"
        aria-label="网页加载中"
      />
    </div>
    <div ref="surface" class="browser-surface" :aria-label="browser.activeTab?.title || '网页内容'">
      <div
        v-if="!browser.available || browser.activeTab?.error || !browser.activeTab?.url"
        class="browser-empty"
      >
        <div class="empty-mark"><Globe :size="30" :stroke-width="1.4" /></div>
        <h2>{{ browser.activeTab?.error ? '暂时无法打开网页' : '浏览器' }}</h2>
        <p>
          {{
            browser.activeTab?.error ||
            (!browser.available ? browser.error : '在这里浏览网页，让资料与工作留在同一个窗口。')
          }}
        </p>
        <button v-if="browser.activeTab?.error" class="browser-primary" @click="browser.reload">
          <RotateCw :size="15" />重新加载
        </button>
        <button v-else-if="browser.ready" class="empty-address" @click="focusAddress">
          <Search :size="16" /><span>输入网址开始浏览</span><kbd>⌘/Ctrl L</kbd>
        </button>
        <small v-if="browser.available && !browser.activeTab?.error"
          >支持 HTTP / HTTPS · 网站登录状态会保留</small
        >
      </div>
    </div>
  </section>
</template>

<style scoped>
.browser-bookmarks,
.browser-page-tools {
  display: flex;
  flex: none;
  align-items: center;
  gap: 4px;
  padding: 2px 10px;
  border-bottom: 1px solid var(--ui-border);
  background: var(--ui-panel);
}
.browser-bookmarks {
  overflow-x: auto;
  scrollbar-width: thin;
}
.browser-bookmarks button,
.zoom-value {
  flex: none;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 4px 8px;
  color: var(--ui-text);
  border-radius: 5px;
}
.browser-page-tools {
  flex-wrap: wrap;
}
.browser-page-tools .browser-icon {
  min-height: 25px;
  height: 25px;
}
.browser-bookmarks button:hover,
.zoom-value:hover {
  background: var(--ui-hover);
}
.zoom-value {
  min-width: 47px;
  font-variant-numeric: tabular-nums;
}
.find-in-page {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.find-in-page input {
  width: min(210px, 34vw);
  min-width: 0;
  padding: 3px 7px;
  border: 1px solid var(--ui-border);
  color: var(--ui-text);
  background: var(--ui-bg);
  border-radius: 5px;
}
.find-in-page output {
  min-width: 2.5em;
  color: var(--ui-muted);
  text-align: center;
}
.browser-workspace {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--ui-bg);
  overflow: hidden;
}
.browser-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  height: var(--ui-header-height);
  min-height: var(--ui-header-height);
  padding: 7px 10px 0 calc(10px + var(--window-content-leading-inset, 0px));
  border-bottom: 1px solid var(--ui-border);
  background: var(--ui-sidebar);
  overflow-x: auto;
  scrollbar-width: thin;
  flex-shrink: 0;
}
.browser-tab {
  display: flex;
  align-items: center;
  flex: 0 1 200px;
  min-width: 110px;
  max-width: 240px;
  height: 35px;
  border-radius: 8px 8px 0 0;
  color: var(--ui-muted);
  border: 1px solid transparent;
  border-bottom: 0;
}
.browser-tab.active {
  background: var(--ui-bg);
  border-color: var(--ui-border);
  color: var(--ui-text);
}
.tab-select {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  height: 100%;
  padding: 0 8px 0 10px;
  text-align: left;
}
.tab-select span {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 12px;
}
.tab-select svg {
  flex-shrink: 0;
}
.tab-close {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  margin-right: 4px;
  border-radius: 5px;
  flex-shrink: 0;
}
button {
  font: inherit;
  color: inherit;
  border: 0;
  background: transparent;
  cursor: pointer;
}
button:disabled {
  opacity: 0.35;
  cursor: default;
}
button:focus-visible,
input:focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 2px;
}
.browser-icon {
  width: 31px;
  height: 31px;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  border-radius: 7px;
  color: var(--ui-muted);
}
.browser-icon:hover:not(:disabled),
.tab-close:hover {
  background: var(--ui-hover);
  color: var(--ui-text);
}
.download-toggle.downloading {
  color: var(--ui-accent);
}
.new-tab {
  align-self: center;
  margin-bottom: 3px;
}
.browser-toolbar {
  display: flex;
  align-items: center;
  gap: 3px;
  padding: 10px 12px;
  min-width: 0;
  border-bottom: 1px solid var(--ui-border);
  flex-shrink: 0;
}
.browser-address {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  margin: 0 6px;
  padding: 0 7px 0 11px;
  height: 34px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-surface);
  color: var(--ui-muted);
}
.browser-address:focus-within {
  border-color: var(--ui-accent);
}
.browser-address input {
  flex: 1;
  width: 0;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--ui-text);
  font-size: 12px;
  line-height: 1.5;
}
.browser-address input:focus-visible {
  outline: none;
}
.browser-address svg {
  flex-shrink: 0;
}
.address-go {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 5px;
}
.browser-surface {
  position: relative;
  flex: 1;
  min-width: 0;
  min-height: 0;
  background: var(--ui-bg);
  overflow: hidden;
}
.loading-track {
  height: 2px;
  flex-shrink: 0;
  position: relative;
}
.loading-line {
  position: absolute;
  inset: 0;
  height: 2px;
  overflow: hidden;
  z-index: 1;
}
.loading-line:after {
  content: '';
  display: block;
  width: 35%;
  height: 100%;
  background: var(--ui-accent);
  animation: loading 1.4s ease-in-out infinite;
}
.browser-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 13px;
  height: 100%;
  padding: 28px;
  text-align: center;
  box-sizing: border-box;
  color: var(--ui-muted);
}
.empty-mark {
  display: grid;
  place-items: center;
  width: 65px;
  height: 65px;
  border: 1px solid var(--ui-border);
  border-radius: 19px;
  background: var(--ui-surface);
}
h2 {
  font-size: 20px;
  font-weight: 550;
  margin: 3px 0 0;
  color: var(--ui-text);
}
p {
  margin: 0;
  font-size: 13px;
  line-height: 1.8;
  max-width: 450px;
}
.empty-address {
  display: flex;
  align-items: center;
  gap: 10px;
  width: min(440px, 100%);
  padding: 13px 14px;
  margin-top: 8px;
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  font-size: 12px;
  text-align: left;
}
.empty-address span {
  flex: 1;
}
.empty-address kbd {
  font: inherit;
  font-size: 10px;
  color: var(--ui-muted);
}
small {
  font-size: 11px;
  color: var(--ui-muted);
}
.browser-primary {
  display: flex;
  gap: 7px;
  align-items: center;
  padding: 9px 14px;
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  font-size: 12px;
}
.browser-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  max-width: none;
  padding: 8px 15px;
  color: var(--ui-danger);
  background: var(--ui-surface);
  border-bottom: 1px solid var(--ui-border);
  font-size: 12px;
}
.browser-notice {
  padding: 8px 15px;
  max-width: none;
  font-size: 12px;
  color: var(--ui-muted);
  border-bottom: 1px solid var(--ui-border);
  flex-shrink: 0;
}
.browser-error button {
  display: grid;
  place-items: center;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@keyframes loading {
  from {
    transform: translateX(-100%);
  }
  to {
    transform: translateX(300%);
  }
}
@media (max-width: 640px) {
  .browser-toolbar {
    padding: 8px 5px;
    gap: 0;
  }
  .browser-icon {
    width: 28px;
  }
  .browser-address {
    margin: 0 3px;
  }
  .browser-address > svg {
    display: none;
  }
  .empty-address kbd {
    display: none;
  }
  .browser-empty {
    padding: 20px;
  }
  .browser-tab {
    min-width: 100px;
  }
}
@media (max-width: 480px) {
  .browser-toolbar {
    flex-wrap: wrap;
    gap: 4px;
    padding-inline: 8px;
  }
  .browser-address {
    order: -1;
    flex: 0 0 100%;
    margin: 0;
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin,
  .loading-line:after {
    animation: none;
  }
  .loading-line:after {
    width: 100%;
    opacity: 0.5;
  }
}
</style>
