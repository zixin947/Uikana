<script setup lang="ts">
import { computed, ref } from 'vue'
import { RefreshCw } from '@lucide/vue'
import type { OrganizerKind, OrganizerState } from '../../../../preload/organizerTypes'

const props = defineProps<{ kind: OrganizerKind; groups?: { id: string; name: string }[] }>()
const emit = defineEmits<{ synced: [] }>()
const state = ref<OrganizerState>()
const target = ref('')
const group = ref('')
const busy = ref(false)
const error = ref('')
const feedback = ref('')
const serviceName = computed(() => (props.kind === 'reminders' ? 'macOS 提醒事项' : 'macOS 日历'))

async function act(action: () => Promise<void>): Promise<void> {
  if (busy.value) return
  if (!window.api?.organizer) {
    error.value = '请在 Uikana 桌面窗口操作。'
    return
  }
  error.value = ''
  feedback.value = ''
  busy.value = true
  try {
    await action()
  } catch (reason) {
    error.value =
      reason instanceof Error
        ? reason.message.replace(/^Error invoking remote method '[^']+': Error: /, '')
        : '同步失败。'
  } finally {
    busy.value = false
  }
}

function setState(value: OrganizerState): void {
  state.value = value
  target.value = value.binding?.calendarId ?? ''
  group.value = value.binding?.groupId ?? ''
}

function refresh(event: Event): void {
  if ((event.currentTarget as HTMLDetailsElement).open)
    void act(async () => setState(await window.api.organizer.status(props.kind)))
}

function authorize(): void {
  void act(async () => setState(await window.api.organizer.authorize(props.kind)))
}

function bind(): void {
  void act(async () =>
    setState(await window.api.organizer.bind(props.kind, target.value, group.value || undefined))
  )
}

function unbind(): void {
  void act(async () => setState(await window.api.organizer.bind(props.kind, null)))
}

function sync(): void {
  void act(async () => {
    const result = await window.api.organizer.sync(props.kind)
    feedback.value = `已导入 ${result.imported} 项，已同步到系统 ${result.exported} 项`
    if (result.conflicts) feedback.value += `，${result.conflicts} 项有冲突，保留两端内容`
    if (result.pending) feedback.value += `，${result.pending} 项可再次同步`
    emit('synced')
  })
}
</script>

<template>
  <details class="system-sync" @toggle="refresh">
    <summary>
      <RefreshCw :size="14" />与{{ serviceName }}同步<span v-if="state?.binding">{{
        state.binding.label
      }}</span>
    </summary>
    <div class="system-sync-body">
      <p v-if="busy" role="status">正在读取或同步…</p>
      <p v-if="error" class="system-sync-error" role="alert">{{ error }}</p>
      <p v-if="feedback" role="status">{{ feedback }}</p>
      <p v-if="state?.status === 'unsupported'">此同步功能仅支持 macOS。</p>
      <template v-else-if="state?.status === 'notDetermined'">
        <p>授权后选择一个列表，Uikana 只同步所选目标。</p>
        <button type="button" :disabled="busy" @click="authorize">授权访问{{ serviceName }}</button>
      </template>
      <p v-else-if="state?.status === 'denied'">
        请在「系统设置 → 隐私与安全性」中为 Uikana 开启访问，再重新打开此面板。
      </p>
      <template v-else-if="state?.status === 'granted'">
        <div class="system-sync-fields">
          <label
            >系统{{ kind === 'calendar' ? '日历' : '列表' }}
            <select v-model="target" :disabled="busy">
              <option value="">选择同步目标</option>
              <option v-for="item in state.targets" :key="item.id" :value="item.id">
                {{ item.source }} · {{ item.title }}
              </option>
            </select>
          </label>
          <label v-if="kind === 'calendar'"
            >Uikana 分组
            <select v-model="group" :disabled="busy">
              <option value="">未分组</option>
              <option v-for="item in groups" :key="item.id" :value="item.id">
                {{ item.name }}
              </option>
            </select>
          </label>
          <button type="button" :disabled="!target || busy" @click="bind">连接</button>
        </div>
        <div v-if="state.binding" class="system-sync-fields">
          <button type="button" :disabled="busy" @click="sync">立即同步</button>
          <button type="button" :disabled="busy" @click="unbind">解除连接</button>
          <small v-if="kind === 'calendar'">最近 30 天至未来 365 天，不含重复日程</small>
        </div>
      </template>
    </div>
  </details>
</template>

<style scoped>
.system-sync {
  min-width: 0;
  border-bottom: 1px solid var(--ui-border);
  font-size: 13px;
}
summary {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 9px 14px;
  cursor: pointer;
}
summary span,
small {
  color: var(--ui-muted);
}
.system-sync-body {
  display: grid;
  gap: 8px;
  padding: 0 14px 12px;
}
.system-sync-body p {
  margin: 0;
  max-width: 56em;
}
.system-sync-fields {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 8px;
}
label {
  display: grid;
  gap: 4px;
}
button,
select {
  padding: 5px 9px;
  color: inherit;
  border-radius: 6px;
  border: 1px solid var(--ui-border);
  background: var(--ui-sidebar);
  font: inherit;
}
button {
  width: fit-content;
  cursor: pointer;
}
button:disabled {
  cursor: default;
  opacity: 0.5;
}
.system-sync-error {
  color: var(--ui-danger, #d45f66);
}
</style>
