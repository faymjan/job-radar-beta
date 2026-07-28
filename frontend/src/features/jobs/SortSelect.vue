<script setup lang="ts">
defineProps<{ modelValue: string; isVip?: boolean }>()
defineEmits<{ 'update:modelValue': [string] }>()
</script>

<template>
  <label class="sort">排序
    <select class="field" :value="modelValue" @change="$emit('update:modelValue', ($event.target as HTMLSelectElement).value)">
      <option value="quality">综合质量</option>
      <option value="complete">信息最完整</option>
      <option value="recommended">校招与可投优先</option>
      <option value="updated">最近更新</option>
      <option value="deadline">即将截止</option>
      <option value="company">公司名称</option>
    </select>
  </label>
</template>

<style scoped>
.sort { display: flex; align-items: center; gap: 7px; color: var(--text-muted); white-space: nowrap; }
.sort .field { width: auto; max-width: 220px; }
@media (max-width: 520px) { .sort { font-size: 0; }.sort .field { max-width: 150px; font-size: 12px; } }
</style>
