<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ImageOff } from '@lucide/vue'

const props = defineProps<{ conversationId: string; id: string; name: string }>()
const source = computed(
  () =>
    `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(props.conversationId)}/images/${encodeURIComponent(props.id)}`
)
const failed = ref(false)
watch(source, () => (failed.value = false))
</script>

<template>
  <span v-if="failed" class="unavailable" :title="name"><ImageOff :size="15" />图片不可用</span>
  <img v-else :src="source" :alt="name" loading="lazy" decoding="async" @error="failed = true" />
</template>

<style scoped>
img {
  display: block;
  max-width: 100%;
  object-fit: contain;
}
.unavailable {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--ui-muted);
}
</style>
