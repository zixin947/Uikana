<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useDesktopFeaturesStore } from '../../stores/desktopFeatures'
import { useSettingsStore } from '../../stores/settings'

const desktop = useDesktopFeaturesStore()
const settings = useSettingsStore()
const enabled = ref(false)
const accelerator = ref('CommandOrControl+Shift+Space')
const saving = ref(false)
const error = ref('')
const shortcuts = [
  ['搜索与命令', 'K'],
  ['新建会话', 'N'],
  ['打开设置', ','],
  ['展开或收起侧栏', 'B'],
  ['终端任务', 'J']
]
const modifier = /Mac/i.test(navigator.platform) ? '⌘' : 'Ctrl'
const choices = [
  ['CommandOrControl+Shift+Space', modifier + ' + Shift + 空格'],
  ['CommandOrControl+Alt+Shift+U', modifier + ' + Alt + Shift + U'],
  ['Control+Alt+Shift+U', 'Ctrl + Alt + Shift + U'],
  ['CommandOrControl+Alt+K', modifier + ' + Alt + K']
]
watch(
  () => desktop.state?.shortcut,
  (state) => {
    if (state) {
      enabled.value = state.enabled
      accelerator.value = state.accelerator
    }
  },
  { immediate: true }
)
onMounted(() => {
  void desktop.refresh().catch(() => {})
})

async function saveShortcut(): Promise<void> {
  if (!window.api?.desktop || saving.value) return
  error.value = ''
  saving.value = true
  try {
    desktop.state = await window.api.desktop.saveShortcut(enabled.value, accelerator.value)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '系统未能保存快捷键。'
  } finally {
    saving.value = false
  }
}

function startGuide(): void {
  settings.closeSettings()
  desktop.introOpen = true
}
</script>
<template>
  <section class="shortcut-panel">
    <h2>快捷键</h2>
    <p>在 Uikana 窗口内快速切换常用操作。</p>
    <div class="shortcut-list">
      <div v-for="[label, key] in shortcuts" :key="key">
        <span>{{ label }}</span
        ><span
          ><kbd>{{ modifier }}</kbd
          ><kbd>{{ key }}</kbd></span
        >
      </div>
      <div><span>关闭浮层</span><kbd>Esc</kbd></div>
      <div><span>发送消息</span><kbd>Enter</kbd></div>
      <div>
        <span>输入换行</span><span><kbd>Shift</kbd><kbd>Enter</kbd></span>
      </div>
    </div>
    <p>分隔条可用方向键调整，按住 Shift 加快调整。</p>
    <div v-if="desktop.state" class="shortcut-list">
      <form class="desktop-shortcut" @submit.prevent="saveShortcut">
        <label><input v-model="enabled" type="checkbox" />全局快捷键唤出快速任务</label>
        <select v-model="accelerator" aria-label="选择全局快捷键">
          <option v-for="[key, name] in choices" :key="key" :value="key">{{ name }}</option>
        </select>
        <button type="submit" :disabled="saving">保存</button>
        <span v-if="error" role="alert">{{ error }}</span>
        <span v-else role="status">{{
          desktop.state.shortcut.registered
            ? '系统已注册'
            : desktop.state.shortcut.enabled
              ? '注册失败'
              : '已关闭'
        }}</span>
      </form>
      <div>
        <span>Dock 未读角标 {{ desktop.badge }}</span>
        <button type="button" :disabled="!desktop.unread.length" @click="desktop.markRead()">
          全部标为已读
        </button>
      </div>
      <div>
        <span>新用户配置引导</span>
        <button type="button" @click="startGuide">重新打开</button>
      </div>
    </div>
  </section>
</template>
<style scoped>
h2 {
  font-size: 21px;
  margin: 0 0 8px;
}
p {
  color: var(--ui-muted);
  font-size: 13px;
  margin: 8px 0 24px;
}
.shortcut-list {
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-surface);
}
.shortcut-list > div {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: center;
  padding: 14px 18px;
  border-bottom: 1px solid var(--ui-border);
  font-size: 13px;
}
.shortcut-list > div:last-child {
  border-bottom: 0;
}
.desktop-shortcut {
  padding: 14px 18px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 9px;
  border-bottom: 1px solid var(--ui-border);
  font-size: 13px;
}
.desktop-shortcut span {
  color: var(--ui-muted);
}
.desktop-shortcut [role='alert'] {
  color: var(--ui-danger);
}
button,
select {
  background: var(--ui-surface);
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  padding: 4px 7px;
  font: inherit;
}
kbd {
  display: inline-block;
  min-width: 26px;
  text-align: center;
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  background: var(--ui-bg);
  padding: 3px 6px;
  margin-left: 5px;
  color: var(--ui-muted);
  font-size: 11px;
}
</style>
