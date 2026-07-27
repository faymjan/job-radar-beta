<script setup lang="ts">
import { ExternalLink, Heart } from 'lucide-vue-next'

withDefaults(defineProps<{ url?: string; disabled?: boolean; canIntend?: boolean }>(), {
  canIntend: true,
})
defineEmits<{ intend: []; external: [] }>()
</script>

<template>
  <div class="actions">
    <button v-if="canIntend" class="button secondary" :disabled="disabled" @click="$emit('intend')">
      <Heart :size="18" />加入想投
    </button>
    <span v-else class="unavailable">该记录暂不支持投递跟踪，请通过公开链接投递</span>
    <a v-if="url" class="button" :href="url" target="_blank" rel="noopener noreferrer" @click="$emit('external')">
      查看公开招聘页面<ExternalLink :size="17" />
    </a>
    <button v-else class="button" disabled>暂无公开链接</button>
  </div>
</template>

<style scoped>
.actions { display: flex; gap: 9px; align-items: stretch; }
.actions > * { flex: 1; }
.unavailable { min-height: 44px; display: flex; align-items: center; padding: 7px 10px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface-subtle); color: var(--text-muted); font-size: 10px; line-height: 1.35; }
@media (max-width: 480px) {
  .actions { gap: 6px; }
  .actions .button { min-width: 0; padding-inline: 8px; font-size: 11px; }
}
</style>
