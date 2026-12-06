# Obsidian 笔记空间

打开「笔记与文档」，在「Vault 设置」选择已发现的 Obsidian Vault 或手动选目录。左侧和聊天右侧的 Vault 标签使用同一编辑器。新笔记默认落在 Inbox，删除后移至库内 .trash。保存执行原子替换并校验原版本，外部编辑冲突时保留当前草稿。

笔记库存放原始 Markdown，实时视图支持双链、Properties 和本地图片。焦点只随当前聊天右侧面板发送库内位置。Kernel 按需用原生工具读取正文，成功读取的笔记显示在回复下方。

## Agent 权限

核对的 参考应用 版本为 86d9dfb5。allowAgentWrites 在 Vault 配置中读写，Agent 编排按 Obsidian 启用状态分配附加目录，提示词也按启用状态加入。Uikana 保存该字段，沿用会话的权限模式与规则控制写入。

宿主只向 ACP 传入用户显式选中的活动 Vault。工作区与 Vault 重叠时保持原工作目录。源码版 Kernel 使用 --workspace-only --workspace-attachments，仅合并项目根和当前附加根，保留原有 Bash 网络限制。文件读写、搜索与执行继续受计划模式及会话禁止规则约束。

Vault Agent 能力使用仓库源码构建的 Kernel。官方备用 CLI 可继续用于普通聊天。

## 契约

| 接口 | 用途 |
| --- | --- |
| GET /api/v1/vault/config · PUT /api/v1/vault/config | 读取及更新启用、显示名称、收件箱和允许写入偏好 |
| GET /api/v1/vault/{vaultId}/tree | 列出相对目录下的可见笔记和目录 |
| GET /api/v1/vault/{vaultId}/notes · POST /api/v1/vault/{vaultId}/notes · PUT /api/v1/vault/{vaultId}/notes | 读取、创建及按版本保存 |
| POST /api/v1/vault/{vaultId}/directories · POST /api/v1/vault/{vaultId}/rename · DELETE /api/v1/vault/{vaultId}/entries | 创建目录、重命名笔记及移至回收站 |
| GET /api/v1/vault/{vaultId}/resolve-link | 解析双链目标 |
| GET /api/v1/vault/{vaultId}/media · POST /api/v1/vault/{vaultId}/media | 获取及保存库内图片 |
| POST /internal/v1/vault/register · POST /internal/v1/vault/access | Electron 主进程登记根目录、签发短时访问凭据 |

window.api.vault 的 discover、selectCandidate、selectDirectory、getAccess 对应 vault:discover、vault:select-candidate、vault:select-directory、vault:get-access。公开 Vault 接口返回 vaultId 与相对路径，持久配置位于 store/v1/vault。

聊天请求新增可选 vaultFocus 与 assistantMessageId。SSE 保留既有事件类型，在 message 事件内增加 vault_attribution。历史消息新增可选 vaultAttributions。
