<script setup lang="ts">
import { ImageOff, LoaderCircle, Maximize2, Minus, Plus } from '@lucide/vue'
import { ref, watch } from 'vue'

const props = defineProps<{
  path: string
  sourceUrl: string
  loading: boolean
  error: string
}>()
const scale = ref(1)
const fit = ref(true)

watch(
  () => props.path,
  () => {
    scale.value = 1
    fit.value = true
  }
)

function zoom(delta: number): void {
  fit.value = false
  scale.value = Math.min(4, Math.max(0.25, Number((scale.value + delta).toFixed(2))))
}

function resetZoom(): void {
  fit.value = false
  scale.value = 1
}
</script>

<template>
  <section class="media-preview">
    <div class="media-toolbar">
      <button type="button" title="缩小" @click="zoom(-0.25)"><Minus :size="15" /></button>
      <span>{{ Math.round(scale * 100) }}%</span>
      <button type="button" title="放大" @click="zoom(0.25)"><Plus :size="15" /></button>
      <button type="button" title="适应窗口" @click="fit = true"><Maximize2 :size="15" /></button>
      <button type="button" title="原始比例" @click="resetZoom">100%</button>
    </div>
    <div v-if="loading" class="media-state">
      <LoaderCircle class="spin" :size="24" />正在加载图片
    </div>
    <div v-else-if="error" class="media-state danger"><ImageOff :size="24" />{{ error }}</div>
    <div v-else class="image-stage">
      <img
        v-if="sourceUrl"
        :src="sourceUrl"
        :alt="path"
        :class="{ fit }"
        :style="fit ? undefined : { width: `${scale * 100}%` }"
        draggable="false"
      />
    </div>
  </section>
</template>

<style scoped>
.media-preview {
  display: grid;
  min-height: 0;
  height: 100%;
  grid-template-rows: auto minmax(0, 1fr);
  background: #0f1116;
}
.media-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 10px;
  border-bottom: 1px solid rgba(187, 153, 85, 0.12);
  color: #aaa49a;
  font-size: 12px;
}
.media-toolbar button {
  display: grid;
  min-width: 28px;
  height: 28px;
  padding: 0 7px;
  border: 1px solid rgba(187, 153, 85, 0.16);
  border-radius: 6px;
  background: #191b21;
  color: #d8d2c7;
  place-items: center;
}
.image-stage {
  display: grid;
  min-height: 0;
  overflow: auto;
  padding: 18px;
  place-items: center;
}
.image-stage img {
  display: block;
  max-width: none;
  height: auto;
  box-shadow: 0 12px 36px rgba(0, 0, 0, 0.28);
}
.image-stage img.fit {
  max-width: 100%;
  max-height: 100%;
  width: auto;
  height: auto;
}
.media-state {
  display: grid;
  align-content: center;
  justify-items: center;
  gap: 10px;
  color: #a9a399;
}
.media-state.danger {
  color: #db8f83;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
