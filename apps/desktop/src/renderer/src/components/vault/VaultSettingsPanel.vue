<script setup lang="ts">
import { FolderOpen, RefreshCw } from '@lucide/vue'
import { onMounted, reactive, ref, watch } from 'vue'
import type { VaultSettings } from '../../../../preload/vaultTypes'
import { useVaultStore } from '../../stores/vault'

const vault = useVaultStore()
const busy = ref(false)
const form = reactive<VaultSettings>({
  vaultId: '',
  displayName: '',
  inboxPath: '',
  enabled: false,
  allowAgentWrites: false
})

watch(
  () => vault.summary,
  (value) => {
    if (!value) return
    const { vaultId, displayName, inboxPath, enabled, allowAgentWrites } = value
    Object.assign(form, { vaultId, displayName, inboxPath, enabled, allowAgentWrites })
  },
  { immediate: true }
)

onMounted(() => {
  void vault.loadConfig()
  void vault.discover()
})

async function choose(candidateId?: string): Promise<void> {
  busy.value = true
  try {
    await vault.selectCandidate(candidateId)
  } finally {
    busy.value = false
  }
}

async function submit(): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    await vault.updateSettings({ ...form })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="vault-settings" aria-label="Obsidian 笔记库设置">
    <h2>Obsidian 笔记库</h2>
    <section class="vault-settings-group">
      <header>
        <h3>已发现的笔记库</h3>
        <button
          type="button"
          aria-label="刷新笔记库候选"
          :disabled="vault.discovering"
          @click="vault.discover()"
        >
          <RefreshCw :size="14" />
        </button>
      </header>
      <p v-if="vault.discovering" role="status">正在查找笔记库…</p>
      <p v-else-if="!vault.candidates.length">可手动选择已有的 Obsidian 或 Markdown 目录。</p>
      <button
        v-for="candidate in vault.candidates"
        :key="candidate.candidateId"
        type="button"
        class="vault-candidate"
        :disabled="busy"
        @click="choose(candidate.candidateId)"
      >
        <FolderOpen :size="16" />
        {{ candidate.displayName }}
        <small>{{ candidate.isObsidianVault ? 'Obsidian' : 'Markdown' }}</small>
      </button>
      <button type="button" :disabled="busy" @click="choose()">
        <FolderOpen :size="14" />手动选择目录
      </button>
    </section>
    <form v-if="vault.summary" class="vault-settings-group" @submit.prevent="submit">
      <header>
        <h3>{{ vault.summary.displayName }}</h3>
      </header>
      <label><input v-model="form.enabled" type="checkbox" />启用 Obsidian 笔记库</label>
      <label>显示名称<input v-model="form.displayName" required maxlength="160" /></label>
      <label
        >收件箱<input v-model="form.inboxPath" placeholder="库内目录，留空使用库根目录"
      /></label>
      <label><input v-model="form.allowAgentWrites" type="checkbox" />允许 Agent 写入</label>
      <p>此选项随笔记库保存。启用 Obsidian 后，目录访问由当前会话的权限模式和规则控制。</p>
      <button type="submit" :disabled="busy">保存笔记库设置</button>
    </form>
    <p v-if="vault.error" class="vault-settings-error" role="alert">{{ vault.error }}</p>
  </section>
</template>

<style scoped>
.vault-settings {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 20px;
  color: var(--ui-text);
}
.vault-settings h2,
.vault-settings h3,
.vault-settings p {
  margin: 0;
}
.vault-settings h2 {
  font-size: 18px;
}
.vault-settings h3 {
  font-size: 14px;
}
.vault-settings header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.vault-settings-group {
  display: grid;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--ui-border);
  border-radius: 9px;
}
.vault-settings p,
.vault-settings small {
  font-size: 12px;
  opacity: 0.78;
}
.vault-settings label {
  display: flex;
  align-items: center;
  gap: 9px;
  flex-wrap: wrap;
  font-size: 13px;
}
.vault-settings label input:not([type='checkbox']) {
  flex: 1;
  min-width: 140px;
}
.vault-settings input:not([type='checkbox']),
.vault-settings button {
  min-height: 30px;
  background: var(--ui-hover);
  color: inherit;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  padding: 5px 9px;
}
.vault-settings button {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  justify-self: start;
  cursor: pointer;
}
.vault-settings button:disabled {
  opacity: 0.5;
  cursor: default;
}
.vault-settings .vault-candidate {
  width: 100%;
  text-align: left;
}
.vault-candidate small {
  margin-inline-start: auto;
}
.vault-settings .vault-settings-error {
  color: var(--ui-danger);
}
</style>
