<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { KeyRound, Plus, RefreshCw, Trash2 } from '@lucide/vue'
import {
  modelChannels,
  type AccountKind,
  type AccountStates,
  type ModelChannel,
  type ModelChannelInput,
  type UsageSummary
} from '../../lib/modelChannels'
import { useChatStore } from '../../stores/chat'
import { useSettingsStore } from '../../stores/settings'
import { useInterfaceStore } from '../../stores/interface'

const settings = useSettingsStore()
const chat = useChatStore()
const ui = useInterfaceStore()
const editing = ref<ModelChannelInput | null>(null)
const editingId = ref<string | null>(null)
const confirmDelete = ref<string | null>(null)
const busy = ref(false)
const error = ref('')
const usage = ref<UsageSummary | null>(null)
const accounts = ref<AccountStates | null>(null)
const accountLink = ref<{ kind: AccountKind; url: string; userCode?: string } | null>(null)
const days = ref(7)
const conversation = ref('')
const routes = ref({ agent: '', chat: '' })
const names = new Map<string, string>()
let usageRevision = 0
let statusTimer: ReturnType<typeof setInterval> | undefined

const data = computed(() => settings.channelSettings)
const count = new Intl.NumberFormat('zh-CN')
const accountLabels: Record<string, string> = {
  idle: '等候登录',
  pending: '等待浏览器授权',
  connected: '已登录',
  declined: '已拒绝授权',
  failed: '授权未完成',
  cancelled: '已取消',
  expired: '授权已过期'
}

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : '模型设置请求失败。'
}

async function reload(): Promise<void> {
  await settings.loadChannels()
  routes.value = { agent: data.value.routes.agent ?? '', chat: data.value.routes.chat ?? '' }
  for (const entry of chat.conversations) names.set(entry.id, entry.title)
}

async function refreshUsage(): Promise<void> {
  const revision = ++usageRevision
  try {
    const next = await modelChannels.usage(days.value, conversation.value)
    if (revision === usageRevision) usage.value = next
  } catch (reason) {
    if (revision === usageRevision) error.value = message(reason)
  }
}

async function refreshAccounts(): Promise<void> {
  try {
    accounts.value = await modelChannels.accounts()
    const state = accountLink.value ? accounts.value[accountLink.value.kind].state : ''
    if (state && state !== 'pending') {
      accountLink.value = null
      if (state === 'connected') await settings.loadChannels()
    }
  } catch (reason) {
    error.value = message(reason)
  }
}

watch([days, conversation], refreshUsage)
onMounted(() => {
  void reload().catch((reason) => {
    error.value = message(reason)
  })
  void refreshUsage()
  void refreshAccounts()
  statusTimer = setInterval(() => {
    if (accountLink.value) void refreshAccounts()
  }, 1800)
})
onBeforeUnmount(() => clearInterval(statusTimer))

function openEditor(entry?: ModelChannel): void {
  confirmDelete.value = null
  editingId.value = entry?.id ?? null
  editing.value = {
    title: entry?.title ?? '',
    baseUrl: entry?.baseUrl ?? settings.settings.baseUrl,
    model: entry?.model ?? settings.settings.model,
    wire: entry?.wire ?? 'completions',
    credential: entry?.credential ?? 'current',
    envName: entry?.envName ?? null,
    apiKey: ''
  }
}

function switchCredential(): void {
  if (!editing.value) return
  if (editing.value.credential === 'chatgpt') {
    editing.value.baseUrl = 'https://api.openai.com/v1'
    editing.value.wire = 'responses'
    editing.value.model = ''
  } else if (editing.value.credential === 'current') {
    editing.value.baseUrl = settings.settings.baseUrl
    editing.value.wire = 'completions'
    editing.value.model = settings.settings.model
  }
}

async function perform(operation: () => Promise<void>): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await operation()
  } catch (reason) {
    error.value = message(reason)
  } finally {
    busy.value = false
  }
}

async function save(): Promise<void> {
  if (!editing.value) return
  const { apiKey, ...form } = editing.value
  const body = {
    ...form,
    envName: form.credential === 'environment' ? form.envName : null,
    ...(form.credential === 'keychain' && apiKey ? { apiKey } : {})
  }
  await perform(async () => {
    await modelChannels.save(body, editingId.value)
    editing.value = null
    await reload()
    ui.notify('已保存模型渠道')
  })
}

async function changeRoutes(): Promise<void> {
  await perform(async () => {
    await modelChannels.assign({
      agent: routes.value.agent || null,
      chat: routes.value.chat || null
    })
    await reload()
    ui.notify('模型分流将在下一回合生效')
  })
}

