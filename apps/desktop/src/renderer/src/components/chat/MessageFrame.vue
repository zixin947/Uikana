<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import type { ChatMessage } from '../../stores/chat'

const props = defineProps<{
  message: ChatMessage
  container: HTMLElement | null
  eager: boolean
}>()
const row = ref<HTMLElement | null>(null)
const showing = ref(props.eager)
const measured = shallowRef(0)
const height = computed(() => {
  if (showing.value || props.eager) return undefined
  const length = props.message.content.length
  const base = props.message.role === 'user' ? 88 : 116
  return (measured.value || base + Math.min(1800, Math.floor(length / 48) * 24)) + 'px'
})

function change(visible: boolean): void {
  const node = row.value
  if (!node || visible === showing.value) return
  if (!visible) {
    if (
      props.eager ||
      document.querySelector('[aria-modal=true]') ||
      node.contains(document.activeElement) ||
      node.querySelector('textarea, details[open]') ||
      document.getSelection()?.containsNode(node, true)
    )
      return
    const size = node.offsetHeight
    if (!size) return
    measured.value = size
  }
  showing.value = visible
}

function attach(): void {
  const container = props.container
  const element = row.value
  if (!container || !element || props.eager) return
  let pool = pools.get(container)
  if (!pool) {
    const targets = new Map<Element, (visible: boolean) => void>()
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) targets.get(entry.target)?.(entry.isIntersecting)
      },
      { root: container, rootMargin: '520px 0px' }
    )
    pool = { observer, targets }
    pools.set(container, pool)
  }
  pool.targets.set(element, change)
  pool.observer.observe(element)
  release = () => {
    pool.targets.delete(element)
    pool.observer.unobserve(element)
    if (!pool.targets.size) {
      pool.observer.disconnect()
      pools.delete(container)
    }
  }
}
let release: (() => void) | undefined
onMounted(attach)
watch(
  [() => props.container, () => props.eager],
  () => {
    release?.()
    if (props.eager) showing.value = true
    attach()
  },
  { flush: 'post' }
)
onBeforeUnmount(() => release?.())
</script>

<script lang="ts">
const pools = new WeakMap<
  HTMLElement,
  {
    targets: Map<Element, (visible: boolean) => void>
    observer: IntersectionObserver
  }
>()
</script>

<template>
  <div ref="row" class="message-frame" :data-message-id="message.id" :style="{ height }">
    <slot v-if="showing || eager" />
  </div>
</template>

<style scoped>
.message-frame {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: none;
  gap: 14px;
}
</style>
