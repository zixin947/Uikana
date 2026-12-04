<script setup lang="ts">
import { AlertTriangle, Clock, LoaderCircle, Play, RefreshCcw } from '@lucide/vue'
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { useServicesStore } from '../../stores/services'
import { agentLoopErrorMessage, agentLoopStatusLabel } from '../../stores/agentLoop'
import {
  canResumeClarification,
  clarificationTicket,
  inputStateLabels
} from '../../stores/agentHarness'

const emit = defineEmits<{ showChanges: [] }>()
const chatStore = useChatStore()
const servicesStore = useServicesStore()
const { activeAgentRuns, agentRunsError, isLoadingAgentRuns, isGenerating, resumingRunIds } =
  storeToRefs(chatStore)
const { canLoadBusinessData, canUseAi } = storeToRefs(servicesStore)
const runs = computed(() =>
  activeAgentRuns.value.filter(
    (run) =>
      run.parentRunId ||
      run.loop ||
      run.inputs?.length ||
      ['running', 'waiting_host', 'waiting_approval'].includes(run.status)
  )
)
</script>

<template>
  <section
    v-if="runs.length || agentRunsError || isLoadingAgentRuns"
    class="loop-status"
    aria-label="Agent 执行状态"
  >
    <header>
      <strong>本轮执行状态</strong>
      <button
        type="button"
        aria-label="刷新 Agent 运行状态"
        title="刷新 Agent 运行状态"
        :disabled="!canLoadBusinessData || isLoadingAgentRuns"
        @click="chatStore.loadAgentRuns()"
      >
        <LoaderCircle v-if="isLoadingAgentRuns" class="spin" :size="15" />
        <RefreshCcw v-else :size="15" />
      </button>
    </header>
    <p v-if="agentRunsError" class="error" role="alert">{{ agentRunsError }}</p>
    <div
      v-for="run in runs"
      :key="run.id"
      class="loop-run"
      :class="{ failed: run.status === 'failed' }"
    >
      <div class="status-line" role="status">
        <AlertTriangle v-if="run.status === 'failed' || run.status === 'interrupted'" :size="15" />
        <Clock v-else :size="15" />
        <strong>{{
          run.error === 'agent_protocol_invalid'
            ? '执行状态异常，请刷新'
            : run.cancelRequested
              ? '已请求停止，等待状态确认'
              : run.status === 'cancelled'
                ? '已取消'
                : run.loop
                  ? agentLoopStatusLabel(run.loop)
                  : run.status === 'waiting_approval'
                    ? '等待审批'
                    : run.status === 'waiting_host'
                      ? '等待宿主处理'
                      : '运行记录'
        }}</strong>
        <span v-if="run.parentRunId">
          {{ run.subtaskWritable ? '隔离编辑子任务' : '只读子任务' }}
          {{ run.subtaskProfile ? ` · ${run.subtaskProfile}` : '' }}
        </span>
        <span v-if="run.teamProjectTitle">{{ run.teamProjectTitle }}</span>
        <span v-if="run.loop"
          >用时 {{ Math.round((run.loop.activeMs + run.loop.waitMs) / 1000) }} 秒 ·
          {{ run.loop.workSteps }} 步</span
        >
      </div>
      <p v-if="run.loop?.code">
        {{ agentLoopErrorMessage(run.loop.code) || '执行状态已变化，请检查已完成的进度后继续。' }}
      </p>
      <p v-if="run.projectChecks?.length">
        项目验收 · {{ run.projectChecks.filter((status) => status === 'passed').length }} /
        {{ run.projectChecks.length }} 项通过
      </p>
      <p v-if="run.cancelRequested">
        已停止本轮继续生成。后台任务是否停止请在 Terminal 中确认，可刷新运行状态对账。
      </p>
      <p v-else-if="run.loop?.phase === 'waiting_job'">
        正在等待关联任务的真实结果，输出会继续更新。后台任务启动不代表任务验收通过。
      </p>
      <p v-else-if="run.loop?.phase === 'waiting_input' && !clarificationTicket(run)">
        请先处理关联的文件修改或人工验收，再继续原任务。
      </p>
      <p v-else-if="run.loop?.phase === 'waiting_host'">
        宿主事务尚未完成；可刷新状态，确认处理结束后继续。
      </p>
      <p v-else-if="run.loop?.phase === 'waiting_approval'">
        请在审批窗口中允许或拒绝，决定后继续同一任务。
      </p>
      <div class="actions">
        <button
          v-if="run.teamSessionId && run.status === 'completed'"
          type="button"
          :disabled="!canUseAi || isGenerating"
          @click="chatStore.setRunChoice('teamSession', run)"
        >
          续接子会话
        </button>
        <button v-if="run.loop?.pendingChangeIds.length" type="button" @click="emit('showChanges')">
          查看文件决定
        </button>
        <button
          v-if="
            !run.parentRunId &&
            run.status === 'waiting_host' &&
            (!clarificationTicket(run) || canResumeClarification(run))
          "
          type="button"
          :disabled="!canUseAi || isGenerating || resumingRunIds.includes(run.id)"
          @click="chatStore.resumeAgentRun(run.id)"
        >
          <LoaderCircle v-if="resumingRunIds.includes(run.id)" class="spin" :size="14" />
          <Play v-else :size="14" />继续原任务
        </button>
        <button
          v-if="
            (run.parentRunId || !isGenerating) &&
            ['running', 'waiting_host', 'waiting_approval'].includes(run.status)
          "
          type="button"
          :disabled="chatStore.cancellingRuns.includes(run.id)"
          @click="chatStore.cancelAgentRun(run.id)"
        >
          {{ run.parentRunId ? '取消子任务' : '取消本轮' }}
        </button>
        <button
          type="button"
          :disabled="!canLoadBusinessData || isLoadingAgentRuns"
          @click="chatStore.refreshAgentRun(run.id)"
        >
          <RefreshCcw :size="14" />刷新状态
        </button>
      </div>
      <p
        v-for="receipt in run.inputs?.filter(
          (r) => !chatStore.activeMessages.some((m) => m.id === r.messageId)
        )"
        :key="receipt.inputId"
      >
        第 {{ receipt.sequence }} 条补充 · {{ inputStateLabels[receipt.state] }}
        <template v-if="!run.parentRunId"> · 原文未读回，可刷新状态</template>
      </p>
    </div>
  </section>
