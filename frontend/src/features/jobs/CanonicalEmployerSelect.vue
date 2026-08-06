<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Building2, Check, Search, X } from 'lucide-vue-next'
import { getCompanies, getCompany } from '../../api/jobs'
import type { CompanySummary } from '../../types'
import { displayPublicSubject } from './presentation'

const props = defineProps<{ modelValue?: string }>()
const emit = defineEmits<{ 'update:modelValue': [string] }>()
const query = ref('')
const selectedName = ref('')
const options = ref<CompanySummary[]>([])
const open = ref(false)
const loading = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined

watch(() => props.modelValue, async id => {
  if (!id) {
    selectedName.value = ''
    return
  }
  if (options.value.some(item => item.company_key === id)) {
    const selected = options.value.find(item => item.company_key === id)
    selectedName.value = displayPublicSubject(
      selected?.canonical_employer_name || selected?.company_name || selected?.company,
      '公司名称待确认',
    )
    return
  }
  try {
    const response = await getCompany(id, { page: 1, pageSize: 1 })
    selectedName.value = displayPublicSubject(
      response.company.canonical_employer_name || response.company.company_name || response.company.company,
      '公司名称待确认',
    )
  } catch {
    selectedName.value = '已选规范主体'
  }
}, { immediate: true })

const search = (value: string) => {
  query.value = value
  open.value = true
  if (timer) clearTimeout(timer)
  controller?.abort()
  if (!value.trim()) {
    options.value = []
    return
  }
  timer = setTimeout(async () => {
    controller = new AbortController()
    loading.value = true
    try {
      const response = await getCompanies({ keyword: value.trim(), page: 1, pageSize: 8 }, controller.signal)
      options.value = response.items
    } catch {
      if (!controller.signal.aborted) options.value = []
    } finally {
      loading.value = false
    }
  }, 220)
}
const choose = (company: CompanySummary) => {
  selectedName.value = displayPublicSubject(
    company.canonical_employer_name || company.company_name || company.company,
    '公司名称待确认',
  )
  query.value = ''
  open.value = false
  emit('update:modelValue', company.company_key)
}
const clear = () => {
  selectedName.value = ''
  query.value = ''
  options.value = []
  emit('update:modelValue', '')
}
const displayValue = computed(() => selectedName.value || query.value)
onBeforeUnmount(() => {
  if (timer) clearTimeout(timer)
  controller?.abort()
})
</script>

<template>
  <div class="employer-select">
    <label>规范公司主体</label>
    <div class="input-wrap">
      <Building2 :size="15" />
      <input class="field" :value="displayValue" placeholder="搜索名称或合法别名"
        @focus="open = true" @input="search(($event.target as HTMLInputElement).value)" />
      <button v-if="modelValue" type="button" aria-label="清除规范公司主体" @click="clear"><X :size="15" /></button>
    </div>
    <div v-if="open && !modelValue && (loading || options.length || query)" class="results">
      <p v-if="loading">正在搜索</p>
      <button v-for="company in options" v-else :key="company.company_key" type="button" @click="choose(company)">
        <span><strong>{{ displayPublicSubject(company.canonical_employer_name || company.company_name || company.company, '公司名称待确认') }}</strong><small>{{ company.enterprise_nature_display || '企业性质待确认' }}</small></span>
        <Check :size="15" />
      </button>
      <p v-if="!loading && query && !options.length">未找到精确公司主体</p>
    </div>
  </div>
</template>

<style scoped>
.employer-select{position:relative;display:grid;gap:5px}.employer-select>label{color:var(--text-secondary);font-size:15px;font-weight:650}.input-wrap{display:flex;align-items:center;border:1px solid var(--border);border-radius:7px;background:var(--surface)}.input-wrap>svg{margin-left:10px;color:var(--text-muted)}.input-wrap input{min-width:0;flex:1;border:0}.input-wrap button{width:38px;height:38px;display:grid;place-items:center;border:0;background:transparent;color:var(--text-muted)}.results{position:absolute;z-index:30;top:70px;right:0;left:0;overflow:auto;max-height:280px;padding:5px;border:1px solid var(--border-strong);border-radius:7px;background:var(--surface-raised);box-shadow:var(--shadow-lg)}.results button{width:100%;min-height:50px;display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 9px;border:0;border-radius:5px;background:transparent;color:var(--text-primary);text-align:left}.results button:hover{background:var(--primary-soft);color:var(--primary)}.results span{min-width:0;display:grid;gap:2px}.results strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.results small,.results p{color:var(--text-muted);font-size:12px}.results p{margin:8px}
</style>
