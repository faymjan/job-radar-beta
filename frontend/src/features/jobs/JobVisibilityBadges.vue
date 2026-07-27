<script setup lang="ts">
import { computed } from 'vue'
import type { Job } from '../../types'

const props = defineProps<{ job: Job }>()

// 每条岗位最多展示一个用户可理解的汇总状态，按影响程度取优先级最高的一项。
const summary = computed(() => {
  if (props.job.needs_information) return { text: '部分信息待官方公开', tone: 'needs-information' }
  if (props.job.qualification_unknown) return { text: '报名资格以官网为准', tone: 'qualification-unknown' }
  if (props.job.status_unknown) return { text: '招聘状态以官网为准', tone: 'status-unknown' }
  return null
})
</script>

<template>
  <div v-if="summary" class="visibility-badges" aria-label="岗位信息状态">
    <span :class="summary.tone">{{ summary.text }}</span>
  </div>
</template>

<style scoped>
.visibility-badges{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}.visibility-badges span{display:inline-flex;min-height:22px;align-items:center;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:760;line-height:1.2}.needs-information{background:var(--orange-soft);color:var(--orange)}.qualification-unknown{background:var(--violet-soft);color:var(--violet)}.status-unknown{background:var(--surface-subtle);color:var(--text-secondary)}
</style>
