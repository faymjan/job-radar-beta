<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { DialogClose, DialogContent, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from 'reka-ui'
import type { JobFilterOptions, JobFilters } from '../../types'
import FilterSidebar from './FilterSidebar.vue'

defineProps<{ open: boolean; modelValue: JobFilters; options?: JobFilterOptions; total: number; isAdmin?: boolean; isVip?: boolean }>()
defineEmits<{ 'update:open': [boolean]; 'update:modelValue': [JobFilters] }>()
</script>

<template>
  <DialogRoot :open="open" @update:open="$emit('update:open', $event)">
    <DialogPortal>
      <DialogOverlay class="overlay" />
      <DialogContent class="sheet">
        <DialogTitle class="sr-only">筛选岗位机会</DialogTitle>
        <DialogClose class="sheet-close" aria-label="关闭筛选"><X :size="20" /></DialogClose>
        <FilterSidebar
          :model-value="modelValue"
          :options="options"
          :is-admin="isAdmin"
          :is-vip="isVip"
          @update:model-value="$emit('update:modelValue', $event)"
        />
        <button class="button apply-filter" @click="$emit('update:open', false)">查看 {{ total }} 个岗位</button>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

<style scoped>
.overlay { position: fixed; z-index: 50; inset: 0; background: rgb(25 18 22 / 46%); backdrop-filter: blur(4px); }
.sheet { position: fixed; z-index: 51; right: 0; bottom: 0; left: 0; max-height: 88vh; overflow: auto; padding: 18px 16px calc(140px + env(safe-area-inset-bottom)); border: 1px solid var(--border); border-radius: 18px 18px 0 0; background: var(--surface); box-shadow: var(--shadow-lg); }
.sheet-close { position: absolute; z-index: 5; top: 14px; right: 14px; width: 44px; height: 44px; display: grid; place-items: center; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); color: var(--text-secondary); }
.sheet > :deep(.head button) { margin-right: 48px; }
.sheet > :deep(.filters) { position: static; max-height: none; overflow: visible; padding: 0; border: 0; box-shadow: none; }
.sheet > .apply-filter { position: fixed; z-index: 2; right: 16px; bottom: calc(70px + env(safe-area-inset-bottom)); left: 16px; width: calc(100% - 32px); box-shadow: 0 -10px 24px var(--surface); }
@media (min-width: 769px) {
  .sheet { top: 64px; right: 0; bottom: 0; left: auto; width: 520px; max-height: none; padding: 16px 16px 88px; border-radius: 18px 0 0 18px; }
  .sheet > .apply-filter { right: 16px; bottom: 16px; left: auto; width: 488px; }
}
</style>
