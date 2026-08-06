<script setup lang="ts">
import type { JobFilterOptions, JobFilters } from '../../types'
import LocationMultiSelect from './LocationMultiSelect.vue'
import RecruitmentTargetMultiSelect from './RecruitmentTargetMultiSelect.vue'
import CanonicalEmployerSelect from './CanonicalEmployerSelect.vue'

const props = defineProps<{ modelValue: JobFilters; options?: JobFilterOptions; isVip?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [JobFilters] }>()
const set = (key: keyof JobFilters, value: string) => emit('update:modelValue', { ...props.modelValue, [key]: value, page: 1 })
const selectedValues = (key: keyof JobFilters) => String(props.modelValue[key] || '').split(',').filter(Boolean)
const toggle = (key: keyof JobFilters, value: string, checked: boolean) => {
  const values = selectedValues(key).filter(item => item !== value)
  if (checked) values.push(value)
  set(key, values.join(','))
}
const clear = () => emit('update:modelValue', { page: 1, pageSize: props.modelValue.pageSize, sort: 'quality', scope: 'opportunities' })
</script>

<template>
  <aside class="filters" aria-label="筛选招聘信息">
    <div class="head">
      <div><span>多条件筛选</span><h2>筛选条件</h2></div>
      <button type="button" @click="clear">一键重置</button>
    </div>

    <section>
      <h3>公司与岗位</h3>
      <div class="field-grid">
        <label>岗位名称<input class="field" :value="modelValue.position" placeholder="产品经理、AI 算法" @change="set('position', ($event.target as HTMLInputElement).value)"></label>
        <label>公司文本搜索<input class="field" :value="modelValue.company" placeholder="来源名称文本" @change="set('company', ($event.target as HTMLInputElement).value)"></label>
        <CanonicalEmployerSelect class="wide" :model-value="modelValue.canonical_employer_id" @update:model-value="set('canonical_employer_id', $event)" />
        <label class="wide">招聘组织<select class="field" :value="modelValue.recruiting_organization_id" @change="set('recruiting_organization_id', ($event.target as HTMLSelectElement).value)"><option value="">全部招聘组织</option><option v-for="item in (options?.recruitingOrganizations || [])" :key="item.value" :value="item.value">{{ item.label }} · {{ item.canonical_employer_name }}（{{ item.count }}）</option></select></label>
      </div>
    </section>

    <section>
      <h3>公司与招聘条件</h3>
      <div class="field-grid">
        <fieldset class="nature-options wide">
          <legend>企业性质</legend>
          <label v-for="item in (options?.enterpriseNatures || [])" :key="item.value">
            <input type="checkbox" :checked="selectedValues('enterprise_nature').includes(item.value)"
              @change="toggle('enterprise_nature', item.value, ($event.target as HTMLInputElement).checked)" />
            <span>{{ item.label }}</span><small>{{ item.count.toLocaleString() }}</small>
          </label>
        </fieldset>
        <LocationMultiSelect
          class="wide"
          :model-value="modelValue.location"
          allow-nationwide
          @update:model-value="set('location', $event)"
        />
        <label>毕业届别<select class="field" :value="modelValue.jiebie" @change="set('jiebie', ($event.target as HTMLSelectElement).value)"><option value="">不限届别</option><option v-for="year in (options?.recruitmentTargets || [])" :key="year" :value="String(year)">{{ year }} 届</option></select></label>
        <RecruitmentTargetMultiSelect
          :model-value="modelValue.audience"
          :options="options?.audienceOptions || []"
          @update:model-value="set('audience', $event)"
        />
        <label>更新时间<select class="field" :value="modelValue.updated" @change="set('updated', ($event.target as HTMLSelectElement).value)"><option value="">不限时间</option><option value="1">24 小时内</option><option value="7">7 天内</option><option value="30">30 天内</option></select></label>
      </div>
    </section>

    <section>
      <h3>进度与优先级</h3>
      <div class="field-grid">
        <label>截止时间<select class="field" :value="modelValue.deadline_status" @change="set('deadline_status', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="CLOSING_SOON">3天内截止</option><option value="ROLLING">官方明确长期有效</option><option value="UNKNOWN">截止待确认</option><option value="EXPIRED">已截止</option></select></label>
        <label>投递状态<select class="field" :value="modelValue.app_status" @change="set('app_status', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="none">未投递</option><option value="intended">想投</option><option value="applied">已投递</option><option value="written">笔试</option><option value="interview">面试</option><option value="offer">Offer</option></select></label>
      </div>
    </section>

  </aside>
</template>

<style scoped>
.filters { position: sticky; top: 80px; max-height: calc(100vh - 96px); overflow: auto; padding: 0 16px 16px; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 5px 18px color-mix(in srgb, var(--text-primary) 5%, transparent); }
.head { position: sticky; z-index: 2; top: 0; display: flex; align-items: center; justify-content: space-between; margin: 0 -16px; padding: 15px 16px 13px; background: var(--surface); border-bottom: 1px solid var(--border); }
.head span { display: block; color: var(--primary); font-size: 9px; font-weight: 850; letter-spacing: 0; }
.head h2 { margin: 1px 0 0; font-size: 16px; }
.head button { min-width: 44px; min-height: 44px; border: 0; background: transparent; color: var(--primary); font-weight: 700; }
section { padding-top: 15px; }
section + section { margin-top: 5px; border-top: 1px solid var(--border); }
section h3 { margin: 0 0 10px; color: var(--text-muted); font-size: 10px; font-weight: 800; letter-spacing: 0; }
.field-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 11px 12px; }
.wide { grid-column: 1 / -1; }
.nature-options{display:flex;flex-wrap:wrap;gap:7px;margin:0;padding:9px;border:1px solid var(--border);border-radius:7px}.nature-options legend{padding:0 4px;color:var(--text-secondary);font-size:15px;font-weight:650}.nature-options label{min-height:34px;display:flex;align-items:center;gap:5px;padding:4px 7px;border-radius:5px;background:var(--surface-subtle)}.nature-options label:has(input:checked){background:var(--primary-soft);color:var(--primary)}.nature-options input{accent-color:var(--primary)}.nature-options small{color:var(--text-muted);font-size:12px}
label { display: grid; gap: 5px; margin: 0; color: var(--text-secondary); font-size: 12px; font-weight: 650; }
.field { height: 44px; padding: 0 10px; }
.admin-only { padding-bottom: 1px; }
@media(max-width:520px) { .field-grid { grid-template-columns: 1fr; } }
.head span{font-size:13px}.head h2{font-size:20px}.head button,section h3,label{font-size:15px}.field{font-size:15px}
</style>
