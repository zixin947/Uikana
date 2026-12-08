export interface IntegrationField {
  key: string
  label: string
  type?: 'text' | 'password' | 'textarea' | 'select' | 'checkbox'
  placeholder?: string
  options?: string[]
}
export interface IntegrationPageDefinition {
  id: string
  title: string
  description: string
  group: string
  tabs: string[]
  fields: IntegrationField[]
  empty: string
}

const identityFields: IntegrationField[] = [
  { key: 'name', label: '连接名称', placeholder: '为连接取一个名称' },
  { key: 'appId', label: '应用 ID', placeholder: '应用标识' },
  { key: 'secret', label: '应用密钥', type: 'password', placeholder: '仅用于本次表单预览' },
  { key: 'workspace', label: '默认工作区', placeholder: '选择接收任务的工作区' },
  {
    key: 'policy',
    label: '工具审批',
    type: 'select',
    options: ['每次询问', '按权限规则', '完全自动']
  }
]

export const integrationPages: IntegrationPageDefinition[] = [
  {
    id: 'archived',
    title: '已归档',
    group: '工作空间',
    description: '查看和恢复归档的项目任务。',
    tabs: ['归档任务', '归档项目'],
    fields: [{ key: 'query', label: '搜索归档内容' }],
    empty: '归档接口尚未接入'
  },
  {
    id: 'connections',
    title: '远程连接',
    group: '连接',
    description: '管理消息平台和工作台之间的任务连接。',
    tabs: ['连接列表', '默认策略'],
    fields: [
      {
        key: 'platform',
        label: '平台',
        type: 'select',
        options: ['飞书', '钉钉', 'Slack', '微信']
      },
      ...identityFields
    ],
    empty: '尚无已连接的平台'
  },
  ...['飞书', '钉钉', 'Slack', '微信'].map((title, index) => ({
    id: ['feishu', 'dingtalk', 'slack', 'wechat'][index],
    title,
    group: '连接',
    description: `通过${title}接收消息、创建会话和查看任务结果。`,
    tabs: ['连接配置', '会话映射', '事件记录'],
    fields: identityFields.map((field) => ({ ...field })),
    empty: `尚无${title}连接记录`
  })),
  {
    id: 'prompts',
    title: '提示词',
    group: 'AI 与工具',
    description: '组织常用提示词与可复用模板。',
    tabs: ['模板', '分类'],
    fields: [
      { key: 'name', label: '模板名称' },
      { key: 'category', label: '分类', type: 'select', options: ['通用', '编程', '写作', '分析'] },
      { key: 'content', label: '提示词内容', type: 'textarea' }
    ],
    empty: '尚无已保存的提示词模板'
  },
  {
    id: 'voice',
    title: '语音输入',
    group: '界面与交互',
    description: '设置语音识别方式和输入行为。',
    tabs: ['识别服务', '输入偏好'],
    fields: [
      { key: 'provider', label: '识别方式', type: 'select', options: ['在线识别', '本地模型'] },
      { key: 'language', label: '语言', type: 'select', options: ['自动识别', '中文', 'English'] },
      { key: 'key', label: '服务密钥', type: 'password' },
      { key: 'punctuation', label: '自动添加标点', type: 'checkbox' }
    ],
    empty: '语音识别服务尚未接入'
  },
  {
    id: 'vision',
    title: '图像理解',
    group: 'AI 与工具',
    description: '为图像任务配置视觉模型和转发方式。',
    tabs: ['模型配置', '使用记录'],
    fields: [
      { key: 'model', label: '视觉模型' },
      { key: 'url', label: '服务地址' },
      { key: 'key', label: 'API Key', type: 'password' }
    ],
    empty: '视觉转发服务尚未接入'
  },
  {
    id: 'storage',
    title: '存储与迁移',
    group: '系统',
    description: '查看数据位置、管理备份和导入。',
    tabs: ['存储位置', '导入与导出', '数据迁移'],
    fields: [
      { key: 'target', label: '目标位置', placeholder: '本地数据目录' },
      { key: 'source', label: '导入来源', type: 'select', options: ['本地备份', '其他应用导出'] }
    ],
    empty: '数据管理接口尚未接入'
  },
  {
    id: 'api',
    title: '开放 API',
    group: '连接',
    description: '管理外部程序访问工作台的配置。',
    tabs: ['服务配置', '访问令牌', '请求记录'],
    fields: [
      { key: 'port', label: '监听端口', placeholder: '本地服务端口' },
      { key: 'scope', label: '允许范围', type: 'select', options: ['仅本机', '指定来源'] }
    ],
    empty: '外部访问接口尚未接入'
  },
  {
    id: 'account',
    title: '账户与订阅',
    group: '系统',
    description: '查看账户、权益与订阅信息。',
    tabs: ['账户', '订阅', '账单'],
    fields: [{ key: 'email', label: '账户邮箱', placeholder: 'name@example.com' }],
    empty: '账户服务尚未接入'
  }
]

export function integrationPage(id: string): IntegrationPageDefinition | undefined {
  return integrationPages.find((page) => page.id === id)
}

const hiddenIntegrationIds = new Set([
  'archived',
  'voice',
  'vision',
  'storage',
  'prompts',
  'connections',
  'feishu',
  'dingtalk',
  'slack',
  'wechat',
  'api',
  'account'
])

export const visibleIntegrationPages = integrationPages.filter(
  (page) => !hiddenIntegrationIds.has(page.id)
)
