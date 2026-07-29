<script setup lang="ts">
import { RotateCcw, X } from 'lucide-vue-next'
import { DialogClose, DialogContent, DialogDescription, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from 'reka-ui'
import type { JobFilterOptions, JobFilters } from '../../types'
import FilterSidebar from './FilterSidebar.vue'

const props = defineProps<{ open: boolean; modelValue: JobFilters; options?: JobFilterOptions; total: number; isVip?: boolean }>()
const emit = defineEmits<{ 'update:open': [boolean]; 'update:modelValue': [JobFilters] }>()
const reset = () => emit('update:modelValue', { page: 1, pageSize: props.modelValue.pageSize, sort: 'quality', scope: 'opportunities' })
</script>

<template>
  <DialogRoot :open="open" @update:open="$emit('update:open', $event)">
    <DialogPortal>
      <DialogOverlay class="overlay" />
      <DialogContent class="sheet">
        <DialogTitle class="sr-only">筛选岗位机会</DialogTitle>
        <DialogDescription class="sr-only">按岗位、公司、地点和招聘条件筛选当前公开岗位</DialogDescription>
        <DialogClose class="sheet-close" aria-label="关闭筛选"><X :size="20" /></DialogClose>
        <FilterSidebar
          :model-value="modelValue"
          :options="options"
          :is-vip="isVip"
          @update:model-value="$emit('update:modelValue', $event)"
        />
        <footer class="sheet-actions">
          <button class="button secondary reset-filter" type="button" @click="reset"><RotateCcw :size="16" />重置</button>
          <button class="button apply-filter" type="button" @click="$emit('update:open', false)">查看 {{ total }} 个岗位</button>
        </footer>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

<style scoped>
.overlay { position: fixed; z-index: 50; inset: 0; background: rgb(25 18 22 / 46%); backdrop-filter: blur(4px); }
.sheet { position: fixed; z-index: 51; right: 0; bottom: 0; left: 0; max-height: 88vh; overflow: auto; padding: 16px 14px calc(116px + env(safe-area-inset-bottom)); border: 1px solid var(--border); border-radius: 14px 14px 0 0; background: var(--surface); box-shadow: var(--shadow-lg); }
.sheet-close { position: absolute; z-index: 5; top: 12px; right: 12px; width: 38px; height: 38px; display: grid; place-items: center; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--text-secondary); }
.sheet > :deep(.head button) { display: none; }
.sheet > :deep(.filters) { position: static; max-height: none; overflow: visible; padding: 0; border: 0; box-shadow: none; }
.sheet-actions { position: fixed; z-index: 2; right: 0; bottom: calc(54px + env(safe-area-inset-bottom)); left: 0; display: grid; grid-template-columns: 104px minmax(0, 1fr); gap: 8px; padding: 10px 14px; border-top: 1px solid var(--jr-border); background: rgb(255 255 255 / 96%); box-shadow: 0 -8px 22px rgb(32 43 51 / 8%); backdrop-filter: blur(12px); }
.sheet-actions .button { width: 100%; }
@media (min-width: 769px) {
  .sheet { top: 64px; right: 0; bottom: 0; left: auto; width: 520px; max-height: none; padding: 16px 16px 88px; border-radius: 18px 0 0 18px; }
  .sheet-actions { right: 16px; bottom: 16px; left: auto; width: 488px; grid-template-columns: 112px minmax(0, 1fr); border: 1px solid var(--jr-border); border-radius: 8px; }
}
</style>
