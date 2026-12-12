import { defineAsyncComponent, defineComponent, h } from 'vue'

// 首次加载排版器或本地资源不可用时，正文仍可直接阅读和复制。
const PlainText = defineComponent({
  props: { content: { type: String, required: true } },
  setup(props) {
    return () => h('div', { class: 'markdown-body unformatted-message' }, props.content)
  }
})

export default defineAsyncComponent({
  loader: () =>
    import('./MarkdownRenderer.vue').then(
      (module) => module.default,
      () => PlainText
    ),
  delay: 0,
  loadingComponent: PlainText
})