function channelName(id: string): string {
  return id === 'default'
    ? '默认模型设置'
    : (data.value.channels.find((entry) => entry.id === id)?.title ?? '已删除的渠道')
}

function start(kind: AccountKind): void {
  void perform(async () => {
    accountLink.value = { kind, ...(await modelChannels.login(kind)) }
    await refreshAccounts()
  })
}

function forget(kind: AccountKind, action: 'cancel' | 'logout'): void {
  void perform(async () => {
    await modelChannels.cancel(kind, action)
    accountLink.value = null
    await refreshAccounts()
    await settings.loadChannels()
  })
}
</script>

<template>
  <section class="channels-panel" aria-label="模型渠道">
    <header>
      <h2>模型渠道</h2>
      <button type="button" @click="openEditor()"><Plus :size="15" />添加渠道</button>
    </header>
    <p v-if="error" role="alert" class="channel-error">{{ error }}</p>
    <form v-if="editing" class="channel-form" @submit.prevent="save">
      <label>渠道名称<input v-model="editing.title" maxlength="80" required /></label>
      <label
        >凭据来源
        <select v-model="editing.credential" :disabled="!!editingId" @change="switchCredential">
          <option value="current">沿用同地址的默认凭据</option>
          <option value="keychain">系统钥匙串</option>
          <option value="environment">环境变量</option>
          <option value="chatgpt">ChatGPT 授权</option>
        </select>
      </label>
      <label
        >Base URL<input
          v-model="editing.baseUrl"
          type="url"
          maxlength="500"
          :readonly="!!editingId || ['chatgpt', 'current'].includes(editing.credential)"
          required
      /></label>
      <label>模型 ID<input v-model="editing.model" maxlength="160" required /></label>
      <label
        >接口格式
        <select v-model="editing.wire" :disabled="editing.credential === 'chatgpt'">
          <option value="completions">Chat Completions</option>
          <option value="responses">Responses</option>
        </select>
      </label>
      <label v-if="editing.credential === 'keychain'"
        >API Key<input
          v-model="editing.apiKey"
          autocomplete="new-password"
          type="password"
          :placeholder="editingId ? '留空保留现有 Key' : ''"
      /></label>
      <label v-if="editing.credential === 'environment'"
        >环境变量<input
          v-model="editing.envName"
          placeholder="UIKANA_CHANNEL_PROVIDER_KEY"
          :readonly="!!editingId"
          required
      /></label>
      <div class="channel-controls">
        <button type="button" @click="editing = null">取消</button
        ><button type="submit" :disabled="busy">保存渠道</button>
      </div>
    </form>
    <ul v-if="data.channels.length" class="channel-list">
      <li v-for="entry in data.channels" :key="entry.id">
        <div>
          <strong>{{ entry.title }}</strong
          ><small
            >{{ entry.model }} · {{ entry.hasCredential ? '凭据已配置' : '待配置凭据' }}</small
          >
        </div>
        <template v-if="confirmDelete === entry.id">
          <button type="button" @click="confirmDelete = null">取消</button>
          <button
            type="button"
            :disabled="busy"
            @click="
              perform(async () => {
                await modelChannels.remove(entry.id)
                confirmDelete = null
                await reload()
              })
            "
          >
            确认删除
          </button>
        </template>
        <template v-else>
          <button type="button" @click="openEditor(entry)">编辑</button>
          <button type="button" aria-label="删除渠道" @click="confirmDelete = entry.id">
            <Trash2 :size="15" />
          </button>
        </template>
      </li>
    </ul>
    <form class="channel-card channel-form" @submit.prevent="changeRoutes">
      <h3>模型分流</h3>
      <label
        >Agent 渠道<select v-model="routes.agent">
          <option value="">默认模型设置</option>
          <option v-for="entry in data.channels" :key="entry.id" :value="entry.id">
            {{ entry.title }}
          </option>
        </select></label
      >
      <label
        >Chat 渠道<select v-model="routes.chat">
          <option value="">默认模型设置</option>
          <option v-for="entry in data.channels" :key="entry.id" :value="entry.id">
            {{ entry.title }}
          </option>
        </select></label
      >
      <div class="channel-controls"><button type="submit" :disabled="busy">保存分流</button></div>
    </form>
    <section class="channel-card account-card" aria-label="账号授权">
      <h3><KeyRound :size="15" />账号授权</h3>
      <div
        v-for="(label, kind) in { chatgpt: 'ChatGPT / Codex', copilot: 'GitHub Copilot' }"
        :key="kind"
        class="account-row"
      >
        <div>
          <strong>{{ label }}</strong>
          <small v-if="kind === 'copilot' && accounts && !accounts.copilot.ready"
            >需要启用设备授权的 GitHub OAuth 应用。</small
          >
          <small v-else>{{
            accounts?.[kind].connected ? '已登录' : accountLabels[accounts?.[kind].state ?? 'idle']
          }}</small>
          <small v-if="kind === 'copilot'">账号授权与模型渠道分开。订阅推理通道待接入。</small>
        </div>
        <button
          v-if="accounts?.[kind].connected"
          type="button"
          :disabled="busy"
          @click="forget(kind, 'logout')"
        >
          退出
        </button>
        <button
          v-else
          type="button"
          :disabled="busy || !!accountLink || (kind === 'copilot' && !accounts?.copilot.ready)"
          @click="start(kind)"
        >
          登录
        </button>
      </div>
      <div v-if="accountLink" class="account-row">
        <div>
          <a :href="accountLink.url" target="_blank" rel="noopener noreferrer">在浏览器继续授权</a
          ><small v-if="accountLink.userCode">设备码 {{ accountLink.userCode }}</small>
        </div>
        <button type="button" @click="forget(accountLink.kind, 'cancel')">取消授权</button>
      </div>
      <div class="account-row">
        <div>
          <strong>xAI</strong><small>可用 API Key 添加渠道。账号 OAuth 需要合作伙伴资格。</small>
        </div>
        <a href="https://console.x.ai/" target="_blank" rel="noopener noreferrer">打开控制台</a>
      </div>
    </section>
    <section class="channel-card" aria-label="模型用量">
      <header>
        <h3>模型用量</h3>
        <button type="button" @click="refreshUsage"><RefreshCw :size="14" />刷新</button>
      </header>
      <div class="usage-filters">
        <label
          >统计周期<select v-model.number="days">
            <option :value="7">最近 7 天</option>
            <option :value="31">最近 31 天</option>
          </select></label
        >
        <label
          >会话<select v-model="conversation">
            <option value="">全部会话</option>
            <option v-for="id in usage?.conversations" :key="id" :value="id">
              {{ names.get(id) ?? '已删除的会话 · ' + id.slice(-6) }}
            </option>
          </select></label
        >
      </div>
      <p v-if="usage?.totals.requests" class="usage-totals">
        {{ count.format(usage.totals.requests) }} 次调用 · 输入
        {{ count.format(usage.totals.input) }} · 输出 {{ count.format(usage.totals.output) }}
        <span v-if="usage.totals.missing"> · {{ usage.totals.missing }} 次未报告 token</span>
      </p>
      <p v-else>选定范围内暂无用量记录。</p>
      <ul v-if="usage?.models.length" class="channel-list">
        <li v-for="entry in usage.models" :key="entry.channelId + ':' + entry.model">
          <div>
            <strong>{{ entry.model }}</strong
            ><small>{{ channelName(entry.channelId) }}</small>
          </div>
          <span
            >{{ entry.requests }} 次 · {{ count.format(entry.input + entry.output) }} token</span
          >
        </li>
      </ul>
    </section>
  </section>
