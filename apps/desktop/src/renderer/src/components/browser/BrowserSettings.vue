<script setup lang="ts">
import { Globe, ArrowUpRight, ShieldCheck } from '@lucide/vue'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'
const ui = useInterfaceStore()
const settings = useSettingsStore()
function open(): void {
  settings.closeSettings()
  ui.showPage('browser')
}
</script>

<template>
  <section class="browser-settings">
    <div class="setting-heading">
      <Globe :size="24" />
      <div>
        <h3>内置浏览器</h3>
        <p>在工作台中打开网页，随时回到当前任务。</p>
      </div>
    </div>
    <button class="open-browser" @click="open">打开浏览器<ArrowUpRight :size="16" /></button>
    <div class="browser-info">
      <ShieldCheck :size="18" />
      <div>
        <strong>独立的网站会话</strong>
        <p>支持多标签、导航历史与网站登录。网站会话保存在本机，网页无法调用 Uikana 的应用接口。</p>
      </div>
    </div>
    <dl>
      <div>
        <dt>地址协议</dt>
        <dd>HTTP / HTTPS</dd>
      </div>
      <div>
        <dt>应用服务隔离</dt>
        <dd>网页不能访问保留端口 8000 / 8001</dd>
      </div>
      <div>
        <dt>标签快捷键</dt>
        <dd>⌘/Ctrl + T 新建 · W 关闭 · L 地址栏</dd>
      </div>
      <div>
        <dt>设备权限与下载</dt>
        <dd>暂未开放，可使用系统浏览器继续</dd>
      </div>
    </dl>
  </section>
</template>

<style scoped>
.browser-settings {
  max-width: 720px;
  padding: 26px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 24px;
  color: var(--ui-text);
}
.setting-heading {
  display: flex;
  gap: 14px;
  align-items: center;
}
.setting-heading > svg {
  color: var(--ui-muted);
  flex-shrink: 0;
}
h3 {
  margin: 0 0 7px;
  font-size: 18px;
}
p {
  margin: 0;
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.8;
}
.open-browser {
  display: flex;
  gap: 20px;
  align-items: center;
  padding: 10px 14px;
  color: var(--ui-text);
  background: var(--ui-hover);
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
}
.browser-info {
  display: flex;
  gap: 12px;
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  padding: 17px;
}
.browser-info > svg {
  flex-shrink: 0;
  color: var(--ui-muted);
}
strong {
  display: block;
  font-size: 13px;
  margin-bottom: 6px;
}
dl {
  width: 100%;
  margin: 0;
  font-size: 12px;
}
dl > div {
  display: flex;
  gap: 20px;
  justify-content: space-between;
  padding: 15px 0;
  border-bottom: 1px solid var(--ui-border);
}
dt {
  color: var(--ui-muted);
  flex-shrink: 0;
}
dd {
  margin: 0;
  text-align: right;
  line-height: 1.6;
}
@media (max-width: 640px) {
  .browser-settings {
    padding: 18px;
  }
  dl > div {
    flex-direction: column;
    gap: 6px;
  }
  dd {
    text-align: left;
  }
}
</style>
