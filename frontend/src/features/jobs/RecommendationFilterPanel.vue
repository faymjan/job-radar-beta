<script setup lang="ts">
import type { RecommendationFilters } from '../../types'

const props = defineProps<{ modelValue: RecommendationFilters }>()
const emit = defineEmits<{ 'update:modelValue': [RecommendationFilters] }>()
const set = (key: keyof RecommendationFilters, value: string) => emit('update:modelValue', {
  ...props.modelValue,
  [key]: value,
  page: 1,
})
const clear = () => emit('update:modelValue', { page: 1, pageSize: props.modelValue.pageSize })
</script>

<template>
  <aside class="recommend-filters" aria-label="筛选推荐结果">
    <div class="filter-head">
      <div><span>FILTER</span><h2>筛选推荐</h2><p>所有条件集中在这里，列表会即时预览结果。</p></div>
      <button type="button" @click="clear">清除</button>
    </div>
    <section>
      <h3>公司与岗位</h3>
      <div class="field-grid">
        <label>公司<input class="field" :value="modelValue.company" placeholder="公司名称" @change="set('company', ($event.target as HTMLInputElement).value.trim())"></label>
        <label>岗位<input class="field" :value="modelValue.position" placeholder="岗位名称或方向" @change="set('position', ($event.target as HTMLInputElement).value.trim())"></label>
        <label class="wide">地点<input class="field" :value="modelValue.location" placeholder="城市或地区" @change="set('location', ($event.target as HTMLInputElement).value.trim())"></label>
      </div>
    </section>
    <section>
      <h3>推荐与进度</h3>
      <div class="field-grid">
        <label>匹配建议
          <select class="field" :value="modelValue.rec_level" @change="set('rec_level', ($event.target as HTMLSelectElement).value)">
            <option value="">全部建议</option><option>优先投递</option><option>值得尝试</option><option>作为备选</option><option value="待核验">信息不足</option><option>不建议</option>
          </select>
        </label>
        <label>截止状态
          <select class="field" :value="modelValue.deadline_status" @change="set('deadline_status', ($event.target as HTMLSelectElement).value)">
            <option value="">全部状态</option><option value="OPEN">开放中</option><option value="CLOSING_SOON">即将截止</option><option value="DUE_TODAY">今日截止</option><option value="ROLLING">长期有效</option><option value="UNKNOWN">截止时间未公开</option>
          </select>
        </label>
        <label class="wide">投递进度
          <select class="field" :value="modelValue.app_status" @change="set('app_status', ($event.target as HTMLSelectElement).value)">
            <option value="">全部进度</option><option value="none">未投递</option><option value="intended">想投</option><option value="applied">已投递</option><option value="written">笔试</option><option value="interview">面试</option><option value="offer">Offer</option>
          </select>
        </label>
      </div>
    </section>
  </aside>
</template>

<style scoped>
.recommend-filters { display: grid; gap: 15px; padding: 3px 0 0; background: var(--surface); }
.filter-head { display: flex; align-items: center; justify-content: space-between; padding-bottom: 12px; border-bottom: 1px solid var(--border); }
.filter-head span { display: block; color: var(--violet); font-size: 9px; font-weight: 900; letter-spacing: .14em; }
.filter-head h2 { margin: 1px 0 0; font-size: 16px; }
.filter-head p { margin: 4px 0 0; color: var(--text-muted); font-size: 11px; }
.filter-head button { min-width: 44px; min-height: 44px; border: 0; background: transparent; color: var(--primary); font-weight: 700; }
section + section { padding-top: 15px; border-top: 1px solid var(--border); }
h3 { margin: 0 0 10px; color: var(--text-muted); font-size: 10px; font-weight: 850; letter-spacing: .08em; }
.field-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
label { display: grid; gap: 5px; color: var(--text-secondary); font-size: 12px; font-weight: 700; }
label.wide { grid-column: 1 / -1; }
.field { background: var(--surface-subtle); }
@media(max-width:520px) { .field-grid { grid-template-columns: 1fr; }.field-grid label.wide { grid-column: auto; } }
</style>
