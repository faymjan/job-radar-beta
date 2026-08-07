<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ArrowLeft, Check, Copy, RefreshCw, Search, ShieldCheck, Sparkles, Split, X } from 'lucide-vue-next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getSessionEmail, getSessionRole } from '../../api/client'
import { generateAiOpeningCandidates, generateOpeningCandidates, getOpeningCandidates, reviewOpening } from '../../api/openings'
import type { OpeningCandidate, OpeningReviewStatus } from '../../types'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from './SkeletonList.vue'
import { useUiStore } from '../../stores/ui'

const ui = useUiStore()
const queryClient = useQueryClient()
const isAdmin = getSessionRole() === 'superadmin' && getSessionEmail().trim().toLowerCase() === 'faymeg@qq.com'
const status = ref<OpeningReviewStatus>('candidate')
const keyword = ref('')
const page = ref(1)
const duplicatesOnly = ref(false)
const drafts = reactive<Record<string, { company: string; position: string }>>({})

const query = useQuery({
  queryKey: computed(() => ['opening-review', status.value, keyword.value, page.value, duplicatesOnly.value]),
  queryFn: () => getOpeningCandidates({ status: status.value, keyword: keyword.value, page: page.value, pageSize: 30, duplicatesOnly: duplicatesOnly.value }),
  enabled: isAdmin,
})

const draft = (item: OpeningCandidate) => {
  drafts[item.opening_id] ||= { company: item.company || '', position: item.position || '' }
  return drafts[item.opening_id]
}
const invalidate = () => queryClient.invalidateQueries({ queryKey: ['opening-review'] })
const generateMutation = useMutation({
  mutationFn: () => generateOpeningCandidates(500),
  onSuccess: data => {
    invalidate()
    ui.toast(`已处理 ${data.result.processedRecords} 条招聘信息，新增 ${data.result.newCandidates} 个待审核候选`)
  },
  onError: () => ui.toast('生成候选失败，请稍后重试'),
})
const aiMutation = useMutation({
  mutationFn: () => generateAiOpeningCandidates(30),
  onSuccess: data => {
    invalidate()
    ui.toast(`AI已验证 ${data.result.validResponses} 条响应，新增 ${data.result.newCandidates} 个待审核候选`)
  },
  onError: error => ui.toast(error instanceof Error ? error.message : 'AI提取失败，未写入候选'),
})
const reviewMutation = useMutation({
  mutationFn: ({ item, next }: { item: OpeningCandidate; next: OpeningReviewStatus }) =>
    reviewOpening(item.opening_id, next, draft(item)),
  onSuccess: (_data, variables) => {
    invalidate()
    ui.toast(variables.next === 'verified' ? '岗位与企业字段已核验' : variables.next === 'structured' ? '已确认为单岗位，企业字段继续补全' : variables.next === 'rejected' ? '已驳回候选' : '已退回待审核')
  },
  onError: () => ui.toast('审核保存失败，原状态未改变'),
})
const methodLabel = (method: string) => ({
  classified_atomic: '结构清晰记录',
  delimiter_rule: '明确分隔符拆分',
  whitespace_rule: '空白边界拆分',
  grouped_whitespace_rule: '历史表格分组拆分',
  concatenated_role_rule: '连续职位名拆分',
  ai: 'AI 提取',
  ai_deepseek: 'AI证据提取',
}[method] || method)
</script>

