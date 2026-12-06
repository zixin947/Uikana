export const permissionModes = {
  auto: {
    label: '完全自动',
    description: '自动执行常规工具操作，遵守禁止规则、工作区边界和敏感操作确认。'
  },
  plan: {
    label: '计划模式',
    description: '只读分析并制定计划，确认后进入完全自动执行。'
  }
} as const
