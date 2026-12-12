import type MarkdownIt from 'markdown-it'

export function alignOpeningPunctuation(markdown: MarkdownIt): void {
  const render = markdown.renderer.rules.paragraph_open
  markdown.renderer.rules.paragraph_open = (tokens, index, options, env, self) => {
    const first = tokens[index + 1]?.children?.[0]
    if (first?.type === 'text' && /^[“‘《〈「『【（]/u.test(first.content)) {
      tokens[index].attrJoin('class', 'leading-punctuation')
    }
    return render
      ? render(tokens, index, options, env, self)
      : self.renderToken(tokens, index, options)
  }
}
