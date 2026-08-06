<script setup lang="ts">
import { computed } from 'vue'
import { X } from 'lucide-vue-next'
import type { EnterpriseNatureOption, JobFilters, RecruitingOrganizationOption } from '../../types'
import { splitLocations } from './locations'

const props = withDefaults(defineProps<{
  filters: JobFilters
  canonicalEmployerName?: string
  enterpriseNatureOptions?: EnterpriseNatureOption[]
  recruitingOrganizationOptions?: RecruitingOrganizationOption[]
}>(), { enterpriseNatureOptions: () => [], recruitingOrganizationOptions: () => [] })
defineEmits<{ remove: [key: keyof JobFilters, value?: string]; clear: [] }>()

const labels: Partial<Record<keyof JobFilters, string>> = {
  keyword: '搜索', company: '公司搜索', canonical_employer_id: '规范公司',
  recruiting_organization_id: '招聘组织', enterprise_nature: '企业性质',
  location: '地点', position: '岗位', industry: '行业',
  company_nature: '企业类型', batch: '招聘批次', jiebie: '毕业届别', salary: '薪资',
  education: '学历', employment_type: '用工类型', experience: '经验', remote: '地点',
  audience: '招聘对象', updated: '更新时间', rec_level: '推荐状态', deadline_status: '截止状态',
  app_status: '收藏/投递', record_kind: '记录类型', source: '来源',
}
const valueLabels: Record<string, string> = {
  true: '远程', student: '在校生', fresh: '应届毕业生', previous: '往届毕业生',
  early_career: '职场新人', social: '社会招聘', unknown: '招聘对象待确认',
  '1': '24 小时内', '7': '7 天内', '30': '30 天内',
  intended: '想投', applied: '已投递', written: '笔试', interview: '面试', offer: 'Offer',
}
const ignored = new Set<keyof JobFilters>(['page', 'pageSize', 'sort', 'selected', 'scope'])
const displayValue = (key: keyof JobFilters, value: string) => {
  if (key === 'canonical_employer_id') return props.canonicalEmployerName || '已选择规范主体'
  if (key === 'recruiting_organization_id') {
    return props.recruitingOrganizationOptions.find(item => item.value === value)?.label || '招聘组织待确认'
  }
  if (key === 'enterprise_nature') return props.enterpriseNatureOptions.find(item => item.value === value)?.label || value
  return valueLabels[value] || value
}
const chips = computed(() => (Object.entries(props.filters) as [keyof JobFilters, unknown][]).flatMap(([key, raw]) => {
  if (ignored.has(key) || !raw) return []
  const values = key === 'location' ? splitLocations(String(raw))
    : key === 'audience' || key === 'enterprise_nature' ? String(raw).split(',').filter(Boolean) : [String(raw)]
  return values.map(value => ({
    id: `${key}:${value}`,
    key,
    value: key === 'location' || key === 'audience' || key === 'enterprise_nature' ? value : undefined,
    label: `${labels[key] || String(key)}：${displayValue(key, value)}`,
  }))
}))
</script>

<template>
  <div v-if="chips.length" class="chips" aria-label="已选筛选条件">
    <span>已选条件</span>
    <button v-for="chip in chips" :key="chip.id" type="button" :aria-label="`移除${chip.label}`" @click="$emit('remove', chip.key, chip.value)">
      {{ chip.label }}<X :size="14" />
    </button>
    <button class="clear" type="button" @click="$emit('clear')">清除全部</button>
  </div>
</template>

<style scoped>
.chips{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:10px 0}.chips>span{color:var(--text-secondary);font-size:14px;font-weight:750}.chips button{min-height:36px;display:flex;align-items:center;gap:5px;padding:4px 10px;border:1px solid color-mix(in srgb,var(--primary) 34%,var(--border));border-radius:7px;background:var(--primary-soft);color:var(--primary);font-size:14px;font-weight:700}.chips button:hover{border-color:var(--primary)}.chips .clear{border-color:transparent;background:transparent;color:var(--text-muted)}
@media(max-width:520px){.chips{gap:6px}.chips>span{flex:1 0 100%}.chips button{min-height:34px;font-size:13px}}
</style>
