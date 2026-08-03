<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, ChevronDown, RotateCcw, UsersRound, X } from 'lucide-vue-next'
import type { AudienceOption } from '../../types'

const props = withDefaults(defineProps<{
  modelValue?: string
  options?: AudienceOption[]
  label?: string
}>(), {
  modelValue: '',
  options: () => [],
  label: '招聘对象',
})
const emit = defineEmits<{ 'update:modelValue': [string] }>()
const picker = ref<HTMLDetailsElement | null>(null)
const selected = computed(() => props.modelValue.split(',').map(value => value.trim()).filter(Boolean))
const selectedOptions = computed(() => props.options.filter(option => selected.value.includes(option.value)))
const selectionText = computed(() => {
  if (!selectedOptions.value.length) return '全部岗位'
  if (selectedOptions.value.length <= 2) return selectedOptions.value.map(option => option.label).join('、')
  return `已选 ${selectedOptions.value.length} 项`
})
const commit = (values: string[]) => {
  const requested = new Set(values)
  emit('update:modelValue', props.options
    .map(option => option.value)
    .filter(value => requested.has(value))
    .join(','))
}
const toggle = (value: string) => commit(selected.value.includes(value)
  ? selected.value.filter(item => item !== value)
  : [...selected.value, value])
const clear = () => commit([])
const close = () => { if (picker.value) picker.value.open = false }
</script>

<template>
  <div class="audience-select">
    <span class="field-label">{{ label }}</span>
    <details ref="picker" class="audience-picker">
      <summary :aria-label="`${label}，${selectionText}`">
        <UsersRound :size="17" />
        <span>{{ selectionText }}</span>
        <ChevronDown :size="16" />
      </summary>
      <div class="picker-panel">
        <div class="picker-head">
          <strong>{{ label }}</strong>
          <button type="button" aria-label="关闭招聘对象选项" @click="close"><X :size="17" /></button>
        </div>
        <div v-if="options.length" class="audience-options" aria-label="招聘对象选项">
          <label v-for="option in options" :key="option.value" :class="{ active: selected.includes(option.value) }">
            <input
              type="checkbox"
              :checked="selected.includes(option.value)"
              :value="option.value"
              @change="toggle(option.value)"
            >
            <Check :size="15" />
            <span>{{ option.label }}</span>
            <small>{{ option.count.toLocaleString() }}</small>
          </label>
        </div>
        <p v-else class="loading-options">招聘对象选项加载中</p>
        <div class="picker-actions">
          <button type="button" @click="clear"><RotateCcw :size="15" />全部岗位</button>
          <button type="button" class="done" @click="close">完成</button>
        </div>
      </div>
    </details>
  </div>
</template>

<style scoped>
.audience-select{position:relative;min-width:0;display:grid;gap:5px}.field-label{color:var(--text-secondary);font-size:15px;font-weight:650}.audience-picker{position:relative;min-width:0}.audience-picker summary{height:44px;display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:8px;padding:0 11px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--text-secondary);font-size:15px;font-weight:700;cursor:pointer;list-style:none}.audience-picker summary::-webkit-details-marker{display:none}.audience-picker summary span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.audience-picker[open] summary{border-color:var(--primary);box-shadow:0 0 0 2px color-mix(in srgb,var(--primary) 15%,transparent);color:var(--primary)}.audience-picker[open] summary svg:last-child{transform:rotate(180deg)}.picker-panel{position:absolute;z-index:34;top:50px;left:0;width:min(340px,calc(100vw - 32px));padding:12px;border:1px solid var(--border-strong);border-radius:8px;background:var(--surface-raised);box-shadow:var(--shadow-lg)}.picker-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:9px}.picker-head strong{font-size:16px}.picker-head button{width:36px;height:36px;display:grid;place-items:center;border:0;border-radius:6px;background:var(--surface-subtle);color:var(--text-secondary)}.audience-options{display:grid;gap:6px}.audience-options label{min-height:42px;display:grid;grid-template-columns:18px 18px minmax(0,1fr) auto;align-items:center;gap:7px;padding:6px 9px;border:1px solid var(--border);border-radius:6px;color:var(--text-secondary);font-size:14px;cursor:pointer}.audience-options label.active{border-color:color-mix(in srgb,var(--primary) 38%,var(--border));background:var(--primary-soft);color:var(--primary);font-weight:700}.audience-options input{width:17px;height:17px;accent-color:var(--primary)}.audience-options svg{opacity:0}.audience-options label.active svg{opacity:1}.audience-options small{color:var(--text-muted);font-size:12px}.loading-options{min-height:64px;display:grid;place-items:center;margin:0;background:var(--surface-subtle);color:var(--text-muted);font-size:14px}.picker-actions{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px;padding-top:10px;border-top:1px solid var(--border)}.picker-actions button{min-height:38px;display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid var(--border);border-radius:6px;background:var(--surface);color:var(--primary);font-size:14px;font-weight:750}.picker-actions .done{border-color:var(--primary);background:var(--primary);color:var(--on-primary)}
@media(max-width:520px){.picker-panel{position:fixed;z-index:80;top:auto;right:12px;bottom:76px;left:12px;width:auto;max-height:calc(100vh - 140px);overflow:auto}}
</style>