</template>

<style scoped>
.loop-status {
  display: grid;
  min-width: 0;
  gap: 8px;
  border-bottom: 1px solid var(--ui-subtle);
  padding: 4px 0 12px;
}
.loop-status header,
.status-line,
.actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.loop-status header {
  justify-content: space-between;
}
.loop-status strong {
  color: var(--ui-text);
  font-size: 12px;
}
.loop-status button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 28px;
  border: 1px solid var(--ui-subtle);
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  padding: 4px 8px;
  cursor: pointer;
  font-size: 11px;
}
.loop-status button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.loop-run {
  display: grid;
  min-width: 0;
  gap: 7px;
  padding: 6px 0;
}
.status-line {
  color: var(--ui-text);
}
.status-line span,
.loop-run p,
.error {
  margin: 0;
  color: var(--ui-muted);
  font-size: 11px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.failed strong,
.error {
  color: var(--ui-danger);
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.loop-status {
  gap: 4px;
  border: 0;
  padding: 0 0 10px;
  font-size: 12px;
  color: var(--ui-muted);
}
.loop-status header strong {
  font-size: 11px;
  color: var(--ui-subtle);
  font-weight: 400;
}
.loop-run {
  border: 0;
  padding: 5px 0;
  background: transparent;
}
.status-line strong {
  font-weight: 400;
  color: var(--ui-muted);
}
</style>
