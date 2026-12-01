<script setup lang="ts">
const shortcuts = [
  ['搜索与命令', 'K'],
  ['新建会话', 'N'],
  ['打开设置', ','],
  ['展开或收起侧栏', 'B'],
  ['终端任务', 'J']
]
const modifier = /Mac/i.test(navigator.platform) ? '⌘' : 'Ctrl'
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
    <p>分隔条可用方向键调整，按住 Shift 加快调整。系统全局快捷键待宿主接入。</p>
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
