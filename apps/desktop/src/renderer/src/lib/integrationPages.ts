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
    id: 'chat-mode',
    title: 'Chat 对话',
    group: 'AI 与工具',
    description: '面向问答和内容创作的独立对话空间。',
    tabs: ['对话', '对话选项'],
    fields: [
      { key: 'model', label: '模型', type: 'select', options: ['跟随模型设置'] },
      { key: 'context', label: '上下文策略', type: 'select', options: ['最近对话', '完整历史'] }
    ],
    empty: '独立 Chat 模式等待后端接入。当前可使用 Agent 会话进行交流。'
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
    id: 'automations',
    title: '自动化',
    group: '工作空间',
    description: '为重复工作设置触发时间、任务内容与工作区。',
    tabs: ['任务', '运行记录'],
    fields: [
      { key: 'name', label: '任务名称' },
      { key: 'schedule', label: '触发方式', type: 'select', options: ['每天', '每周', '指定时间'] },
      { key: 'time', label: '执行时间', placeholder: '09:00' },
      { key: 'prompt', label: '任务内容', type: 'textarea' },
      { key: 'workspace', label: '工作区' }
    ],
    empty: '尚无已启用的自动化任务'
  },
  {
    id: 'calendar',
    title: '日历与计划',
    group: '工作空间',
    description: '在时间视图中组织计划与提醒。',
    tabs: ['日历', '任务列表', '同步设置'],
    fields: [
      { key: 'title', label: '事件名称' },
      { key: 'start', label: '开始时间', placeholder: 'YYYY-MM-DD HH:mm' },
      {
        key: 'reminder',
        label: '提醒',
        type: 'select',
        options: ['开始时', '提前 10 分钟', '提前 1 小时']
      }
    ],
    empty: '尚无已同步的计划'
  },
  {
    id: 'vault',
    title: '笔记空间',
    group: '工作空间',
    description: '浏览笔记库、组织文档并建立关联。',
    tabs: ['笔记库', '同步与索引'],
    fields: [
      { key: 'name', label: '笔记库名称' },
      { key: 'path', label: '本地目录', placeholder: '笔记库的绝对路径' },
      { key: 'format', label: '文件格式', type: 'select', options: ['Markdown', 'Obsidian Vault'] }
    ],
    empty: '尚未接入笔记库'
  },
  {
    id: 'browser',
    title: '浏览器',
    group: '工作空间',
    description: '为网页任务保留独立浏览空间。',
    tabs: ['网页', '历史与权限'],
    fields: [
      { key: 'url', label: '页面地址', placeholder: 'https://example.com' },
      { key: 'profile', label: '浏览环境', type: 'select', options: ['独立环境', '指定配置'] }
    ],
    empty: '浏览器宿主尚未接入'
  },
  {
    id: 'git',
    title: '版本控制',
    group: '工作空间',
    description: '查看工作区状态、分支与提交记录。',
    tabs: ['工作区改动', '提交历史', '分支'],
    fields: [
      { key: 'repository', label: '仓库目录' },
      { key: 'message', label: '提交说明', type: 'textarea' }
    ],
    empty: 'Git 状态接口尚未接入'
  },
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
    id: 'channels',
    title: '模型渠道',
    group: 'AI 与工具',
    description: '组织多个模型供应商与调用渠道。',
    tabs: ['渠道列表', '路由规则'],
    fields: [
      { key: 'name', label: '渠道名称' },
      {
        key: 'protocol',
        label: '协议',
        type: 'select',
        options: ['OpenAI 兼容', 'Anthropic', 'Gemini']
      },
      { key: 'url', label: '服务地址' },
      { key: 'key', label: 'API Key', type: 'password' }
    ],
    empty: '多渠道管理尚未接入，当前模型配置可在“模型设置”中使用。'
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
    id: 'proxy',
    title: '代理设置',
    group: '系统',
    description: '配置模型和扩展的网络访问方式。',
    tabs: ['网络代理', '连接检查'],
    fields: [
      { key: 'mode', label: '代理模式', type: 'select', options: ['系统代理', '直连', '手动设置'] },
      { key: 'address', label: '代理地址', placeholder: 'http://127.0.0.1:7890' },
      { key: 'bypass', label: '绕过地址', type: 'textarea' }
    ],
    empty: '代理配置接口尚未接入'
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
    id: 'usage',
    title: '用量记录',
    group: 'AI 与工具',
    description: '查看各会话和模型的调用统计。',
    tabs: ['概览', '调用明细'],
    fields: [
      {
        key: 'range',
        label: '时间范围',
        type: 'select',
        options: ['最近 7 天', '最近 30 天', '全部时间']
      }
    ],
    empty: '尚无可查询的汇总用量数据'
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
  },
  {
    id: 'terminal-input',
    title: '交互式终端',
    group: '工作空间',
    description: '配置交互式命令会话。',
    tabs: ['终端配置', '会话'],
    fields: [
      { key: 'shell', label: 'Shell', type: 'select', options: ['系统默认', 'zsh', 'bash'] },
      { key: 'cwd', label: '工作目录' }
    ],
    empty: '交互式 PTY 尚未接入，已有命令任务可在终端任务面板查看。'
  }
]

export function integrationPage(id: string): IntegrationPageDefinition | undefined {
  return integrationPages.find((page) => page.id === id)
}
