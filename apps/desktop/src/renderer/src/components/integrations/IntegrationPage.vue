<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from 'vue'
import { ArrowLeft, Search, Plus, Inbox, Info, Globe, Plug, CalendarDays } from '@lucide/vue'
import { integrationPage } from '../../lib/integrationPages'
import { useIntegrationDraftsStore } from '../../stores/integrationDrafts'
import { useSettingsStore } from '../../stores/settings'
import { useInterfaceStore } from '../../stores/interface'
const props = defineProps<{ pageId: string; embedded?: boolean }>()
const ui = useInterfaceStore()
const settings = useSettingsStore()
function openPlatform(index: number): void {
  ui.settingsPage = ['feishu', 'dingtalk', 'slack', 'wechat'][index]
  settings.openSettings()
}
const drafts = useIntegrationDraftsStore()
const definition = computed(() => integrationPage(props.pageId))
const state = computed(() => drafts.page(props.pageId))
watch(
  () => props.pageId,
  (_, previous) => drafts.clearSecrets(previous)
)
onBeforeUnmount(() => drafts.clearSecrets(props.pageId))
</script>
<template>
  <section v-if="definition" class="integration-page" :class="{ embedded }">
    <header class="page-header">
      <button v-if="!embedded" class="back" aria-label="返回会话" @click="ui.showPage('chat')">
        <ArrowLeft :size="18" />
      </button>
      <div>
        <h1>{{ definition.title }}</h1>
        <p>{{ definition.description }}</p>
      </div>
    </header>
    <div class="pending-note" role="status">
      <Info :size="16" /><span>待接入后端 · 页面配置仅保留为本次会话草稿</span>
    </div>
    <nav class="page-tabs" :aria-label="`${definition.title}分类`">
      <button
        v-for="(tab, index) in definition.tabs"
        :key="tab"
        :class="{ active: state.tab === index }"
        @click="state.tab = index"
      >
        {{ tab }}
      </button>
    </nav>
    <div class="page-scroll">
      <div v-if="pageId === 'connections'" class="platform-grid">
        <button
          v-for="(name, index) in ['飞书', '钉钉', 'Slack', '微信']"
          :key="name"
          @click="openPlatform(index)"
        >
          <Plug :size="21" /><strong>{{ name }}</strong
          ><span>配置连接</span>
        </button>
      </div>
      <div v-if="pageId === 'browser' && state.tab === 0" class="browser-shell">
        <div class="address-row">
          <Globe :size="16" /><input
            v-model="state.fields.url"
            placeholder="输入网页地址"
            aria-label="网页地址"
          /><button @click="drafts.explainPending(pageId)">前往</button>
        </div>
        <div class="browser-empty">
          <Globe :size="32" />
          <p>浏览环境等待宿主接入</p>
        </div>
      </div>
      <div v-if="pageId === 'calendar' && state.tab === 0" class="calendar-shell">
        <header><CalendarDays :size="18" />日历预览<span>待同步</span></header>
        <div class="weekdays">
          <span v-for="day in ['一', '二', '三', '四', '五', '六', '日']" :key="day">{{
            day
          }}</span>
        </div>
        <div class="calendar-grid">
          <div v-for="day in 35" :key="day">
            <span v-if="day <= 31">{{ day }}</span>
          </div>
        </div>
      </div>
      <div class="section-toolbar">
        <h2>{{ definition.tabs[state.tab] }}</h2>
        <button class="outline" @click="state.editing = !state.editing">
          <Plus :size="15" />{{ state.editing ? '收起配置' : '配置' }}
        </button>
      </div>
      <form
        v-if="
          state.editing ||
          (state.tab === 0 &&
            ['proxy', 'voice', 'vision', 'api', 'feishu', 'dingtalk', 'slack', 'wechat'].includes(
              pageId
            ))
        "
        class="config-card"
        @submit.prevent="drafts.explainPending(pageId)"
      >
        <label
          v-for="field in definition.fields"
          :key="field.key"
          class="config-field"
          :class="{ toggle: field.type === 'checkbox' }"
        >
          <span>{{ field.label }}</span>
          <select v-if="field.type === 'select'" v-model="state.fields[field.key]">
            <option value="">请选择</option>
            <option v-for="option in field.options" :key="option" :value="option">
              {{ option }}
            </option>
          </select>
          <textarea
            v-else-if="field.type === 'textarea'"
            :value="String(state.fields[field.key] ?? '')"
            :placeholder="field.placeholder"
            rows="4"
            @input="state.fields[field.key] = ($event.target as HTMLTextAreaElement).value"
          />
          <input
            v-else-if="field.type === 'checkbox'"
            v-model="state.fields[field.key]"
            type="checkbox"
          />
          <input
            v-else
            v-model="state.fields[field.key]"
            :type="field.type || 'text'"
            :placeholder="field.placeholder"
            autocomplete="off"
          />
        </label>
        <footer>
          <span>后端接入后可保存并启用</span><button class="primary" type="submit">保存配置</button>
        </footer>
      </form>
      <section v-else class="list-card">
        <header>
          <Search :size="14" /><input aria-label="筛选当前列表" placeholder="筛选列表" /><span
            >0 项</span
          >
        </header>
        <div class="empty-state">
          <Inbox :size="30" /><strong>{{ definition.empty }}</strong>
          <p>接入服务后，此处会显示真实数据和操作状态。</p>
        </div>
      </section>
      <p v-if="state.feedback" class="feedback" role="status">{{ state.feedback }}</p>
      <button v-if="pageId === 'chat-mode'" class="primary" @click="ui.showPage('chat')">
        进入 Agent 会话
      </button>
    </div>
  </section>
