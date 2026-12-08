import type MarkdownIt from 'markdown-it'

// 消息来自用户或模型，链接规则集中在这里，供渲染器和测试共用。
export function applyLinkRules(renderer: MarkdownIt): void {
  // README.md、logger.info 这类写法会被当成域名，只自动识别带协议的完整网址。
  renderer.linkify.set({ fuzzyLink: false })

  // 只允许生成可交给系统浏览器的网页链接。
  renderer.validateLink = (url) => {
    try {
      const protocol = new URL(url).protocol

      return protocol === 'https:' || protocol === 'http:'
    } catch {
      return false
    }
  }
}
