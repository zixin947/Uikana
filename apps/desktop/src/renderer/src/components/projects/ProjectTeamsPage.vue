<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { GitBranch, Plus } from '@lucide/vue'
import ProjectWorktreeRemove from './ProjectWorktreeRemove.vue'
import ProjectWorktreeReview from './ProjectWorktreeReview.vue'
import { teamApi, type ProjectOption, type ProjectTeam } from '../../lib/projectTeams'
import { useChildSessionsStore } from '../../stores/childSessions'

const sessions = useChildSessionsStore()
const projects = ref<ProjectOption[]>([])
const teams = ref<ProjectTeam[]>([])
const selected = ref('')
const folders = ref<string[]>([])
const title = ref('')
const prompt = ref('')
const busy = ref(false)
const error = ref('')
const edit = ref(false)
const active = computed(() => teams.value.find((team) => team.id === selected.value))

onMounted(async () => {
  try {
    ;[projects.value, teams.value] = await Promise.all([teamApi.projects(), teamApi.list()])
    selected.value = teams.value[0]?.id ?? ''
    edit.value = !selected.value
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '未能读取项目团队。'
  }
})
async function create(): Promise<void> {
  if (busy.value || !title.value.trim() || !folders.value.length) return
  busy.value = true
  error.value = ''
  try {
    const instruction = prompt.value.trim()
    const created = await teamApi.create(title.value.trim(), folders.value)
    selected.value = created.id
    teams.value = [created, ...teams.value]
    title.value = ''
    folders.value = []
    prompt.value = ''
    edit.value = false
    if (instruction) {
      await Promise.all(
        created.worktrees.flatMap((task) => {
          if (task.state !== 'ready' || !task.conversationId) return []
          sessions.thread(task.conversationId).draft = instruction
          return [sessions.send({ id: task.conversationId })]
        })
      )
    }
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '未能创建任务工作树。'
  } finally {
    busy.value = false
  }
}

function removed(id: string): void {
  teams.value = teams.value
    .map((team) => ({ ...team, worktrees: team.worktrees.filter((task) => task.id !== id) }))
    .filter((team) => team.worktrees.length)
  if (!active.value) selected.value = teams.value[0]?.id ?? ''
  if (!selected.value) edit.value = true
}

async function resolve(id: string | null, approved: boolean): Promise<void> {
  if (!id) return
  try {
    await sessions.resolve(id, approved)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '操作确认失败。'
  }
}
</script>
<template>
  <section class="project-teams">
    <header data-window-drag>
      <GitBranch :size="16" />
      <h1>项目团队</h1>
      <button type="button" :disabled="busy" @click="edit = !edit"><Plus :size="14" />新建</button>
    </header>
    <div class="team-content">
      <p v-if="error" class="team-error" role="alert">{{ error }}</p>
      <form v-if="edit" class="team-create" @submit.prevent="create">
        <label>任务名称<input v-model="title" required maxlength="100" /></label>
        <fieldset>
          <legend>选择已授权的本地项目</legend>
          <p v-if="!projects.length">请先把 Git 项目加入侧栏。</p>
          <label v-for="project in projects" :key="project.id"
            ><input
              v-model="folders"
              type="checkbox"
              :value="project.id"
              :disabled="folders.length >= 4 && !folders.includes(project.id)"
            />{{ project.name }}</label
          >
        </fieldset>
        <label
          >任务指令（可选）<textarea
            v-model="prompt"
            rows="3"
            maxlength="32000"
            placeholder="为选中的每个项目启动 Agent 任务"
          />
        </label>
        <button type="submit" :disabled="busy || !folders.length || !title.trim()">
          {{ prompt.trim() ? '创建工作树并运行' : '创建任务工作树' }}
        </button>
      </form>
      <label v-if="teams.length" class="team-select"
        >团队<select v-model="selected">
          <option v-for="team in teams" :key="team.id" :value="team.id">{{ team.title }}</option>
        </select></label
      >
      <template v-if="active">
        <article v-for="task in active.worktrees" :key="task.id">
          <div v-if="task.state === 'ready' || task.state === 'merged'" class="team-worktree">
            <p
              v-if="task.conversationId && sessions.turns[task.conversationId]?.running"
              role="status"
            >
              {{ task.project }} · Agent 运行中
            </p>
            <p
              v-else-if="task.conversationId && sessions.turns[task.conversationId]?.error"
              role="alert"
            >
              {{ sessions.turns[task.conversationId].error }}
            </p>
            <div
              v-if="task.conversationId && sessions.turns[task.conversationId]?.approval"
              class="team-approval"
              role="group"
              aria-label="工具审批"
            >
              <p>{{ sessions.turns[task.conversationId].approval?.subject }}</p>
              <button type="button" @click="resolve(task.conversationId, false)">拒绝</button>
              <button type="button" @click="resolve(task.conversationId, true)">
                {{
                  sessions.turns[task.conversationId].approval?.tool === 'install_extension'
                    ? '确认安装'
                    : '允许一次'
                }}
              </button>
            </div>
            <ProjectWorktreeReview :task="task" />
          </div>
          <p v-else>{{ task.project }} · {{ task.error ?? '创建中' }}</p>
          <ProjectWorktreeRemove
            v-if="task.state !== 'preparing'"
            :task="task"
            :disabled="Boolean(task.conversationId && sessions.turns[task.conversationId]?.running)"
            @removed="removed"
          />
        </article>
      </template>
    </div>
  </section>
</template>
<style scoped>
.project-teams {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
header {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: var(--ui-header-height);
  border-bottom: 1px solid var(--ui-border);
  padding: 0 14px 0
    calc(14px + var(--window-content-leading-inset, var(--window-leading-inset, 0px)));
}
h1 {
  font-size: 14px;
  margin: 0;
  flex: 1;
}
.team-content {
  display: grid;
  gap: 10px;
  overflow: auto;
  padding: 14px;
  font-size: 13px;
}
.team-error {
  color: var(--ui-danger);
}
.team-create,
.team-select,
.team-worktree {
  display: grid;
  gap: 8px;
}
article {
  display: grid;
  gap: 8px;
}
.team-approval {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
}
.team-approval p {
  flex-basis: 100%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.team-create {
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  padding: 11px;
}
.team-create > label {
  display: grid;
  gap: 4px;
}
fieldset {
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}
fieldset label,
button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
input:not([type='checkbox']),
button,
textarea,
select {
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  font: inherit;
  color: var(--ui-text);
  background: var(--ui-surface);
  padding: 6px 8px;
}
button {
  width: fit-content;
  cursor: pointer;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
p {
  margin: 0;
}
</style>
