<script setup lang="ts">
import { computed } from 'vue'
import type { Job } from '../../types'
import { displayStatusInfo } from './presentation'

const props = defineProps<{ job: Job }>()

// Beta 公共契约：user_display_status 为唯一主状态标签（旧布尔字段仅作兼容回退）。
// 每条岗位最多展示一个用户可理解的汇总状态，优先级由后端契约决定。
const summary = computed(() => displayStatusInfo(props.job))
</script>

<template>
  <div v-if="summary" class="visibility-badges" aria-label="岗位信息状态">
    <span :class="summary.tone">{{ summary.text }}</span>
  </div>
</template>

<style scoped>
.visibility-badges{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}.visibility-badges span{display:inline-flex;min-height:22px;align-items:center;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:760;line-height:1.2}.needs-information{background:var(--orange-soft);color:var(--orange)}.qualification-unknown{background:var(--violet-soft);color:var(--violet)}.status-unknown{background:var(--surface-subtle);color:var(--text-secondary)}.closing-soon{background:var(--warning-soft,var(--orange-soft));color:var(--warning,var(--orange))}.expired{background:var(--danger-soft,var(--surface-subtle));color:var(--danger,var(--text-secondary))}.closed{background:var(--surface-subtle);color:var(--text-muted)}
</style>
