<script setup lang="ts">
import {
  PanelLeft,
  ListTodo,
  CalendarDays,
  FileText,
  Bookmark,
  BookOpen,
  History,
  Blocks,
  Check,
  Settings,
  UserRound,
  Globe
} from '@lucide/vue'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'
import { useServicesStore } from '../../stores/services'
const ui = useInterfaceStore()
const settings = useSettingsStore()
const services = useServicesStore()
const tools = [
  { id: 'chat', label: '任务', icon: ListTodo },
  { id: 'calendar', label: '日程', icon: CalendarDays },
  { id: 'automations', label: '自动化', icon: FileText },
  { id: 'vault', label: '笔记与文档', icon: Bookmark },
  { id: 'rag', label: '知识库', icon: BookOpen, settings: true },
  { id: 'history', label: '历史搜索', icon: History },
  { id: 'extensions', label: 'Skills 与 MCP', icon: Blocks, settings: true },
  { id: 'browser', label: '浏览器', icon: Globe }
]
function open(id: string, inSettings = false): void {
  if (inSettings) {
    ui.settingsPage = id
    settings.openSettings()
  } else if (id === 'history') ui.paletteOpen = true
  else ui.showPage(id)
}
</script>
<template>
  <aside class="icon-rail" aria-label="应用导航">
    <button
      class="rail-collapse"
      title="展开或收起项目侧栏"
      aria-label="展开或收起项目侧栏"
      @click="ui.toggleSidebar"
    >
      <PanelLeft :size="18" />
    </button>
    <nav>
      <button
        v-for="item in tools"
        :key="item.id"
        :title="item.label"
        :aria-label="item.label"
        :class="{ active: ui.activePage === item.id }"
        @click="open(item.id, item.settings)"
      >
        <component :is="item.icon" :size="19" />
      </button>
    </nav>
    <footer>
      <button
        :title="`服务状态 ${services.overall}`"
        aria-label="查看服务状态"
        :class="{ healthy: services.overall === 'ready' }"
        @click="open('updates', true)"
      >
        <Check :size="18" />
      </button>
      <button title="设置" aria-label="打开设置" @click="open('appearance', true)">
        <Settings :size="18" />
      </button>
      <button
        class="rail-avatar"
        title="账户"
        aria-label="账户与订阅"
        @click="open('account', true)"
      >
        <UserRound :size="18" />
      </button>
    </footer>
  </aside>
</template>
<style scoped>
.icon-rail {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 52px;
  flex: 0 0 52px;
  min-height: 0;
  padding: calc(var(--window-titlebar-inset, 0px) + 12px) 7px 10px;
  background: var(--ui-rail);
  color: var(--ui-muted);
}
.icon-rail::after {
  content: '';
  position: absolute;
  top: var(--window-titlebar-inset, 0px);
  right: 0;
  bottom: 0;
  width: 1px;
  background: var(--ui-border);
  pointer-events: none;
}
nav {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  overflow-y: auto;
  margin-top: 24px;
}
button {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  padding: 0;
  border: 0;
  border-radius: 7px;
  color: var(--ui-muted);
  background: transparent;
}
button:hover,
button.active {
  color: var(--ui-text);
  background: var(--ui-hover);
}
footer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: auto;
  padding-top: 18px;
}
.healthy {
  background: var(--ui-hover);
  color: var(--ui-text);
}
.rail-avatar {
  background: var(--ui-accent-soft);
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
}
@media (max-height: 640px) {
  nav {
    gap: 2px;
    margin-top: 12px;
  }
  button {
    height: 32px;
  }
  footer {
    gap: 3px;
    padding-top: 8px;
  }
}
</style>
