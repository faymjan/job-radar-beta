<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, ChevronDown, MapPin, RotateCcw, X } from 'lucide-vue-next'
import { LOCATION_GROUPS, splitLocations } from './locations'

const props = withDefaults(defineProps<{ modelValue?: string; label?: string }>(), { label: '工作地点' })
const emit = defineEmits<{ 'update:modelValue': [string] }>()
const province = ref('')
const selected = computed(() => splitLocations(props.modelValue))
const cities = computed(() => LOCATION_GROUPS.find(group => group.province === province.value)?.cities || [])
const commit = (values: string[]) => emit('update:modelValue', [...new Set(values)].join(','))
const toggle = (city: string) => commit(selected.value.includes(city)
  ? selected.value.filter(value => value !== city)
  : [...selected.value, city])
const clear = () => commit([])
</script>

<template>
  <div class="location-select">
    <div class="picker-row">
      <label><span>{{ label }}省份</span><select v-model="province" class="field"><option value="">选择省份</option><option v-for="group in LOCATION_GROUPS" :key="group.province" :value="group.province">{{ group.province }}</option></select></label>
      <details class="city-picker">
        <summary><MapPin :size="15" />{{ province ? '选择一个或多个城市' : '先选择省份' }}<ChevronDown :size="15" /></summary>
        <div class="city-options">
          <div class="special-locations">
            <button type="button" :class="{ active: selected.includes('全国') }" @click="toggle('全国')"><Check :size="13" />全国</button>
            <button type="button" :class="{ active: selected.includes('远程') }" @click="toggle('远程')"><Check :size="13" />远程</button>
            <button type="button" @click="clear"><RotateCcw :size="13" />不限</button>
          </div>
          <label v-for="city in cities" :key="city"><input type="checkbox" :checked="selected.includes(city)" @change="toggle(city)"><span>{{ city }}</span></label>
          <p v-if="!province">选择省份后显示城市，已有跨省选择会继续保留。</p>
        </div>
      </details>
    </div>
    <div v-if="selected.length" class="selected-locations" aria-label="已选地点">
      <button v-for="city in selected" :key="city" type="button" :aria-label="`移除${city}`" @click="toggle(city)">{{ city }}<X :size="13" /></button>
      <button type="button" class="reset" @click="clear"><RotateCcw :size="13" />重置</button>
    </div>
  </div>
</template>

<style scoped>
.location-select{min-width:0;display:grid;gap:7px}.picker-row{display:grid;grid-template-columns:minmax(135px,.8fr) minmax(190px,1.2fr);gap:7px}.picker-row>label{display:grid;gap:4px}.picker-row>label>span{color:var(--text-muted);font-size:9px}.field{width:100%;height:42px;padding:0 9px}.city-picker{position:relative}.city-picker summary{height:42px;display:flex;align-items:center;justify-content:space-between;gap:5px;padding:0 10px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--text-secondary);font-size:10px;font-weight:720;cursor:pointer;list-style:none}.city-picker summary::-webkit-details-marker{display:none}.city-options{position:absolute;z-index:24;top:47px;right:0;width:min(360px,calc(100vw - 40px));max-height:270px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:5px;overflow:auto;padding:9px;border:1px solid var(--border-strong);border-radius:8px;background:var(--surface-raised);box-shadow:var(--shadow-lg)}.city-options>label{min-height:36px;display:flex;align-items:center;gap:5px;padding:4px 7px;border-radius:5px;color:var(--text-secondary);font-size:10px}.city-options>label:hover{background:var(--surface-subtle)}.city-options input{accent-color:var(--primary)}.special-locations{grid-column:1/-1;display:flex;gap:5px;padding-bottom:7px;border-bottom:1px solid var(--border)}.special-locations button{min-height:34px;display:inline-flex;align-items:center;gap:4px;padding:0 8px;border:1px solid var(--border);border-radius:6px;background:var(--surface);color:var(--text-secondary);font-size:10px}.special-locations button.active{border-color:var(--primary);background:var(--primary-soft);color:var(--primary)}.city-options p{grid-column:1/-1;margin:7px;color:var(--text-muted);font-size:10px}.selected-locations{display:flex;flex-wrap:wrap;gap:5px}.selected-locations button{min-height:30px;display:inline-flex;align-items:center;gap:3px;padding:0 7px;border:1px solid color-mix(in srgb,var(--primary) 28%,var(--border));border-radius:6px;background:var(--primary-soft);color:var(--primary);font-size:10px}.selected-locations .reset{border-color:transparent;background:transparent;color:var(--text-muted)}
@media(max-width:520px){.picker-row{grid-template-columns:1fr}.city-options{right:auto;left:0}.city-options{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
