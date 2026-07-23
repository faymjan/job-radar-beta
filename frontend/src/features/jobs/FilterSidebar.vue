<script setup lang="ts">
import type { JobFilterOptions, JobFilters } from '../../types'

const props = defineProps<{ modelValue: JobFilters; options?: JobFilterOptions; isAdmin?: boolean; isVip?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [JobFilters] }>()
const set = (key: keyof JobFilters, value: string) => emit('update:modelValue', { ...props.modelValue, [key]: value, page: 1 })
const clear = () => emit('update:modelValue', { page: 1, pageSize: props.modelValue.pageSize, sort: 'recommended', scope: 'opportunities' })
</script>

<template>
  <aside class="filters" aria-label="筛选招聘信息">
    <div class="head">
      <div><span>多条件筛选</span><h2>筛选条件</h2></div>
      <button type="button" @click="clear">清除</button>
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
        <label>工作地点<input class="field" :value="modelValue.location" placeholder="城市或地区" @change="set('location', ($event.target as HTMLInputElement).value)"></label>
        <label>招聘批次<select class="field" :value="modelValue.batch" @change="set('batch', ($event.target as HTMLSelectElement).value)"><option value="">全部批次</option><option v-for="item in (options?.batches || [])" :key="item" :value="item">{{ item }}</option></select></label>
        <label>招聘对象<select class="field" :value="modelValue.jiebie" @change="set('jiebie', ($event.target as HTMLSelectElement).value)"><option value="">全部对象</option><option v-for="year in (options?.recruitmentTargets || [])" :key="year" :value="String(year)">{{ year }} 届</option></select></label>
        <label>薪资关键词<input class="field" :value="modelValue.salary" placeholder="15K、面议" @change="set('salary', ($event.target as HTMLInputElement).value)"></label>
        <label>学历要求<input class="field" :value="modelValue.education" placeholder="本科、硕士" @change="set('education', ($event.target as HTMLInputElement).value)"></label>
        <label>用工类型<input class="field" :value="modelValue.employment_type" placeholder="全职、实习" @change="set('employment_type', ($event.target as HTMLInputElement).value)"></label>
      </div>
    </section>

    <section>
      <h3>进度与优先级</h3>
      <div class="field-grid">
        <label>截止时间<select class="field" :value="modelValue.deadline_status" @change="set('deadline_status', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="CLOSING_SOON">3天内截止</option><option value="ROLLING">长期有效</option><option value="UNKNOWN">截止待确认</option><option value="EXPIRED">已截止</option></select></label>
        <label>投递状态<select class="field" :value="modelValue.app_status" @change="set('app_status', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="none">未投递</option><option value="intended">想投</option><option value="applied">已投递</option><option value="written">笔试</option><option value="interview">面试</option><option value="offer">Offer</option></select></label>
      </div>
    </section>

    <section v-if="isAdmin" class="admin-only">
      <h3>管理员</h3>
      <label>数据源<select class="field" :value="modelValue.source" @change="set('source', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="ncss">国家大学生就业服务平台</option><option value="wps_summary">WPS·求职信息汇总</option><option value="td1">腾讯文档·2027校招</option><option value="td_spring26">腾讯文档·2026春招</option><option value="wps_foreign_june">WPS·外企六月</option><option value="fs24">飞书·24–26届</option><option value="xiaolin">飞书·小林岗位表</option><option value="td4">腾讯文档·2027秋招</option><option value="wps_foreign_july">WPS·外企七月</option></select></label>
    </section>
  </aside>
</template>

<style scoped>
.filters { position: sticky; top: 80px; max-height: calc(100vh - 96px); overflow: auto; padding: 0 16px 16px; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 5px 18px color-mix(in srgb, var(--text-primary) 5%, transparent); }
.head { position: sticky; z-index: 2; top: 0; display: flex; align-items: center; justify-content: space-between; margin: 0 -16px; padding: 15px 16px 13px; background: var(--surface); border-bottom: 1px solid var(--border); }
.head span { display: block; color: var(--primary); font-size: 9px; font-weight: 850; letter-spacing: .12em; }
.head h2 { margin: 1px 0 0; font-size: 16px; }
.head button { min-width: 44px; min-height: 44px; border: 0; background: transparent; color: var(--primary); font-weight: 700; }
section { padding-top: 15px; }
section + section { margin-top: 5px; border-top: 1px solid var(--border); }
section h3 { margin: 0 0 10px; color: var(--text-muted); font-size: 10px; font-weight: 800; letter-spacing: .08em; }
.field-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 11px 12px; }
label { display: grid; gap: 5px; margin: 0; color: var(--text-secondary); font-size: 12px; font-weight: 650; }
.field { height: 44px; padding: 0 10px; }
.admin-only { padding-bottom: 1px; }
@media(max-width:520px) { .field-grid { grid-template-columns: 1fr; } }
</style>