<template>
  <div class="review-page">
    <RouterLink class="back" to="/jobs-next"><ArrowLeft :size="17" />返回岗位库</RouterLink>
    <section v-if="!isAdmin" class="forbidden"><ShieldCheck :size="32" /><h1>仅指定治理管理员可访问</h1></section>
    <template v-else>
      <header class="review-head">
        <div>
          <span>ADMIN · OPENING NORMALIZATION</span>
          <h1>独立岗位拆分审核</h1>
          <p>原始来源记录永不删除；先确认单岗位边界，再持续补齐企业字段。</p>
        </div>
        <div class="head-actions">
          <button class="button ai" :disabled="aiMutation.isPending.value || !query.data.value?.stats.aiAvailable" :title="!query.data.value?.stats.aiAvailable ? '尚未配置AI提取服务' : '只处理规则无法安全拆分的记录'" @click="aiMutation.mutate()">
            <Sparkles :size="17" />{{ aiMutation.isPending.value ? 'AI提取中…' : query.data.value?.stats.aiAvailable ? 'AI处理模糊记录' : 'AI服务未配置' }}
          </button>
          <button class="button generate" :disabled="generateMutation.isPending.value" @click="generateMutation.mutate()">
            <RefreshCw :size="17" />{{ generateMutation.isPending.value ? '正在生成…' : '生成规则候选' }}
          </button>
        </div>
      </header>

      <section class="stats" aria-label="拆分审核统计">
        <article><Split /><span>源记录</span><strong>{{ query.data.value?.stats.recruitmentRecords.toLocaleString() || 0 }}</strong><small>永不删除</small></article>
        <article><RefreshCw /><span>待审核候选</span><strong>{{ query.data.value?.stats.candidates.toLocaleString() || 0 }}</strong><small>不计入岗位数</small></article>
        <article><Check /><span>已结构化</span><strong>{{ query.data.value?.stats.structured.toLocaleString() || 0 }}</strong><small>岗位边界清晰</small></article>
        <article class="verified"><ShieldCheck /><span>字段已核验</span><strong>{{ query.data.value?.stats.verified.toLocaleString() || 0 }}</strong><small>企业字段完整</small></article>
        <article><X /><span>已驳回</span><strong>{{ query.data.value?.stats.rejected.toLocaleString() || 0 }}</strong><small>保留审计记录</small></article>
      </section>

      <aside class="review-note">
        <Copy :size="17" />
        <span><strong>{{ query.data.value?.stats.duplicateGroups.toLocaleString() || 0 }}</strong> 组跨招聘信息疑似重复，涉及 {{ query.data.value?.stats.candidatesInDuplicateGroups.toLocaleString() || 0 }} 个候选；只提示人工比较，不自动合并。</span>
      </aside>

      <section class="controls">
        <div class="tabs" role="tablist" aria-label="审核状态">
          <button v-for="item in ([['candidate','待审核'],['structured','已结构化'],['verified','字段已核验'],['rejected','已驳回']] as const)" :key="item[0]" type="button" :class="{active:status===item[0]}" @click="status=item[0];page=1">{{ item[1] }}</button>
        </div>
        <button type="button" class="duplicate-toggle" :class="{active:duplicatesOnly}" @click="duplicatesOnly=!duplicatesOnly;page=1"><Copy :size="16" />{{ duplicatesOnly ? '查看全部候选' : '只看疑似重复' }}</button>
        <label class="search"><Search :size="17" /><span class="sr-only">搜索候选岗位</span><input v-model="keyword" placeholder="搜索公司、候选岗位或父记录" @change="page=1" /></label>
      </section>

      <SkeletonList v-if="query.isPending.value" />
      <ErrorState v-else-if="query.isError.value" :error="query.error.value" @retry="query.refetch()" />
      <section v-else-if="query.data.value?.items.length" class="candidate-list">
        <article v-for="item in query.data.value.items" :key="item.opening_id" class="candidate">
          <div class="candidate-main">
            <div class="candidate-title">
              <span>{{ item.company }}</span>
              <strong>{{ item.position }}</strong>
              <small>{{ methodLabel(item.extraction_method) }} · 置信度 {{ Math.round(item.confidence * 100) }}%</small>
              <em v-if="(item.duplicate_count || 0) > 1"><Copy :size="13" />疑似同岗位 · {{ item.duplicate_count }} 条</em>
            </div>
            <div class="evidence">
              <span>父招聘信息原文</span>
              <p>{{ item.parent_position }}</p>
              <small>证据片段：{{ item.evidence.quote }} · 字符 {{ item.evidence.start }}–{{ item.evidence.end }}</small>
            </div>
          </div>
          <div class="edit-grid">
            <label>公司<input v-model="draft(item).company" placeholder="公司待补充" /></label>
            <label>独立岗位名称<input v-model="draft(item).position" placeholder="岗位名称待补充" /></label>
          </div>
          <div class="meta">
            <span>{{ item.location || '地点未注明' }}</span><span>{{ item.batch || '批次未注明' }}</span><span>{{ item.parent_record_kind === 'collection' ? '来自多岗位合集' : '来自结构清晰记录' }}</span>
          </div>
          <div class="actions">
            <button v-if="item.review_status !== 'rejected'" class="reject" type="button" :disabled="reviewMutation.isPending.value" @click="reviewMutation.mutate({item,next:'rejected'})"><X :size="16" />驳回</button>
            <button v-if="item.review_status !== 'candidate'" type="button" :disabled="reviewMutation.isPending.value" @click="reviewMutation.mutate({item,next:'candidate'})">退回待审核</button>
            <button v-if="item.review_status !== 'verified'" class="approve" type="button" :disabled="reviewMutation.isPending.value || !draft(item).company.trim() || !draft(item).position.trim()" :title="!draft(item).company.trim() || !draft(item).position.trim() ? '补全公司和岗位名称后才能核验' : undefined" @click="reviewMutation.mutate({item,next:'verified'})"><Check :size="16" />核验为独立岗位</button>
          </div>
        </article>
      </section>
      <section v-else class="empty"><ShieldCheck :size="28" /><h2>当前分类没有候选</h2><p>可以生成下一批候选，或切换其他审核状态。</p></section>

      <nav v-if="query.data.value && query.data.value.totalPages > 1" class="pager" aria-label="审核分页">
        <button :disabled="page<=1" @click="page--">上一页</button><span>{{ page }} / {{ query.data.value.totalPages }}</span><button :disabled="page>=query.data.value.totalPages" @click="page++">下一页</button>
      </nav>
    </template>
  </div>
