<script setup lang="ts">
import type { Job } from '../../types'

defineProps<{ job: Job }>()
</script>

<template>
  <div v-if="job.needs_information || job.qualification_unknown || job.status_unknown" class="visibility-badges" aria-label="岗位信息状态">
    <span v-if="job.needs_information" class="needs-information">信息待补充</span>
    <span v-if="job.qualification_unknown" class="qualification-unknown">资格待确认</span>
    <span v-if="job.status_unknown" class="status-unknown">状态待确认</span>
  </div>
</template>

<style scoped>
.visibility-badges{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}.visibility-badges span{display:inline-flex;min-height:22px;align-items:center;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:760;line-height:1.2}.needs-information{background:var(--orange-soft);color:var(--orange)}.qualification-unknown{background:var(--violet-soft);color:var(--violet)}.status-unknown{background:var(--surface-subtle);color:var(--text-secondary)}
</style>