</template>
<style scoped>
.integration-page {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  padding: 24px clamp(16px, 4vw, 48px);
  color: var(--ui-text);
  background: var(--ui-bg);
}
.embedded {
  padding: 0;
}
.page-header {
  display: flex;
  align-items: flex-start;
  gap: 13px;
  padding-bottom: 20px;
  flex-shrink: 0;
}
h1 {
  margin: 0 0 6px;
  font-size: 22px;
  font-weight: 650;
  letter-spacing: -0.4px;
}
.page-header p {
  margin: 0;
  color: var(--ui-muted);
  font-size: 13px;
}
.back {
  border: 0;
  background: transparent;
  color: var(--ui-muted);
  padding: 5px;
}
.pending-note {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 11px 13px;
  border-radius: 8px;
  border: 1px solid var(--ui-border);
  color: var(--ui-muted);
  background: var(--ui-sidebar);
  font-size: 12px;
  flex-shrink: 0;
}
.pending-note svg {
  flex-shrink: 0;
}
.page-tabs {
  display: flex;
  gap: 16px;
  overflow-x: auto;
  border-bottom: 1px solid var(--ui-border);
  margin-top: 16px;
  flex-shrink: 0;
}
.page-tabs button {
  padding: 11px 3px;
  border: 0;
  border-bottom: 2px solid transparent;
  color: var(--ui-muted);
  background: transparent;
  white-space: nowrap;
  font-size: 13px;
}
.page-tabs button.active {
  color: var(--ui-accent);
  border-bottom-color: var(--ui-accent);
}
.page-scroll {
  overflow: auto;
  padding: 22px 2px;
  min-height: 0;
}
.section-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
h2 {
  font-size: 15px;
  margin: 0;
  font-weight: 600;
}
.outline,
.primary,
.address-row button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 7px 12px;
  border-radius: 7px;
  border: 1px solid var(--ui-border);
  background: var(--ui-surface);
  color: var(--ui-text);
  font-size: 12px;
}
.primary {
  background: var(--ui-accent);
  color: var(--ui-on-accent);
  border-color: transparent;
}
.list-card,
.config-card,
.browser-shell,
.calendar-shell {
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-surface);
  overflow: hidden;
  margin-bottom: 20px;
}
.list-card header,
.address-row,
.calendar-shell header {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--ui-border);
  color: var(--ui-muted);
  font-size: 12px;
}
.list-card input,
.address-row input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
}
.empty-state,
.browser-empty {
  display: grid;
  justify-items: center;
  gap: 10px;
  padding: 48px 20px;
  color: var(--ui-muted);
  text-align: center;
}
.empty-state strong {
  font-size: 13px;
  font-weight: 500;
}
.empty-state p,
.browser-empty p {
  font-size: 12px;
  margin: 0;
}
.config-card {
  padding: 22px;
}
.config-field {
  display: grid;
  grid-template-columns: minmax(100px, 1fr) minmax(140px, 2fr);
  gap: 16px;
  align-items: start;
  padding: 13px 0;
  font-size: 13px;
}
.config-field input:not([type='checkbox']),
.config-field select,
textarea {
  width: 100%;
  min-width: 0;
  border: 1px solid var(--ui-border);
  border-radius: 7px;
  color: var(--ui-text);
  background: var(--ui-bg);
  padding: 9px 11px;
}
textarea {
  resize: vertical;
  min-height: 85px;
}
.toggle input {
  justify-self: start;
  accent-color: var(--ui-accent);
}
.config-card footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  border-top: 1px solid var(--ui-border);
  margin-top: 15px;
  padding-top: 16px;
  color: var(--ui-muted);
  font-size: 12px;
}
.feedback {
  padding: 12px;
  border-radius: 8px;
  background: var(--ui-accent-soft);
  color: var(--ui-secondary);
  font-size: 13px;
}
.platform-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(125px, 1fr));
  gap: 10px;
  margin-bottom: 20px;
}
.platform-grid button {
  display: grid;
  justify-items: start;
  gap: 7px;
  padding: 18px;
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-surface);
  color: var(--ui-text);
}
.platform-grid span {
  color: var(--ui-muted);
  font-size: 11px;
}
.calendar-shell header span {
  margin-left: auto;
}
.weekdays,
.calendar-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
}
.weekdays span {
  text-align: center;
  color: var(--ui-muted);
  font-size: 11px;
  padding: 8px;
}
.calendar-grid div {
  border: 1px solid var(--ui-border);
  min-height: 55px;
  padding: 7px;
  font-size: 11px;
}
@media (max-width: 620px) {
  .config-field {
    grid-template-columns: 1fr;
    gap: 7px;
  }
  .config-card {
    padding: 14px;
  }
  h1 {
    font-size: 19px;
  }
}
</style>
