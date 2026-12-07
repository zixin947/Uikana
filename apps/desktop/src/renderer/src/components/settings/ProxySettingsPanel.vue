<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useInterfaceStore } from '../../stores/interface'

type ProxyMode = 'system' | 'direct' | 'manual'
interface ProxySettings {
  mode: ProxyMode
  address: string
  bypass: string
}
interface ProxyCheck {
  reachable: boolean
  proxied: boolean
  status: number | null
  elapsedMs: number
}

const url = 'http://127.0.0.1:8000/api/v1/network/proxy'
const modes: { value: ProxyMode; label: string; detail: string }[] = [
  { value: 'system', label: '系统代理', detail: '使用操作系统的代理设置。' },
  { value: 'direct', label: '直连', detail: '直接连接模型服务和扩展。' },
  { value: 'manual', label: '手动设置', detail: '指定 HTTP 或 HTTPS 代理。' }
]
const ui = useInterfaceStore()
const draft = ref<ProxySettings>({ mode: 'system', address: '', bypass: '' })
const result = ref<ProxyCheck | null>(null)
const pending = ref<'load' | 'save' | 'check' | null>(null)
const error = ref('')
const loaded = ref(false)
const canSubmit = computed(
  () =>
    loaded.value &&
    !pending.value &&
    (draft.value.mode !== 'manual' || draft.value.address.trim().length > 0)
)

async function request<T>(method: string, path = '', body?: ProxySettings): Promise<T> {
  const response = await fetch(url + path, {
    method,
    signal: AbortSignal.timeout(15000),
    ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  }).catch(() => {
    throw new Error('本地服务未响应，请重试。')
  })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new Error(
      typeof payload.message === 'string' ? payload.message : '代理设置请求失败，请重试。'
    )
  }
  return response.json() as Promise<T>
}

async function perform(operation: 'load' | 'save' | 'check'): Promise<void> {
  if (pending.value || (operation !== 'load' && !canSubmit.value)) return
  pending.value = operation
  error.value = ''
  result.value = null
  try {
    if (operation === 'load') {
      draft.value = await request<ProxySettings>('GET')
      loaded.value = true
    } else if (operation === 'save') {
      draft.value = await request<ProxySettings>('PUT', '', draft.value)
      ui.notify('代理设置已保存')
    } else {
      result.value = await request<ProxyCheck>('POST', '/check', draft.value)
    }
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : '代理设置请求失败。'
  } finally {
    pending.value = null
  }
}

onMounted(() => void perform('load'))
</script>

<template>
  <section class="proxy-settings" aria-labelledby="proxy-settings-title">
    <header>
      <h1 id="proxy-settings-title">代理设置</h1>
      <p>配置模型、内核和扩展的网络连接。应用内部服务始终直连。</p>
    </header>
    <form @submit.prevent="perform('save')" @input="result = null">
      <fieldset :disabled="!loaded || pending !== null">
        <legend>代理模式</legend>
        <label v-for="mode in modes" :key="mode.value" class="mode">
          <input v-model="draft.mode" type="radio" name="proxy-mode" :value="mode.value" />
          <span
            ><strong>{{ mode.label }}</strong
            ><small>{{ mode.detail }}</small></span
          >
        </label>
        <template v-if="draft.mode === 'manual'">
          <label class="field">
            代理地址
            <input v-model="draft.address" placeholder="http://127.0.0.1:7890" autocomplete="off" />
          </label>
          <label class="field">
            直连主机
            <input v-model="draft.bypass" placeholder="多个域名用逗号分隔" autocomplete="off" />
          </label>
        </template>
      </fieldset>
      <div class="actions">
        <button v-if="!loaded && error" type="button" @click="perform('load')">重新加载</button>
        <button v-else type="button" :disabled="!canSubmit" @click="perform('check')">
          {{ pending === 'check' ? '检查中…' : '检查连接' }}
        </button>
        <button class="primary" type="submit" :disabled="!canSubmit">
          {{ pending === 'save' ? '保存中…' : '保存' }}
        </button>
      </div>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="result" role="status">
        {{ result.reachable ? '模型服务可达' : '代理要求身份验证' }}
        · {{ result.proxied ? '使用代理' : '直连' }} · HTTP {{ result.status }} ·
        {{ result.elapsedMs }} ms
      </p>
    </form>
  </section>
</template>

<style scoped>
.proxy-settings {
  display: grid;
  max-width: 650px;
  gap: 18px;
}
h1 {
  margin: 0 0 6px;
  font-size: 19px;
}
p {
  margin: 0;
  color: var(--ui-muted);
  font-size: 13px;
}
form,
fieldset {
  display: grid;
  gap: 10px;
}
fieldset {
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}
legend {
  margin-bottom: 8px;
  font-weight: 600;
}
.mode {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  cursor: pointer;
}
.mode:has(:checked) {
  border-color: var(--ui-accent);
  background: var(--ui-hover);
}
.mode input {
  accent-color: var(--ui-accent);
}
.mode small {
  display: block;
  margin-top: 3px;
  color: var(--ui-muted);
}
.field {
  display: grid;
  min-width: 0;
  gap: 5px;
}
.field input {
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  color: var(--ui-text);
  background: var(--ui-bg);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}
button {
  padding: 7px 12px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  color: var(--ui-text);
  background: var(--ui-hover);
  cursor: pointer;
}
button.primary {
  border-color: var(--ui-accent);
}
button:disabled {
  opacity: 0.45;
  cursor: default;
}
.error {
  color: var(--ui-danger);
}
</style>
