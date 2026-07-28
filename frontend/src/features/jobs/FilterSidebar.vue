<script setup lang="ts">
import type { JobFilterOptions, JobFilters } from '../../types'
import LocationMultiSelect from './LocationMultiSelect.vue'

const props = defineProps<{ modelValue: JobFilters; options?: JobFilterOptions; isVip?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [JobFilters] }>()
const set = (key: keyof JobFilters, value: string) => emit('update:modelValue', { ...props.modelValue, [key]: value, page: 1 })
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
        <label>公司<input class="field" :value="modelValue.company" placeholder="公司名称" @change="set('company', ($event.target as HTMLInputElement).value)"></label>
      </div>
    </section>

    <section>
      <h3>公司与招聘条件</h3>
      <div class="field-grid">
        <label>所属行业<select class="field" :value="modelValue.industry" @change="set('industry', ($event.target as HTMLSelectElement).value)"><option value="">全部行业</option><option v-for="item in (options?.industries || [])" :key="item" :value="item">{{ item }}</option></select></label>
        <label>企业性质<select class="field" :value="modelValue.company_nature" @change="set('company_nature', ($event.target as HTMLSelectElement).value)"><option value="">全部性质</option><option v-for="item in (options?.companyNatures || [])" :key="item" :value="item">{{ item }}</option></select></label>
        <LocationMultiSelect class="wide" :model-value="modelValue.location" @update:model-value="set('location', $event)" />
        <label>招聘批次<select class="field" :value="modelValue.batch" @change="set('batch', ($event.target as HTMLSelectElement).value)"><option value="">全部批次</option><option v-for="item in (options?.batches || [])" :key="item" :value="item">{{ item }}</option></select></label>
        <label>招聘对象<select class="field" :value="modelValue.jiebie" @change="set('jiebie', ($event.target as HTMLSelectElement).value)"><option value="">全部对象</option><option v-for="year in (options?.recruitmentTargets || [])" :key="year" :value="String(year)">{{ year }} 届</option></select></label>
        <label>求职阶段<select class="field" :value="modelValue.audience" @change="set('audience', ($event.target as HTMLSelectElement).value)"><option value="">不限阶段</option><option value="student">在校生</option><option value="fresh">应届生</option><option value="previous">往届生</option></select></label>
        <label>远程方式<select class="field" :value="modelValue.remote" @change="set('remote', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="true">远程或混合办公</option></select></label>
        <label>薪资信息<select class="field" :value="modelValue.salary" @change="set('salary', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="K">已公开 K 薪资</option><option value="万">已公开万元薪资</option><option value="面议">面议</option></select></label>
        <label>学历要求<select class="field" :value="modelValue.education" @change="set('education', ($event.target as HTMLSelectElement).value)"><option value="">不限学历</option><option value="大专">大专</option><option value="本科">本科</option><option value="硕士">硕士</option><option value="博士">博士</option></select></label>
        <label>经验要求<select class="field" :value="modelValue.experience" @change="set('experience', ($event.target as HTMLSelectElement).value)"><option value="">不限经验</option><option value="不限">经验不限</option><option value="应届">接受应届</option><option value="1年">1 年</option><option value="3年">3 年</option><option value="5年">5 年</option></select></label>
        <label>用工类型<select class="field" :value="modelValue.employment_type" @change="set('employment_type', ($event.target as HTMLSelectElement).value)"><option value="">不限类型</option><option value="全职">全职</option><option value="实习">实习</option></select></label>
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
label { display: grid; gap: 5px; margin: 0; color: var(--text-secondary); font-size: 12px; font-weight: 650; }
.field { height: 44px; padding: 0 10px; }
.admin-only { padding-bottom: 1px; }
@media(max-width:520px) { .field-grid { grid-template-columns: 1fr; } }
.head span{font-size:13px}.head h2{font-size:20px}.head button,section h3,label{font-size:15px}.field{font-size:15px}
</style>
