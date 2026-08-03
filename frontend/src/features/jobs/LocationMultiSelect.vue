<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, ChevronDown, MapPin, RotateCcw } from 'lucide-vue-next'
import { LOCATION_GROUPS, splitLocations } from './locations'

const props = withDefaults(defineProps<{
  modelValue?: string
  label?: string
  hint?: string
  allowNationwide?: boolean
  allowRemote?: boolean
  remoteSelected?: boolean
}>(), {
  label: '工作地点',
  hint: '',
  allowNationwide: false,
  allowRemote: false,
  remoteSelected: false,
})
const emit = defineEmits<{
  'update:modelValue': [string]
  'update:remote': [boolean]
}>()
const province = ref('')
const selected = computed(() => splitLocations(props.modelValue))
const cities = computed(() => LOCATION_GROUPS.find(group => group.province === province.value)?.cities || [])
const selectedLabels = computed(() => [...selected.value, ...(props.remoteSelected ? ['远程'] : [])])
const provinceSelected = computed(() => Boolean(province.value && selected.value.includes(province.value)))
const selectionText = computed(() => {
  if (!selectedLabels.value.length) return '不限'
  if (selectedLabels.value.length <= 2) return selectedLabels.value.join('、')
  return `已选 ${selectedLabels.value.length} 项`
})
const commit = (values: string[]) => emit('update:modelValue', [...new Set(values)].join(','))
const toggle = (city: string) => commit(selected.value.includes(city)
  ? selected.value.filter(value => value !== city)
  : [...selected.value, city])
const toggleCity = (city: string) => {
  const provinceValues = new Set([province.value, ...cities.value])
  const withoutProvince = provinceSelected.value
    ? selected.value.filter(value => !provinceValues.has(value))
    : selected.value
  commit(withoutProvince.includes(city)
    ? withoutProvince.filter(value => value !== city)
    : [...withoutProvince, city])
}
const toggleProvince = () => {
  if (!province.value) return
  const provinceValues = new Set([province.value, ...cities.value])
  const withoutProvince = selected.value.filter(value => !provinceValues.has(value))
  commit(provinceSelected.value ? withoutProvince : [...withoutProvince, province.value])
}
const clear = () => {
  commit([])
  if (props.allowRemote && props.remoteSelected) emit('update:remote', false)
}
</script>

<template>
  <div class="location-select">
    <span class="field-label">{{ label }}</span>
    <details class="location-picker">
      <summary :aria-label="`${label}，${selectionText}`">
        <MapPin :size="17" />
        <span>{{ selectionText }}</span>
        <ChevronDown :size="16" />
      </summary>
      <div class="picker-panel">
        <div class="picker-head">
          <strong>{{ label }}</strong>
          <button type="button" @click="clear"><RotateCcw :size="14" />不限</button>
        </div>
        <label class="province-field">
          <span>省份</span>
          <select v-model="province" class="field">
            <option value="">选择省份</option>
            <option v-for="group in LOCATION_GROUPS" :key="group.province" :value="group.province">{{ group.province }}</option>
          </select>
        </label>
        <div v-if="province || allowNationwide || allowRemote" class="special-locations">
          <button v-if="province" type="button" :class="{ active: provinceSelected }" @click="toggleProvince">
            <Check :size="14" />全省
          </button>
          <button v-if="allowNationwide" type="button" :class="{ active: selected.includes('全国') }" @click="toggle('全国')">
            <Check :size="14" />全国
          </button>
          <button v-if="allowRemote" type="button" :class="{ active: remoteSelected }" @click="$emit('update:remote', !remoteSelected)">
            <Check :size="14" />远程
          </button>
        </div>
        <div v-if="province" class="city-options" :aria-label="`${province}城市`">
          <label v-for="city in cities" :key="city" :class="{ active: selected.includes(city) }">
            <input type="checkbox" :checked="selected.includes(city)" @change="toggleCity(city)">
            <span>{{ city }}</span>
          </label>
        </div>
        <p v-else class="province-placeholder">选择省份后，可在这里多选城市；切换省份不会清除已有选择。</p>
      </div>
    </details>
    <small v-if="hint">{{ hint }}</small>
  </div>
</template>

<style scoped>
.location-select{position:relative;min-width:0;display:grid;gap:5px}.field-label{color:var(--text-secondary);font-size:15px;font-weight:650}.location-picker{position:relative;min-width:0}.location-picker summary{height:44px;display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:8px;padding:0 11px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--text-secondary);font-size:15px;font-weight:700;cursor:pointer;list-style:none}.location-picker summary::-webkit-details-marker{display:none}.location-picker summary span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.location-picker[open] summary{border-color:var(--primary);box-shadow:0 0 0 2px color-mix(in srgb,var(--primary) 15%,transparent);color:var(--primary)}.location-picker[open] summary svg:last-child{transform:rotate(180deg)}.picker-panel{position:absolute;z-index:32;top:50px;left:0;width:min(420px,calc(100vw - 32px));max-height:390px;overflow:auto;padding:12px;border:1px solid var(--border-strong);border-radius:8px;background:var(--surface-raised);box-shadow:var(--shadow-lg)}.picker-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:10px}.picker-head strong{font-size:16px}.picker-head button{min-height:36px;display:inline-flex;align-items:center;gap:5px;padding:0 9px;border:0;border-radius:6px;background:var(--surface-subtle);color:var(--primary);font-size:14px;font-weight:750}.province-field{display:grid;grid-template-columns:54px minmax(0,1fr);align-items:center;gap:8px;color:var(--text-secondary);font-size:14px;font-weight:650}.province-field .field{width:100%;height:42px;padding:0 10px;font-size:15px}.special-locations{display:flex;gap:8px;margin-top:10px;padding-bottom:10px;border-bottom:1px solid var(--border)}.special-locations button{min-height:38px;display:inline-flex;align-items:center;gap:5px;padding:0 12px;border:1px solid var(--border);border-radius:6px;background:var(--surface);color:var(--text-secondary);font-size:14px;font-weight:700}.special-locations button.active{border-color:var(--primary);background:var(--primary);color:var(--on-primary)}.city-options{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin-top:10px}.city-options label{min-height:38px;display:flex;align-items:center;gap:6px;padding:5px 8px;border:1px solid transparent;border-radius:6px;color:var(--text-secondary);font-size:14px;cursor:pointer}.city-options label:hover{background:var(--surface-subtle)}.city-options label.active{border-color:color-mix(in srgb,var(--primary) 30%,var(--border));background:var(--primary-soft);color:var(--primary);font-weight:700}.city-options input{width:16px;height:16px;accent-color:var(--primary)}.province-placeholder{min-height:68px;display:grid;place-items:center;margin:10px 0 0;padding:10px;border-radius:6px;background:var(--surface-subtle);color:var(--text-muted);font-size:14px;line-height:1.5;text-align:center}.location-select>small{color:var(--text-muted);font-size:13px;line-height:1.45}
@media(max-width:520px){.picker-panel{position:fixed;z-index:70;top:auto;right:12px;bottom:76px;left:12px;width:auto;max-height:min(520px,calc(100vh - 160px))}.city-options{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