</template>

<style scoped>
.review-page{max-width:1280px;margin:auto;padding:14px 24px 80px}.back{display:inline-flex;min-height:44px;align-items:center;gap:6px;color:var(--primary);text-decoration:none}.forbidden{margin-top:24px;padding:70px 24px;border:1px solid var(--border);border-radius:10px;background:var(--surface);text-align:center}.forbidden svg{color:var(--primary)}.forbidden h1{margin:10px 0 3px}.forbidden p{margin:0;color:var(--text-muted)}.review-head{display:flex;align-items:end;justify-content:space-between;gap:24px;padding:8px 0 11px;border-bottom:2px solid var(--primary)}.review-head span{color:var(--primary);font-size:9px;font-weight:850;letter-spacing:.13em}.review-head h1{margin:2px 0;color:var(--primary);font-size:24px}.review-head p{margin:0;color:var(--text-muted);font-size:12px}.head-actions{display:flex;gap:8px}.generate,.ai{min-height:44px}.ai{border-color:color-mix(in srgb,var(--primary) 45%,var(--border));background:var(--surface);color:var(--primary)}.stats{display:grid;grid-template-columns:repeat(5,1fr);margin:10px 0;border:1px solid var(--border);border-radius:8px;background:var(--surface)}.stats article{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:7px;padding:9px 12px;border-right:1px solid var(--border)}.stats article:last-child{border-right:0}.stats svg{width:18px;color:var(--primary)}.stats span,.stats small{color:var(--text-muted);font-size:11px}.stats small{display:none}.stats strong{font-size:18px}.stats .verified svg,.stats .verified strong{color:var(--success)}.review-note{min-height:40px;display:flex;align-items:center;gap:8px;margin-bottom:8px;padding:6px 11px;border:1px solid color-mix(in srgb,var(--warning) 35%,var(--border));border-radius:7px;background:color-mix(in srgb,var(--warning) 6%,var(--surface));color:var(--text-secondary);font-size:11px}.review-note svg{flex:0 0 auto;color:var(--warning)}.controls{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:8px}.tabs{display:flex;gap:6px}.tabs button,.pager button,.duplicate-toggle{min-height:44px;padding:0 15px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--text-secondary)}.tabs button.active,.duplicate-toggle.active{border-color:var(--primary);background:var(--primary-soft);color:var(--primary);font-weight:750}.duplicate-toggle{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}.search{width:min(370px,38vw);height:44px;display:flex;align-items:center;gap:8px;padding:0 11px;border:1px solid var(--border);border-radius:8px;background:var(--surface)}.search input{min-width:0;flex:1;border:0;background:transparent;color:var(--text-primary)}.candidate-list{display:grid;gap:8px}.candidate{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(300px,.8fr);gap:10px 16px;padding:13px 14px;border:1px solid var(--border);border-left:4px solid var(--warning);border-radius:8px;background:var(--surface)}.candidate-main{display:grid;grid-template-columns:minmax(180px,.8fr) minmax(0,1.2fr);gap:14px}.candidate-title span,.candidate-title strong,.candidate-title small{display:block}.candidate-title span{color:var(--primary);font-weight:750}.candidate-title strong{margin:3px 0;font-size:16px}.candidate-title em{display:inline-flex;align-items:center;gap:4px;margin-top:6px;padding:3px 6px;border-radius:5px;background:color-mix(in srgb,var(--warning) 12%,var(--surface));color:var(--warning);font-size:10px;font-style:normal;font-weight:700}.candidate-title small,.evidence span,.evidence small{color:var(--text-muted)}.evidence{padding:8px 10px;border-radius:6px;background:var(--surface-subtle)}.evidence p{margin:3px 0;color:var(--text-secondary)}.edit-grid{display:grid;grid-template-columns:.75fr 1.25fr;gap:8px}.edit-grid label{display:grid;gap:4px;color:var(--text-muted);font-size:11px}.edit-grid input{height:44px;padding:0 9px;border:1px solid var(--border);border-radius:6px;background:var(--surface-subtle);color:var(--text-primary)}.meta{display:flex;flex-wrap:wrap;gap:5px}.meta span{padding:3px 6px;border-radius:4px;background:var(--primary-soft);color:var(--primary);font-size:10px}.actions{display:flex;justify-content:end;gap:7px}.actions button{min-height:44px;display:inline-flex;align-items:center;gap:5px;padding:0 12px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--text-secondary)}.actions button:disabled{cursor:not-allowed;opacity:.48}.actions .approve{border-color:var(--success);background:color-mix(in srgb,var(--success) 9%,var(--surface));color:var(--success);font-weight:750}.actions .reject{color:var(--danger)}.empty{padding:70px;text-align:center;color:var(--text-muted)}.empty h2{color:var(--text-primary)}.pager{display:flex;align-items:center;justify-content:center;gap:12px;margin-top:18px}@media(max-width:900px){.head-actions{align-items:stretch;flex-direction:column}.controls{align-items:stretch;flex-wrap:wrap}.search{width:100%}}@media(max-width:800px){.review-page{padding:10px 12px 80px}.review-head{align-items:stretch;flex-direction:column}.head-actions{display:grid;grid-template-columns:1fr 1fr}.stats{grid-template-columns:1fr 1fr;border:0;gap:7px;background:transparent}.stats article{grid-template-columns:auto 1fr;padding:9px;border:1px solid var(--border);border-radius:7px;background:var(--surface)}.stats article:last-child{border-right:1px solid var(--border)}.stats svg{grid-row:1/3}.stats strong{font-size:18px}.controls{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:stretch}.tabs{grid-column:1/-1;overflow:auto}.search{width:100%}.candidate{grid-template-columns:1fr}.candidate-main{grid-template-columns:1fr}.edit-grid{grid-template-columns:1fr}.actions{justify-content:stretch}.actions button{flex:1;justify-content:center}}@media(max-width:430px){.stats{gap:7px}.stats article{padding:9px}.stats svg{width:17px}.stats strong{font-size:18px}.actions{flex-direction:column}}
</style>
