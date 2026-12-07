<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArchiveRestore, ArrowLeft, Folder, MessageSquare, Search } from '@lucide/vue'
import { useChatStore, type Conversation } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useConversationPreferencesStore } from '../../stores/conversationPreferences'

const chat = useChatStore()
const ui = useInterfaceStore()
const preferences = useConversationPreferencesStore()
const query = ref('')
const expandedProjectId = ref('')
const filter = computed(() => query.value.trim().toLocaleLowerCase())
const projectNames = computed(() => new Map(chat.folders.map(({ id, name }) => [id, name])))

function matches(name: string): boolean {
  return name.toLocaleLowerCase().includes(filter.value)
}

function projectName(item: Conversation): string {
  return (item.folderId && projectNames.value.get(item.folderId)) || '未分组'
}

const archived = computed(() =>
  chat.conversations.filter(
    (item) => preferences.has('archived', item.id) && matches(`${item.title} ${projectName(item)}`)
  )
)
const archivedProjects = computed(() =>
  chat.folders.filter((item) => preferences.has('archivedProjects', item.id) && matches(item.name))
)
const projectConversations = computed(() => {
  if (!expandedProjectId.value) return []
  return chat.conversations.filter((item) => item.folderId === expandedProjectId.value)
})

function open(id: string): void {
  ui.showPage('chat')
  chat.selectConversation(id)
}

function restoreConversation(item: Conversation): void {
  preferences.setPreference('archived', item.id, false)
  ui.notify(
    preferences.isConversationArchived(item) ? '会话归档已取消，项目仍在归档中' : '会话已恢复'
  )
}

function restoreProject(id: string): void {
  preferences.setPreference('archivedProjects', id, false)
  if (expandedProjectId.value === id) expandedProjectId.value = ''
  ui.notify('项目已恢复')
}
</script>

<template>
  <section class="archive" aria-label="已归档">
    <header data-window-drag>
      <button type="button" aria-label="返回会话" @click="ui.showPage('chat')">
        <ArrowLeft :size="17" />
      </button>
      <h1>已归档</h1>
    </header>
    <div class="archive-controls">
      <nav aria-label="归档分类">
        <button
          type="button"
          :aria-pressed="ui.archiveTab === 'conversations'"
          @click="ui.archiveTab = 'conversations'"
        >
          会话
        </button>
        <button
          type="button"
          :aria-pressed="ui.archiveTab === 'projects'"
          @click="ui.archiveTab = 'projects'"
        >
          项目
        </button>
      </nav>
      <label class="archive-search">
        <Search :size="15" aria-hidden="true" />
        <input
          v-model="query"
          type="search"
          aria-label="搜索归档"
          :placeholder="ui.archiveTab === 'projects' ? '搜索项目' : '按标题或项目搜索会话'"
        />
      </label>
    </div>
    <div class="archive-list">
      <template v-if="ui.archiveTab === 'conversations'">
        <p v-if="!archived.length">{{ filter ? '没有匹配的会话' : '暂无归档会话' }}</p>
        <article v-for="item in archived" :key="item.id">
          <div class="archive-row">
            <button type="button" class="archive-open" @click="open(item.id)">
              <MessageSquare :size="16" aria-hidden="true" />
              <span
                >{{ item.title }}<small>{{ projectName(item) }}</small></span
              >
            </button>
            <button
              type="button"
              :aria-label="`恢复会话：${item.title}`"
              @click="restoreConversation(item)"
            >
              <ArchiveRestore :size="16" aria-hidden="true" />恢复
            </button>
          </div>
        </article>
      </template>
      <template v-else>
        <p v-if="!archivedProjects.length">{{ filter ? '没有匹配的项目' : '暂无归档项目' }}</p>
        <article v-for="item in archivedProjects" :key="item.id">
          <div class="archive-row">
            <button
              type="button"
              class="archive-open"
              :aria-expanded="expandedProjectId === item.id"
              @click="expandedProjectId = expandedProjectId === item.id ? '' : item.id"
            >
              <Folder :size="16" aria-hidden="true" /><span>{{ item.name }}</span>
            </button>
            <button
              type="button"
              :aria-label="`恢复项目：${item.name}`"
              @click="restoreProject(item.id)"
            >
              <ArchiveRestore :size="16" aria-hidden="true" />恢复
            </button>
          </div>
          <div v-if="expandedProjectId === item.id" class="archive-nested">
            <p v-if="!projectConversations.length">此项目暂无会话</p>
            <button
              v-for="conversation in projectConversations"
              :key="conversation.id"
              type="button"
              class="archive-open"
              @click="open(conversation.id)"
            >
              <MessageSquare :size="15" aria-hidden="true" /><span>{{ conversation.title }}</span>
            </button>
          </div>
        </article>
      </template>
    </div>
  </section>
</template>

<style scoped>
.archive {
  display: grid;
  flex: 1;
  min-height: 0;
  grid-template-rows: auto auto minmax(0, 1fr);
}
.archive header,
.archive-row,
.archive button {
  display: flex;
  align-items: center;
  gap: 10px;
}
.archive header {
  min-height: var(--ui-header-height);
  padding: 0 16px;
  border-bottom: 1px solid var(--ui-border);
}
.archive h1 {
  font-size: 14px;
}
.archive-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--ui-border);
}
.archive-controls nav {
  display: flex;
  gap: 4px;
}
.archive-controls [aria-pressed='true'] {
  background: var(--ui-hover);
  font-weight: 600;
}
.archive-search {
  display: flex;
  width: min(100%, 270px);
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  color: var(--ui-muted);
}
.archive-search input {
  min-width: 0;
  width: 100%;
  color: var(--ui-text);
  background: transparent;
  border: none;
}
.archive-search:focus-within {
  border-color: var(--ui-accent);
}
.archive-list {
  overflow: auto;
  padding: 4px 16px;
}
.archive-list p {
  color: var(--ui-muted);
}
.archive article {
  padding: 6px;
  border-bottom: 1px solid var(--ui-border);
}
.archive button {
  padding: 6px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  text-align: left;
}
.archive button:hover {
  background: var(--ui-hover);
}
.archive button:focus-visible {
  outline: 1px solid var(--ui-accent);
  outline-offset: 2px;
}
.archive-open {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.archive-open small {
  display: block;
  color: var(--ui-muted);
}
.archive button svg {
  flex-shrink: 0;
}
.archive-row > :last-child {
  flex-shrink: 0;
}
.archive-nested {
  display: grid;
  margin: 2px 0 0 18px;
  padding-left: 8px;
  border-left: 1px solid var(--ui-border);
}
</style>
