<script setup lang="ts">
import { computed } from 'vue'
import { fileIconUrl } from '../../lib/fileIcons'
import { useInterfaceStore } from '../../stores/interface'

// 文件或文件夹图标，按名称与扩展名匹配 Material Icon Theme。
const props = withDefaults(
  defineProps<{ name: string; directory?: boolean; open?: boolean; size?: number }>(),
  { directory: false, open: false, size: 18 }
)
const ui = useInterfaceStore()
const url = computed(() =>
  fileIconUrl(
    props.name,
    props.directory,
    props.open,
    ui.effectiveTheme === 'light' ? 'light' : 'dark'
  )
)
</script>

<template>
  <span class="file-icon" :style="{ width: `${size}px`, height: `${size}px` }">
    <img :src="url" :width="size" :height="size" alt="" aria-hidden="true" draggable="false" />
  </span>
</template>

<style scoped>
.file-icon {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
}
</style>
