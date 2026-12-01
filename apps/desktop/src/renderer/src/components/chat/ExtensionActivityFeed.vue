<script setup lang="ts">
import { AlertTriangle, CheckCircle2, LoaderCircle, Plug, Sparkles } from '@lucide/vue'
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { useExtensionsStore } from '../../stores/extensions'

const chatStore = useChatStore()
const extensionsStore = useExtensionsStore()
const { activeConversationId } = storeToRefs(chatStore)
const { activitiesByConversation } = storeToRefs(extensionsStore)
const activities = computed(() => activitiesByConversation.value[activeConversationId.value] ?? [])
</script>

<template>
  <section v-if="activities.length" class="extension-activities" aria-label="Agent 扩展活动">
    <header>
      <Sparkles :size="15" />
      <strong>Agent 扩展</strong>
      <span>{{ activities.length }}</span>
    </header>
    <div class="activity-list">
      <article
        v-for="activity in activities"
        :key="activity.id"
        :class="`status-${activity.status}`"
      >
        <Sparkles
          v-if="activity.kind === 'skill' || activity.kind === 'extension_install'"
          :size="15"
        />
        <Plug v-else :size="15" />
        <div>
          <strong :title="activity.name">{{ activity.name }}</strong>
          <p>{{ activity.detail }}</p>
        </div>
        <LoaderCircle v-if="activity.status === 'running'" class="spinning" :size="14" />
        <CheckCircle2 v-else-if="activity.status === 'completed'" :size="14" />
        <AlertTriangle v-else :size="14" />
      </article>
    </div>
  </section>
</template>

<style scoped>
.extension-activities {
  display: grid;
  gap: 8px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.12);
  padding: 12px clamp(18px, 4vw, 52px);
}

.extension-activities > header {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--ui-accent);
  font-size: 12px;
}

.extension-activities > header span {
  margin-left: auto;
  color: var(--ui-subtle);
  font-size: 10px;
}

.activity-list {
  display: grid;
  gap: 5px;
}

.activity-list article {
  display: grid;
  min-width: 0;
  grid-template-columns: 18px minmax(0, 1fr) 16px;
  align-items: center;
  gap: 8px;
  border-left: 2px solid rgba(var(--ui-accent-rgb), 0.38);
  background: rgba(var(--ui-accent-rgb), 0.045);
  padding: 7px 9px;
}

.activity-list article.status-failed,
.activity-list article.status-degraded {
  border-left-color: rgba(var(--ui-danger-rgb), 0.72);
}

.activity-list article > svg {
  color: var(--ui-accent);
}

.activity-list article.status-failed > svg,
.activity-list article.status-degraded > svg {
  color: var(--ui-accent);
}

.activity-list article div {
  min-width: 0;
}

.activity-list strong,
.activity-list p {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.activity-list strong {
  display: block;
  color: var(--ui-text);
  font-size: 11px;
}

.activity-list p {
  margin: 2px 0 0;
  color: var(--ui-subtle);
  font-size: 10px;
}

.spinning {
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
