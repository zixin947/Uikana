<script setup lang="ts">
import { Monitor, Moon, Sun } from '@lucide/vue'
import { useInterfaceStore } from '../../stores/interface'
import type { ThemeMode } from '../../lib/interfacePreferences'
const ui = useInterfaceStore()
const themes: { value: ThemeMode; label: string; icon: typeof Sun }[] = [
  { value: 'light', label: '浅色', icon: Sun },
  { value: 'dark', label: '深色', icon: Moon },
  { value: 'system', label: '跟随系统', icon: Monitor }
]
</script>
<template>
  <section class="appearance-panel">
    <h2>外观</h2>
    <p>选择适合当前环境的界面主题。</p>
    <fieldset>
      <legend>主题</legend>
      <div class="theme-options">
        <label
          v-for="theme in themes"
          :key="theme.value"
          :class="{ selected: ui.preferences.theme === theme.value }"
        >
          <div class="theme-sample" :class="theme.value">
            <span />
            <div><i /><i /><i /></div>
          </div>
          <span class="theme-name"
            ><component :is="theme.icon" :size="15" />{{ theme.label
            }}<input
              type="radio"
              name="theme"
              :checked="ui.preferences.theme === theme.value"
              @change="ui.setTheme(theme.value)"
          /></span>
        </label>
      </div>
    </fieldset>
    <section class="layout-settings">
      <label
        ><span>会话标签栏</span
        ><input
          v-model="ui.preferences.showSessionTabs"
          type="checkbox"
          aria-label="显示顶部会话标签"
        /><span>{{ ui.preferences.showSessionTabs ? '显示' : '隐藏' }}</span></label
      >
      <h3>工作台布局</h3>
      <label
        ><span>左侧栏宽度</span
        ><input
          v-model.number="ui.preferences.sidebarWidth"
          type="range"
          min="200"
          max="380"
        /><output>{{ ui.preferences.sidebarWidth }} px</output></label
      >
      <label
        ><span>文件列表宽度</span
        ><input
          v-model.number="ui.preferences.explorerWidth"
          type="range"
          min="220"
          max="640"
        /><output>{{ ui.preferences.explorerWidth }} px</output></label
      >
      <label
        ><span>终端高度</span
        ><input
          v-model.number="ui.preferences.terminalHeight"
          type="range"
          min="160"
          max="600"
        /><output>{{ ui.preferences.terminalHeight }} px</output></label
      >
      <p>也可拖动面板分隔条。双击分隔条恢复默认尺寸。</p>
    </section>
  </section>
</template>
<style scoped>
.appearance-panel {
  color: var(--ui-text);
}
h2 {
  font-size: 21px;
  margin: 0 0 8px;
}
p {
  color: var(--ui-muted);
  font-size: 13px;
  margin: 6px 0 24px;
}
fieldset {
  border: 0;
  padding: 0;
  margin: 0;
}
legend,
h3 {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 14px;
}
.theme-options {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.theme-options > label {
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  padding: 8px;
  cursor: pointer;
}
.theme-options > label.selected {
  border-color: var(--ui-accent);
  box-shadow: 0 0 0 1px var(--ui-accent);
}
.theme-sample {
  height: 95px;
  display: flex;
  border: 1px solid #d8d8d8;
  border-radius: 5px;
  overflow: hidden;
  background: #fafafa;
}
.theme-sample > span {
  width: 28%;
  background: #e5e5e5;
}
.theme-sample > div {
  padding: 15px 10px;
  display: grid;
  gap: 7px;
  align-content: start;
  flex: 1;
}
.theme-sample i {
  display: block;
  height: 5px;
  background: #c8c8c8;
  border-radius: 3px;
}
.theme-sample.dark {
  background: #191919;
  border-color: #373737;
}
.theme-sample.dark > span {
  background: #121212;
}
.theme-sample.dark i {
  background: #4f4f4f;
}
.theme-sample.system {
  background: linear-gradient(110deg, #fafafa 50%, #191919 50%);
}
.theme-name {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 3px 2px;
  font-size: 12px;
}
.theme-name input {
  margin-left: auto;
  accent-color: var(--ui-accent);
}
.layout-settings {
  border: 1px solid var(--ui-border);
  background: var(--ui-surface);
  border-radius: 10px;
  margin-top: 28px;
  padding: 20px;
}
.layout-settings label {
  display: grid;
  grid-template-columns: 100px minmax(0, 1fr) 56px;
  gap: 12px;
  align-items: center;
  padding: 12px 0;
  font-size: 12px;
}
input[type='range'] {
  width: 100%;
  accent-color: var(--ui-accent);
}
output {
  color: var(--ui-muted);
}
.layout-settings p {
  margin-bottom: 0;
  font-size: 11px;
}
@media (max-width: 560px) {
  .theme-options {
    gap: 6px;
  }
  .theme-sample {
    height: 65px;
  }
  .theme-name {
    flex-wrap: wrap;
    font-size: 11px;
  }
  .layout-settings {
    padding: 12px;
  }
  .layout-settings label {
    grid-template-columns: 80px minmax(0, 1fr) 42px;
    gap: 5px;
  }
}
</style>