</template>

<style scoped>
.channels-panel {
  max-width: 720px;
  font-size: 13px;
  display: grid;
  gap: 13px;
  padding: 2px 0 24px;
}
header,
.account-row,
.channel-controls,
.channel-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 9px;
}
h2,
h3,
p {
  margin: 0;
  overflow-wrap: anywhere;
}
h2 {
  font-size: 17px;
}
h3 {
  font-size: 14px;
  display: flex;
  align-items: center;
  gap: 7px;
}
.channel-card {
  padding: 12px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  display: grid;
  gap: 12px;
}
.channel-form,
.usage-filters {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px;
}
.channel-form > h3,
.channel-controls {
  grid-column: 1 / -1;
}
.channel-controls {
  justify-content: flex-end;
}
label {
  display: grid;
  gap: 5px;
  color: var(--ui-secondary);
  min-width: 0;
}
button,
input,
select {
  padding: 5px 8px;
  color: var(--ui-text);
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  font: inherit;
  min-width: 0;
}
button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  white-space: nowrap;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
button:hover:not(:disabled) {
  background: var(--ui-hover);
}
.account-row div,
.channel-list li div {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
small {
  display: block;
  color: var(--ui-muted);
  margin-top: 4px;
}
a {
  color: var(--ui-info);
}
.channel-error {
  color: var(--ui-danger);
}
.channel-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: grid;
  gap: 6px;
}
.channel-list li {
  border-top: 1px solid var(--ui-border);
  padding: 7px 0;
  overflow-wrap: anywhere;
}
@media (max-width: 710px) {
  .channel-form,
  .usage-filters {
    grid-template-columns: minmax(0, 1fr);
  }
  .account-row {
    flex-wrap: wrap;
  }
}
</style>
