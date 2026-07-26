<script setup lang="ts">
import { ref, watch } from 'vue'

const props = withDefaults(defineProps<{ page:number; pageSize:number; total:number; totalPages:number; unit?:string; ariaLabel?:string }>(), { unit:'条招聘信息', ariaLabel:'招聘信息分页' })
const emit = defineEmits<{ page:[number]; pageSize:[number] }>()
const jump = ref(props.page)
watch(() => props.page, value => { jump.value = value })
const submitJump = () => emit('page', Math.max(1, Math.min(props.totalPages, Number(jump.value) || 1)))
</script>
<template>
  <nav class="pager" :aria-label="ariaLabel">
    <span>显示 {{ total ? ((page - 1) * pageSize + 1) : 0 }}–{{ Math.min(page * pageSize, total) }} / 共 {{ total }} {{ unit }}</span>
    <div>
      <button class="button secondary" :disabled="page <= 1" @click="emit('page', page - 1)">上一页</button>
      <span>{{ page }} / {{ totalPages }}</span>
      <button class="button secondary" :disabled="page >= totalPages" @click="emit('page', page + 1)">下一页</button>
      <label>跳转 <input v-model.number="jump" class="jump" type="number" min="1" :max="totalPages" @keyup.enter="submitJump" @change="submitJump" /></label>
      <label>每页<select class="field" :value="pageSize" @change="emit('pageSize', Number(($event.target as HTMLSelectElement).value))"><option :value="20">20</option><option :value="24">24</option><option :value="40">40</option></select></label>
    </div>
  </nav>
</template>
<style scoped>.pager{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:18px 0;color:var(--text-muted)}.pager>div,.pager label{display:flex;align-items:center;gap:8px}.pager .field,.pager .jump{width:auto}.pager .jump{max-width:68px;min-height:40px;padding:0 7px}@media(max-width:600px){.pager{align-items:flex-start;flex-direction:column}.pager>div{width:100%;flex-wrap:wrap}.pager>div label{margin-left:auto}.pager>div label+label{margin-left:0}}
</style>
