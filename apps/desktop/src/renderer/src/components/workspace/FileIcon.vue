<script lang="ts">
import { computed, shallowRef } from 'vue'
import plainFile from 'material-icon-theme/icons/file.svg?url'
import plainFolder from 'material-icon-theme/icons/folder.svg?url'

const resolveIcon = shallowRef<typeof import('../../lib/fileIcons').fileIconUrl>()
let requested = false
</script>

<script setup lang="ts">
import { useInterfaceStore } from '../../stores/interface'

// 文件或文件夹图标，按名称与扩展名匹配 Material Icon Theme。
const props = withDefaults(
  defineProps<{ name: string; directory?: boolean; open?: boolean; size?: number }>(),
  { directory: false, open: false, size: 18 }
)
const ui = useInterfaceStore()
if (!requested) {
  requested = true
  void import('../../lib/fileIcons').then(
    (icons) => (resolveIcon.value = icons.fileIconUrl),
    () => (requested = false)
  )
}
const url = computed(
  () =>
    resolveIcon.value?.(
      props.name,
      props.directory,
      props.open,
      ui.effectiveTheme === 'light' ? 'light' : 'dark'
    ) ?? (props.directory ? plainFolder : plainFile)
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
