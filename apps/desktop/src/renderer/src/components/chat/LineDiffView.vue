<script setup lang="ts">
import { computed } from 'vue'
import hljs from 'highlight.js/lib/common'
import { lineDiff } from '../../lib/lineDiff'
const props = defineProps<{ before: string; after: string; path: string }>()
const diff = computed(() => lineDiff(props.before, props.after))
const language = computed(
  () =>
    ({
      ts: 'typescript',
      tsx: 'typescript',
      js: 'javascript',
      jsx: 'javascript',
      py: 'python',
      vue: 'xml',
      html: 'xml',
      sh: 'bash',
      md: 'markdown'
    })[props.path.split('.').at(-1) || ''] ||
    props.path.split('.').at(-1) ||
    ''
)
function highlight(text: string): string {
  if (hljs.getLanguage(language.value))
    return hljs.highlight(text, { language: language.value, ignoreIllegals: true }).value
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}
</script>
<template>
  <section class="line-diff" aria-label="逐行文件差异">
    <header>
      <span class="added">+{{ diff.added }}</span
      ><span class="removed">−{{ diff.removed }}</span
      ><small>原行号 / 新行号</small>
    </header>
    <p v-if="diff.coarse">改动较大，以下按整段替换展示与计数。</p>
    <div class="diff-scroll" tabindex="0">
      <div v-for="(line, index) in diff.lines" :key="index" class="diff-line" :class="line.kind">
        <span class="number">{{ line.before }}</span
        ><span class="number">{{ line.after }}</span
        ><span class="sign">{{
          line.kind === 'added' ? '+' : line.kind === 'removed' ? '−' : ' '
        }}</span
        ><!-- highlight.js 对源码转义后生成语法标记。 --><!-- eslint-disable-next-line vue/no-v-html --><code
          v-html="highlight(line.text) || ' '"
        />
      </div>
    </div>
    <p v-if="diff.truncated">预览限制为前 2000 行；统计包含全部快照内容。</p>
  </section>
</template>
<style scoped>
.line-diff {
  min-width: 0;
  border: 1px solid var(--ui-border);
  border-radius: 7px;
  overflow: hidden;
  background: var(--ui-bg);
}
.line-diff header {
  display: flex;
  gap: 9px;
  align-items: center;
  padding: 8px 10px;
  font-size: 11px;
  border-bottom: 1px solid var(--ui-border);
}
.line-diff header small {
  margin-left: auto;
  color: var(--ui-subtle);
}
.added {
  color: var(--ui-success);
}
.removed {
  color: var(--ui-danger);
}
.line-diff p {
  margin: 0;
  padding: 8px;
  font-size: 10px;
  color: var(--ui-muted);
}
.diff-scroll {
  max-height: 440px;
  overflow: auto;
}
.diff-line {
  display: grid;
  grid-template-columns: 40px 40px 18px minmax(max-content, 1fr);
  min-width: max-content;
  line-height: 1.7;
  font-size: 11px;
  font-family: var(--font-mono, monospace);
}
.diff-line.added {
  background: rgba(var(--ui-success-rgb), 0.1);
}
.diff-line.removed {
  background: rgba(var(--ui-danger-rgb), 0.1);
}
.number {
  padding-right: 7px;
  text-align: right;
  color: var(--ui-subtle);
  user-select: none;
  border-right: 1px solid var(--ui-border);
}
.sign {
  text-align: center;
  user-select: none;
}
.diff-line code {
  padding: 0 10px 0 3px;
  white-space: pre;
  color: var(--ui-text);
}
</style>
