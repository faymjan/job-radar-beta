<script setup lang="ts">
import type{JobFilters}from'../../types';
const props=defineProps<{modelValue:JobFilters}>();const emit=defineEmits<{'update:modelValue':[JobFilters]}>();
const set=(key:keyof JobFilters,value:string)=>emit('update:modelValue',{...props.modelValue,[key]:value,page:1});
</script>
<template><aside class="filters" aria-label="筛选职位"><div class="head"><h2>筛选职位</h2><button type="button" @click="$emit('update:modelValue',{page:1,pageSize:modelValue.pageSize,sort:'recommended'})">清除全部</button></div>
<label>公司<input class="field" :value="modelValue.company" placeholder="公司名称" @change="set('company',($event.target as HTMLInputElement).value)"/></label>
<label>地点<input class="field" :value="modelValue.location" placeholder="城市或地区" @change="set('location',($event.target as HTMLInputElement).value)"/></label>
<label>岗位方向<input class="field" :value="modelValue.position" placeholder="岗位或技能" @change="set('position',($event.target as HTMLInputElement).value)"/></label>
<label>届别<input class="field" :value="modelValue.jiebie" placeholder="例如 2027" @change="set('jiebie',($event.target as HTMLInputElement).value)"/></label>
<label>推荐级别<select class="field" :value="modelValue.rec_level" @change="set('rec_level',($event.target as HTMLSelectElement).value)"><option value="">不限</option><option>优先投递</option><option>值得尝试</option><option>作为备选</option><option>待核验</option></select></label>
<label>截止状态<select class="field" :value="modelValue.deadline_status" @change="set('deadline_status',($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="CLOSING_SOON">3天内截止</option><option value="ROLLING">长期有效</option><option value="UNKNOWN">截止未知</option><option value="EXPIRED">已截止</option></select></label>
<label>投递状态<select class="field" :value="modelValue.app_status" @change="set('app_status',($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="none">未投递</option><option value="intended">想投</option><option value="applied">已投递</option><option value="written">笔试</option><option value="interview">面试</option><option value="offer">Offer</option></select></label>
<label>信息来源<select class="field" :value="modelValue.source" @change="set('source',($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="td1">腾讯文档</option><option value="td4">腾讯文档·秋招</option><option value="fs24">飞书校招</option><option value="xiaolin">小林岗位表</option></select></label>
</aside></template>
<style scoped>.filters{position:sticky;top:88px;max-height:calc(100vh - 112px);overflow:auto;padding:16px;background:var(--surface);border:1px solid var(--border);border-radius:10px}.head{display:flex;align-items:center;justify-content:space-between;margin-bottom:16px}.head h2{font-size:16px;margin:0}.head button{min-height:44px;border:0;background:transparent;color:var(--primary)}label{display:grid;gap:5px;margin:12px 0;color:var(--text-secondary);font-size:12px}</style>
