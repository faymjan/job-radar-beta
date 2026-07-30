<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { AlertTriangle, Ban, BellRing, Bot, Check, ChevronRight, Clock3, Compass, MapPin, MessageCircle, Search, Send, SlidersHorizontal, Target, ThumbsDown, X } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import type { ApplicationStatus, Job, ProbabilityEstimate, RecommendationChatResponse, RecommendationFilters, RecommendationMode, RecommendationsResponse } from '../../types'
import { createApplication, getJob, getNotificationPreferences, getRecommendationChat, getRecommendations, respondToRecommendationProposal, saveNotificationPreferences, sendJobFeedback, sendRecommendationMessage, updateApplication, updateRecommendationMode } from '../../api/jobs'
import { getSessionRole, isVipSession } from '../../api/client'
import { useUiStore } from '../../stores/ui'
import RecommendationFilterPanel from './RecommendationFilterPanel.vue'
import ApplicationStatusMenu from './ApplicationStatusMenu.vue'
import JobDetailPanel from './JobDetailPanel.vue'
import Pagination from './Pagination.vue'
import SkeletonList from './SkeletonList.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import VipAccessPanel from '../../components/ui/VipAccessPanel.vue'
import { displayCompanyName, displayPositionTitle, evidenceItems, recommendationGroupInfo } from './presentation'

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const ui = useUiStore()
const isAdmin = ['admin', 'superadmin'].includes(getSessionRole())
const isVip = isVipSession()
const filterOpen = ref(false)
const chatOpen = ref(typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? !window.matchMedia('(max-width: 900px)').matches : true)
const chatDraft = ref('')
const filters = ref<RecommendationFilters>({
  keyword: String(route.query.keyword || ''),
  company: String(route.query.company || ''),
  location: String(route.query.location || ''),
  position: String(route.query.position || ''),
  rec_level: String(route.query.rec_level || ''),
  deadline_status: String(route.query.deadline_status || ''),
  app_status: String(route.query.app_status || ''),
  group: String(route.query.group || ''),
  page: Number(route.query.page || 1),
  pageSize: Number(route.query.pageSize || route.query.page_size || 20),
  selected: String(route.query.selected || ''),
})
const searchDraft = ref(filters.value.keyword || '')
const selectedId = computed(() => filters.value.selected || '')
const activeCount = computed(() => ['keyword','company','location','position','rec_level','deadline_status','app_status','group']
  .filter(key => filters.value[key as keyof RecommendationFilters]).length)
const clean = (value: RecommendationFilters) => Object.fromEntries(Object.entries(value).filter(([, item]) => item !== '' && item != null))
const syncRoute = () => router.replace({ query: clean(filters.value) })
watch(filters, syncRoute, { deep: true })

let searchTimer: number | undefined
watch(searchDraft, value => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => { filters.value = { ...filters.value, keyword: value.trim(), page: 1 } }, 350)
})

const recommendations = useQuery({
  queryKey: computed(() => ['recommendations', filters.value]),
  queryFn: ({ signal }) => getRecommendations(filters.value, signal),
  enabled: isVip,
})
const recommendationChat = useQuery({
  queryKey: ['recommendation-chat'],
  queryFn: ({ signal }) => getRecommendationChat(signal),
  enabled: isVip,
})
const chatMessages = computed(() => recommendationChat.data.value?.messages || [])
const recentMessages = computed(() => chatMessages.value.slice(-6))
const lastAssistant = computed(() => [...chatMessages.value].reverse().find(message => message.role === 'assistant'))
const pendingProposal = computed(() => recommendationChat.data.value?.preferences?.pendingProposal || recommendationChat.data.value?.proposal || null)
const displayProposalValue = (value: unknown) => {
  if (Array.isArray(value)) return value.join('、')
  if (value && typeof value === 'object') return Object.entries(value as Record<string, unknown>).map(([key, item]) => `${key}：${String(item)}`).join('；')
  if (typeof value === 'boolean') return value ? '愿意 / 接受' : '不愿意 / 不接受'
  return String(value ?? '')
}
const chatMutation = useMutation({
  mutationFn: (message: string) => sendRecommendationMessage(message),
  onSuccess: data => {
    queryClient.setQueryData<RecommendationChatResponse>(['recommendation-chat'], data)
    chatDraft.value = ''
    ui.toast('已整理为待确认的画像调整')
  },
  onError: () => ui.toast('暂时无法理解这条要求，请稍后再试'),
})
const proposalMutation = useMutation({
  mutationFn: (action: 'confirm' | 'reject') => respondToRecommendationProposal(action),
  onSuccess: (data, action) => {
    queryClient.setQueryData<RecommendationChatResponse>(['recommendation-chat'], data)
    if (action === 'confirm') {
      filters.value = { ...filters.value, page: 1, selected: '' }
      queryClient.invalidateQueries({ queryKey: ['recommendations'] })
      ui.toast('画像调整已确认，推荐正在更新')
    } else ui.toast('本次调整已取消，画像保持不变')
  },
  onError: () => ui.toast('暂时无法处理这次调整，请稍后重试'),
})
const strategy = computed(() => recommendations.data.value?.recommendationStrategy)
const modeLabel = (mode?: RecommendationMode) => ({ AI_DISCOVERY: '采用 AI 探索', HYBRID: 'AI 与我的意向结合', USER_INTENT: '按我的意向推荐' }[mode || 'AI_DISCOVERY'])
const modeMutation = useMutation({
  mutationFn: (mode: RecommendationMode) => updateRecommendationMode(mode),
  onSuccess: (_data, mode) => {
    queryClient.invalidateQueries({ queryKey: ['recommendations'] })
    ui.toast(`${modeLabel(mode)}已保存，后续推荐将按此策略排序`)
  },
  onError: () => ui.toast('推荐策略保存失败，请稍后重试'),
})
const submitPreference = (suggestion = '') => {
  const message = (suggestion || chatDraft.value).trim()
  if (message.length < 2 || chatMutation.isPending.value) return
  chatMutation.mutate(message)
}
const preferenceSuggestions = ['福利好、少加班', '杭州的产品或数据岗位', '喜欢高频沟通和跨部门协调，风险偏好平衡']
const recommendationGroups = [
  { value: '', label: '全部适合' },
  { value: 'today_new', label: '今日新增' },
  { value: 'high_match', label: '高匹配' },
  { value: 'worth_trying', label: '值得尝试' },
  { value: 'insufficient_information', label: '信息不足但可能适合' },
  { value: 'saved', label: '已收藏' },
]
const notificationQuery = useQuery({
  queryKey: ['notification-preferences'],
  queryFn: ({ signal }) => getNotificationPreferences(signal),
  enabled: isVip,
})
const notificationMutation = useMutation({
  mutationFn: (enabled: boolean) => {
    const current = notificationQuery.data.value?.preferences
    if (!current) throw new Error('notification preferences unavailable')
    return saveNotificationPreferences({ ...current, dailyRecommendationsEnabled: enabled })
  },
  onSuccess: data => {
    queryClient.setQueryData(['notification-preferences'], data)
    ui.toast(data.preferences.dailyRecommendationsEnabled ? '每日站内推荐已开启' : '每日站内推荐已关闭')
  },
  onError: () => ui.toast('每日推荐设置保存失败'),
})
const detail = useQuery({
  queryKey: computed(() => ['job', selectedId.value]),
  queryFn: ({ signal }) => getJob(selectedId.value, signal),
  enabled: computed(() => isVip && !!selectedId.value),
})

const patchStatus = (jobId: string, status: ApplicationStatus) => queryClient.setQueriesData<RecommendationsResponse>(
  { queryKey: ['recommendations'] },
  old => old ? { ...old, items: old.items.map(job => job.job_id === jobId ? { ...job, applicationStatus: status } : job) } : old,
)
const statusMutation = useMutation({
  mutationFn: ({ id, status }: { id: string; status: ApplicationStatus }) => updateApplication(id, { status }),
  onMutate: async value => {
    await queryClient.cancelQueries({ queryKey: ['recommendations'] })
    const previous = queryClient.getQueriesData<RecommendationsResponse>({ queryKey: ['recommendations'] })
    patchStatus(value.id, value.status)
    return { previous }
  },
  onError: (_error, _value, context) => {
    context?.previous.forEach(([key, data]) => queryClient.setQueryData(key, data))
    ui.toast('状态更新失败，已恢复原状态')
  },
  onSuccess: () => {
    queryClient.invalidateQueries({ queryKey: ['job', selectedId.value] })
    ui.toast('投递状态已更新')
  },
})
const feedbackMutation = useMutation({
  mutationFn: ({ jobId, outcome }: { jobId: string; outcome: 'not_interested' | 'rejected' }) => sendJobFeedback(jobId, outcome),
  onSuccess: (_data, variables) => {
    queryClient.invalidateQueries({ queryKey: ['recommendations'] })
    ui.toast(variables.outcome === 'rejected' ? '已记录投递未通过，后续会降低相似岗位权重' : '已记录不感兴趣，后续会减少相似岗位')
  },
  onError: () => ui.toast('反馈保存失败，请稍后重试'),
})

const score = (job: Job) => typeof job.match?.fit_estimate?.point === 'number'
  ? Math.round(job.match.fit_estimate.point)
  : typeof job.match?.overall_score === 'number' ? Math.round(job.match.overall_score) : null
const scoreTone = (job: Job) => (score(job) || 0) >= 75 ? 'high' : (score(job) || 0) >= 55 ? 'medium' : 'low'
const reason = (job: Job) => job.match?.reasons?.[0] || job.match?.capability_evidence?.provided_facts?.[0] || '暂无明确优势证据'
const risk = (job: Job) => job.match?.gaps?.[0] || job.match?.capability_evidence?.ai_inferred?.[0] || '暂无明显风险项'
const nextAction = (job: Job) => job.match?.next_actions?.[0] || '阅读完整职位信息后决定是否投递'
const reasonFacts = (job: Job) => evidenceItems(reason(job)).slice(0, 3)
const riskFacts = (job: Job) => evidenceItems(risk(job)).slice(0, 2)
const targetLabel = (job: Job) => ({
  verified: '岗位',
  structured: '企业字段未完整公开',
  source_extracted: '合集内定位',
  verified_record: '明确岗位',
  pending_split: '岗位范围待细分',
  unpublished: '详见公开招聘页',
}[job.opening_quality || 'verified_record'])
const deadline = (job: Job) => ({ OPEN:'开放中', CLOSING_SOON:'即将截止', DUE_TODAY:'今日截止', ROLLING:'长期有效', UNKNOWN:'待确认' }[job.deadline_status || ''] || job.deadline_status || '待确认')
const probabilityText = (estimate?: ProbabilityEstimate) => estimate?.available ? `${estimate.low}%–${estimate.high}%` : estimate?.message || '信息不足'
const target = (job: Job) => [job.batch, job.jiebie_years?.length ? `${job.jiebie_years.join(' / ')} 届` : ''].filter(Boolean).join(' · ')
const readiness = computed(() => ({ ready: '已可开始推荐', improvable: '已可开始推荐', exploring: '低置信度探索中', insufficient: '补充学校和专业后可开始推荐' }[recommendations.data.value?.profileBasis?.readiness || 'insufficient']))
const dimensionLabel = (key: string) => ({ careerSuitability: '职业适合度', userIntent: '用户意愿度', feasibility: '现实可行性', jobMatch: '岗位匹配度', confidence: '信息置信度' }[key] || key)
const selectJob = (job: Job) => {
  if (matchMedia('(max-width: 900px)').matches) router.push(`/jobs-next/job/${encodeURIComponent(job.job_id)}`)
  else filters.value = { ...filters.value, selected: job.job_id }
}
const prefetch = (job: Job) => queryClient.prefetchQuery({ queryKey: ['job', job.job_id], queryFn: ({ signal }) => getJob(job.job_id, signal), staleTime: 60_000 })
const closeDetail = () => { filters.value = { ...filters.value, selected: '' } }
const setFilters = (value: RecommendationFilters) => { filters.value = { ...value, selected: filters.value.selected } }
const clear = () => { filters.value = { page: 1, pageSize: filters.value.pageSize }; searchDraft.value = '' }
const onPage = (page: number) => { filters.value = { ...filters.value, page }; document.querySelector('#recommend-results')?.scrollIntoView() }
const intend = async () => { if (selectedId.value) { await createApplication(selectedId.value); patchStatus(selectedId.value, 'intended'); queryClient.invalidateQueries({ queryKey: ['job', selectedId.value] }); ui.toast('已加入想投') } }
const saveNote = async (note: string) => { await updateApplication(selectedId.value, { note }); queryClient.invalidateQueries({ queryKey: ['job', selectedId.value] }); ui.toast('备注已保存') }
const external = () => sessionStorage.setItem('lastExternalJob', selectedId.value)
const confirmExternal = () => {
  if (document.visibilityState !== 'visible') return
  const id = sessionStorage.getItem('lastExternalJob')
  if (!id) return
  sessionStorage.removeItem('lastExternalJob')
  ui.toast('刚才是否完成了投递？', () => statusMutation.mutate({ id, status: 'applied' }), '标记为已投递')
}

onMounted(() => document.addEventListener('visibilitychange', confirmExternal))
onBeforeUnmount(() => { window.clearTimeout(searchTimer); document.removeEventListener('visibilitychange', confirmExternal) })
</script>

<template>
  <div class="recommend-page">
    <h1 class="sr-only">VIP 岗位精选</h1>

    <VipAccessPanel v-if="!isVip" />
    <template v-else>

    <section class="ai-concierge" :class="{ open: chatOpen }" aria-label="AI 岗位精选助手">
      <header>
        <span class="bot-mark"><Bot :size="18" /></span>
        <div>
          <strong>AI 精选助手</strong>
          <small>{{ lastAssistant?.content || '告诉我城市、方向、福利和工作节奏，我会更新筛选并持续记住你的偏好。' }}</small>
        </div>
        <button type="button" :aria-expanded="chatOpen" @click="chatOpen = !chatOpen">
          <MessageCircle :size="16" />{{ chatOpen ? '收起对话' : '继续对话' }}
        </button>
      </header>
      <div v-if="chatOpen" class="chat-body">
        <div v-if="recentMessages.length" :class="['chat-history', { scrollable: recentMessages.length > 3 }]" aria-live="polite">
          <p v-for="message in recentMessages" :key="message.message_id" :class="message.role">
            <b>{{ message.role === 'user' ? '我' : 'AI' }}</b><span>{{ message.content }}</span>
          </p>
        </div>
        <section v-if="pendingProposal" class="proposal-review" aria-label="待确认的画像调整">
          <header><strong>准备调整的画像字段</strong><small>确认前不会写入画像</small></header>
          <div v-if="pendingProposal.changes.length" class="proposal-changes">
            <span v-for="change in pendingProposal.changes" :key="change.field"><b>{{ change.label }}</b>{{ displayProposalValue(change.value) }}</span>
          </div>
          <p v-else>这次只会更新已明确表达的岗位偏好，不会补写学历、经历或技能。</p>
          <footer>
            <button type="button" class="reject" :disabled="proposalMutation.isPending.value" @click="proposalMutation.mutate('reject')"><X :size="15" />不采用</button>
            <button type="button" class="confirm" :disabled="proposalMutation.isPending.value" @click="proposalMutation.mutate('confirm')"><Check :size="15" />确认并重新推荐</button>
          </footer>
        </section>
        <div class="preference-suggestions" aria-label="常用岗位偏好">
          <button v-for="suggestion in preferenceSuggestions" :key="suggestion" type="button" @click="submitPreference(suggestion)">{{ suggestion }}</button>
        </div>
        <form class="chat-composer" @submit.prevent="submitPreference()">
          <label class="sr-only" for="recommendation-chat">描述你想找的岗位</label>
          <input id="recommendation-chat" v-model="chatDraft" maxlength="3000" placeholder="例如：我想找杭州的产品岗，福利好一点，尽量少加班" />
          <button type="submit" :disabled="chatDraft.trim().length < 2 || chatMutation.isPending.value || !!pendingProposal">
            <Send :size="16" />{{ chatMutation.isPending.value ? '理解中' : '整理偏好' }}
          </button>
        </form>
      </div>
    </section>

    <section v-if="strategy" class="career-discovery" aria-label="职业探索方向与推荐策略">
      <header>
        <div><span>CAREER EXPLORATION</span><h2>先看适合的职业方向</h2><p>方向来自当前已确认画像和真实岗位样本，仅用于本轮探索，不会自动写入你的意向岗位。</p></div>
        <small>{{ strategy.confirmed ? `当前策略：${modeLabel(strategy.mode)}` : '请确认后用于后续推荐和推送' }}</small>
      </header>
      <div v-if="strategy.candidateDirections.length" class="direction-list">
        <article v-for="direction in strategy.candidateDirections" :key="direction.name">
          <h3><span>{{ direction.priority }}</span>{{ direction.name }}</h3>
          <p><b>优势</b>{{ direction.suitability[0] || '当前画像与该方向存在匹配信号' }}</p>
          <p><b>风险</b>{{ direction.risks[0] || '暂未发现明确冲突' }}</p>
          <p><b>进入难度</b>{{ direction.difficulty }}</p>
        </article>
      </div>
      <p v-else class="discovery-empty">当前公开岗位中暂未形成足够的方向样本，推荐仍会保留信息不足但可能适合的岗位。</p>
      <footer>
        <button type="button" :class="{ active: strategy.confirmed && strategy.mode === 'AI_DISCOVERY' }" :disabled="modeMutation.isPending.value" @click="modeMutation.mutate('AI_DISCOVERY')">满意：采用 AI 探索</button>
        <button type="button" :class="{ active: strategy.confirmed && strategy.mode === 'HYBRID' }" :disabled="modeMutation.isPending.value" @click="modeMutation.mutate('HYBRID')">部分满意：结合我的意向</button>
        <button type="button" :class="{ active: strategy.confirmed && strategy.mode === 'USER_INTENT' }" :disabled="modeMutation.isPending.value" @click="modeMutation.mutate('USER_INTENT')">不满意：按我的意向</button>
      </footer>
    </section>

    <section class="command-strip">
      <div class="search"><Search :size="18" /><label class="sr-only" for="recommend-search">搜索推荐</label><input id="recommend-search" v-model="searchDraft" placeholder="搜索公司、岗位或技能"></div>
      <nav aria-label="推荐结果分组">
        <button v-for="group in recommendationGroups" :key="group.value" :class="{ active: (filters.group || '') === group.value }" @click="filters = { ...filters, group: group.value, page: 1, selected: '' }">{{ group.label }}</button>
      </nav>
      <label v-if="notificationQuery.data.value" class="daily-toggle">
        <BellRing :size="16" />每日推荐
        <input type="checkbox" :checked="notificationQuery.data.value.preferences.dailyRecommendationsEnabled" :disabled="notificationMutation.isPending.value" @change="notificationMutation.mutate(($event.target as HTMLInputElement).checked)">
      </label>
      <RouterLink class="profile-link" to="/jobs-next/profile">调整画像</RouterLink>
      <button class="filter-trigger" type="button" :aria-label="activeCount ? `打开筛选，已选 ${activeCount} 项` : '打开筛选'" @click="filterOpen = true"><SlidersHorizontal :size="17" />筛选<span v-if="activeCount">{{ activeCount }}</span></button>
    </section>

    <section v-if="recommendations.data.value?.profileBasis" class="profile-basis" aria-label="本轮推荐所使用的画像">
      <span><Target :size="15" />本轮画像</span>
      <strong>{{ recommendations.data.value.profileBasis.headline }}</strong>
      <div>
        <small>{{ readiness }}</small>
        <small>{{ recommendations.data.value.profileBasis.evidenceCount }} 条经历证据</small>
        <small v-if="recommendations.data.value.profileBasis.targetCities.length">地点：{{ recommendations.data.value.profileBasis.targetCities.join(' / ') }}</small>
      </div>
      <RouterLink to="/jobs-next/profile">校准画像 <ChevronRight :size="15" /></RouterLink>
    </section>

    <div class="recommend-workspace">
      <section id="recommend-results" class="results" aria-labelledby="recommend-title">
        <div class="results-head">
          <div><span>PERSONAL SHORTLIST</span><h2 id="recommend-title">{{ recommendations.data.value?.total.toLocaleString() || 0 }} 个岗位级推荐</h2></div>
          <p>不是岗位库的重复排序：只保留方向命中、具备行动价值的具体岗位</p>
        </div>

        <SkeletonList v-if="recommendations.isPending.value" />
        <ErrorState v-else-if="recommendations.isError.value" :error="recommendations.error.value" @retry="recommendations.refetch()" />
        <EmptyState v-else-if="!recommendations.data.value?.items.length" title="当前条件下没有推荐结果" description="尝试减少筛选条件，或调整你的求职画像。"><button class="button" @click="clear">清除筛选</button></EmptyState>
        <template v-else>
          <div class="list-labels" aria-hidden="true"><span>匹配</span><span>具体岗位</span><span>画像契合</span><span>截止</span><span>操作</span></div>
          <div class="recommend-list">
            <article v-for="job in recommendations.data.value.items" :key="job.job_id" class="recommend-row" @mouseenter="prefetch(job)">
              <div :class="['score', scoreTone(job)]"><strong>{{ score(job) ?? '—' }}<small v-if="score(job) !== null">%</small></strong><span>适配估计</span><em v-if="job.match?.fit_estimate">{{ job.match.fit_estimate.low }}–{{ job.match.fit_estimate.high }}</em></div>
              <div class="job-core">
                <div class="company-line"><span class="company">{{ displayCompanyName(job) }}</span><span v-if="isAdmin" :class="['target-kind', job.opening_quality || 'verified_record']">{{ targetLabel(job) }}</span></div>
                <button type="button" @click="selectJob(job)">{{ displayPositionTitle(job) }}</button>
                <div class="job-meta"><span v-if="job.location"><MapPin :size="13" />{{ job.location }}</span><span v-if="target(job)">{{ target(job) }}</span><span :class="['recommendation-group', recommendationGroupInfo(job).tone]">{{ recommendationGroupInfo(job).text }}</span></div>
              </div>
              <div class="evidence-summary">
                <div class="evidence-line reason"><Target :size="14" /><b>优势</b><span v-for="item in reasonFacts(job)" :key="item">{{ item }}</span></div>
                <div class="evidence-line risk"><AlertTriangle :size="14" /><b>注意</b><span v-for="item in riskFacts(job)" :key="item">{{ item }}</span></div>
                <div class="evidence-line action"><Compass :size="14" /><b>行动</b><span>{{ nextAction(job) }}</span></div>
                <div v-if="job.match?.decision_dimensions" class="decision-dimensions">
                  <span v-for="(dimension, key) in job.match.decision_dimensions" :key="key" :title="dimension.explanation"><b>{{ dimensionLabel(String(key)) }}</b>{{ dimension.label }} {{ dimension.score }}%</span>
                </div>
                <div class="probability-summary">
                  <span>初筛 {{ probabilityText(job.match?.screening_estimate) }}</span>
                  <span>面试竞争力 {{ probabilityText(job.match?.interview_competitiveness) }}</span>
                </div>
              </div>
              <div class="deadline"><Clock3 :size="15" /><strong>{{ deadline(job) }}</strong><small v-if="job.days_left != null">剩 {{ job.days_left }} 天</small></div>
              <div class="row-actions" @click.stop>
                <ApplicationStatusMenu :model-value="job.applicationStatus" :label="`更新${displayCompanyName(job)} ${job.position}投递状态`" @change="statusMutation.mutate({ id: job.job_id, status: $event })" />
                <button class="feedback-button" type="button" title="不感兴趣" :aria-label="`对${displayCompanyName(job)} ${job.position}不感兴趣`" @click="feedbackMutation.mutate({ jobId: job.job_id, outcome: 'not_interested' })"><ThumbsDown :size="15" /></button>
                <button class="feedback-button rejected" type="button" title="投递未通过" :aria-label="`${displayCompanyName(job)} ${job.position}投递未通过`" @click="feedbackMutation.mutate({ jobId: job.job_id, outcome: 'rejected' })"><Ban :size="15" /></button>
                <button class="detail-button" type="button" :aria-label="`查看${displayCompanyName(job)} ${job.position}详情`" @click="selectJob(job)">详情<ChevronRight :size="16" /></button>
              </div>
            </article>
          </div>
          <Pagination :page="recommendations.data.value.page" :page-size="recommendations.data.value.pageSize" :total="recommendations.data.value.total" :total-pages="recommendations.data.value.totalPages" unit="个岗位" aria-label="VIP 岗位精选分页" @page="onPage" @page-size="filters = { ...filters, pageSize: $event, page: 1 }" />
        </template>
      </section>
    </div>

    <Teleport to="body">
      <div v-if="filterOpen" class="filter-layer" @click.self="filterOpen = false"><section class="filter-sheet" role="dialog" aria-modal="true" aria-label="筛选推荐结果"><button class="sheet-close" aria-label="关闭筛选" @click="filterOpen = false"><X :size="20" /></button><RecommendationFilterPanel :model-value="filters" @update:model-value="setFilters" /><button class="button apply-filter" @click="filterOpen = false">查看 {{ recommendations.data.value?.total || 0 }} 个岗位</button></section></div>
      <div v-if="selectedId" class="detail-layer" @click.self="closeDetail"><section class="detail-drawer" role="dialog" aria-modal="true" aria-label="推荐职位详情"><button class="drawer-close" aria-label="关闭详情" @click="closeDetail"><X :size="20" /></button><JobDetailPanel :detail="detail.data.value" :loading="detail.isFetching.value" :is-admin="isAdmin" :is-vip="true" @intend="intend" @status="statusMutation.mutate({ id: selectedId, status: $event })" @note="saveNote" @external="external" /></section></div>
    </Teleport>
    </template>
  </div>
</template>

<style scoped>
.recommend-page { width: min(1440px, 100%); margin: auto; padding: 10px 24px 38px; }
.ai-concierge { margin-bottom: 9px; overflow: hidden; border: 1px solid color-mix(in srgb, var(--primary) 28%, var(--border)); border-radius: 12px; background: linear-gradient(112deg, color-mix(in srgb, var(--primary-soft) 66%, var(--surface)), var(--surface) 55%, color-mix(in srgb, var(--primary-soft) 54%, var(--surface))); box-shadow: var(--shadow-sm); }
.career-discovery { margin: 0 0 9px; padding: 16px 18px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); background: var(--surface); }
.career-discovery > header { display: flex; align-items: start; justify-content: space-between; gap: 18px; }.career-discovery header span { color: var(--primary); font-size: 10px; font-weight: 850; }.career-discovery h2 { margin: 3px 0; font-size: 17px; }.career-discovery p { margin: 0; color: var(--text-secondary); font-size: 11px; line-height: 1.55; }.career-discovery header small { max-width: 210px; color: var(--primary); font-size: 11px; font-weight: 750; text-align: right; }
.direction-list { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 14px 0; }.direction-list article { min-width: 0; padding: 11px; border-left: 3px solid var(--primary); background: var(--surface-subtle); }.direction-list h3 { display: flex; align-items: center; gap: 6px; margin: 0 0 7px; font-size: 13px; }.direction-list h3 span { width: 20px; height: 20px; display: grid; place-items: center; border-radius: 50%; background: var(--primary-soft); color: var(--primary); font-size: 10px; }.direction-list p { margin-top: 5px; font-size: 10px; }.direction-list b { margin-right: 5px; color: var(--text-primary); }.direction-list small { display: block; margin-top: 8px; color: var(--text-muted); font-size: 10px; line-height: 1.45; }.discovery-empty { margin: 12px 0 !important; }
.career-discovery footer { display: flex; flex-wrap: wrap; gap: 8px; }.career-discovery footer button { min-height: 36px; padding: 0 10px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); color: var(--text-secondary); font-size: 11px; font-weight: 750; }.career-discovery footer button.active { border-color: var(--primary); background: var(--primary-soft); color: var(--primary); }
.decision-dimensions { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }.decision-dimensions span { padding: 2px 5px; border-radius: 4px; background: var(--surface-subtle); color: var(--text-muted); font-size: 9px; }.decision-dimensions b { margin-right: 3px; color: var(--text-secondary); }
.ai-concierge > header { min-height: 58px; display: grid; grid-template-columns: 38px minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 8px 11px; }
.bot-mark { width: 38px; height: 38px; display: grid; place-items: center; border-radius: 11px; background: var(--primary); color: #fff; box-shadow: var(--shadow-sm); }
.ai-concierge header div { min-width: 0; display: grid; gap: 2px; }
.ai-concierge header strong { color: var(--text-primary); font-size: 13px; }
.ai-concierge header small { overflow: hidden; color: var(--text-secondary); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.ai-concierge header button { min-height: 44px; display: inline-flex; align-items: center; gap: 5px; padding: 0 11px; border: 0; border-radius: 8px; background: color-mix(in srgb, var(--surface) 80%, transparent); color: var(--primary); font-weight: 750; }
.chat-body { display: grid; gap: 9px; padding: 0 11px 11px 59px; }
.chat-history { display: grid; gap: 6px; padding-right: 4px; }.chat-history.scrollable{max-height:156px;overflow:auto}
.chat-history p { width: fit-content; max-width: min(760px, 92%); display: flex; gap: 7px; margin: 0; padding: 7px 10px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); color: var(--text-secondary); font-size: 11px; line-height: 1.55; }
.chat-history p.user { justify-self: end; border-color: color-mix(in srgb, var(--primary) 26%, var(--border)); background: var(--primary-soft); }
.chat-history b { flex: 0 0 auto; color: var(--primary); }
.proposal-review { display: grid; gap: 8px; padding: 11px; border: 1px solid color-mix(in srgb, var(--primary) 32%, var(--border)); border-radius: 9px; background: var(--surface); }
.proposal-review header, .proposal-review footer { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.proposal-review header small, .proposal-review p { margin: 0; color: var(--text-muted); font-size: 10px; }
.proposal-changes { display: flex; flex-wrap: wrap; gap: 6px; }
.proposal-changes span { display: grid; gap: 2px; max-width: 100%; padding: 6px 8px; border-radius: 6px; background: var(--primary-soft); color: var(--text-secondary); font-size: 10px; overflow-wrap: anywhere; }
.proposal-changes b { color: var(--primary); }
.proposal-review footer { justify-content: flex-end; }
.proposal-review footer button { min-height: 38px; display: inline-flex; align-items: center; gap: 5px; padding: 0 11px; border: 1px solid var(--border); border-radius: 7px; background: var(--surface); color: var(--text-secondary); font-weight: 750; }
.proposal-review footer .confirm { border-color: var(--primary); background: var(--primary); color: var(--on-primary); }
.preference-suggestions { display: flex; flex-wrap: wrap; gap: 6px; }
.preference-suggestions button { min-height: 34px; padding: 0 10px; border: 1px solid var(--border); border-radius: 999px; background: var(--surface); color: var(--text-secondary); font-size: 11px; }
.preference-suggestions button:hover { border-color: color-mix(in srgb, var(--primary) 42%, var(--border)); color: var(--primary); }
.chat-composer { min-height: 46px; display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 7px; padding: 3px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); box-shadow: inset 0 1px 0 color-mix(in srgb, #fff 50%, transparent); }
.chat-composer input { min-width: 0; padding: 0 10px; border: 0; background: transparent; color: var(--text-primary); }
.chat-composer button { min-height: 40px; display: inline-flex; align-items: center; gap: 5px; padding: 0 13px; border: 0; border-radius: 8px; background: var(--primary); color: var(--on-primary); font-weight: 800; }
.chat-composer button:disabled { opacity: .52; }
.command-strip { min-height: 54px; display: flex; align-items: center; gap: 10px; padding: 5px 7px; margin-bottom: 8px; background: var(--surface); border: 1px solid var(--border); border-radius: 9px; box-shadow: 0 3px 12px color-mix(in srgb, var(--text-primary) 4%, transparent); }
.search { width: min(370px, 34vw); display: flex; align-items: center; gap: 8px; padding: 0 10px; border-right: 1px solid var(--border); color: var(--text-muted); }
.search input { width: 100%; min-height: 44px; border: 0; background: transparent; color: var(--text-primary); }
.command-strip nav { min-width: 0; display: flex; gap: 4px; overflow-x: auto; scrollbar-width: none; }
.command-strip nav button { min-height: 44px; padding: 0 12px; border: 0; border-radius: 7px; background: transparent; color: var(--text-secondary); white-space: nowrap; }
.command-strip nav button.active { background: var(--primary-soft); color: var(--primary); font-weight: 750; }
.daily-toggle { min-height: 44px; display: inline-flex; align-items: center; gap: 6px; color: var(--text-secondary); font-size: 10px; font-weight: 750; white-space: nowrap; }
.daily-toggle input { width: 34px; height: 18px; accent-color: var(--primary); }
.profile-link { min-height: 44px; display: inline-flex; align-items: center; padding: 0 10px; color: var(--primary); font-size: 12px; font-weight: 750; white-space: nowrap; }
.filter-trigger { min-width: 76px; min-height: 44px; display: flex; align-items: center; justify-content: center; gap: 5px; padding: 0 10px; margin-left: auto; border: 1px solid var(--border); border-radius: 7px; background: var(--surface); color: var(--primary); font-weight: 750; }
.filter-trigger span { min-width: 18px; height: 18px; display: grid; place-items: center; border-radius: 99px; background: var(--primary); color: #fff; font-size: 9px; }
.profile-basis { min-height: 48px; display: grid; grid-template-columns: auto minmax(180px, auto) minmax(0, 1fr) auto; gap: 10px; align-items: center; margin-bottom: 8px; padding: 7px 12px; border: 1px solid color-mix(in srgb, var(--primary) 22%, var(--border)); border-radius: 9px; background: linear-gradient(90deg, var(--primary-soft), color-mix(in srgb, var(--surface) 92%, var(--primary-soft))); }
.profile-basis > span { display: inline-flex; align-items: center; gap: 5px; color: var(--primary); font-size: 10px; font-weight: 850; white-space: nowrap; }.profile-basis > strong { overflow: hidden; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }.profile-basis > div { display: flex; flex-wrap: wrap; gap: 5px; }.profile-basis small { padding: 3px 6px; border-radius: 4px; background: var(--surface); color: var(--text-muted); font-size: 9px; }.profile-basis a { min-height: 40px; display: flex; align-items: center; gap: 3px; color: var(--primary); font-size: 11px; font-weight: 800; white-space: nowrap; }
.recommend-workspace { display: block; }
.results { min-width: 0; }
.results-head { min-height: 50px; display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 0 4px; }
.results-head span { color: var(--primary); font-size: 9px; font-weight: 900; letter-spacing: 0; }
.results-head h2 { margin: 1px 0 0; font-size: 17px; }
.results-head p { margin: 0; color: var(--text-muted); font-size: 12px; }
.list-labels { display: grid; grid-template-columns: 64px minmax(340px, 1.35fr) minmax(310px, 1.15fr) 94px 142px; gap: 12px; padding: 7px 14px; color: var(--text-muted); font-size: 10px; font-weight: 800; }
.recommend-list { overflow: hidden; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 5px 20px color-mix(in srgb, var(--text-primary) 5%, transparent); }
.recommend-row { min-height: 116px; display: grid; grid-template-columns: 64px minmax(340px, 1.35fr) minmax(310px, 1.15fr) 94px 142px; gap: 12px; align-items: center; padding: 12px 14px; border-bottom: 1px solid var(--border); transition: background 180ms; }
.recommend-row:last-child { border-bottom: 0; }
.recommend-row:hover { background: color-mix(in srgb, var(--primary-soft) 35%, var(--surface)); }
.score { width: 54px; height: 58px; display: grid; place-content: center; border-radius: 9px; text-align: center; }
.score strong { font-size: 23px; line-height: 1; }.score strong small{font-size:10px}
.score span { margin-top: 3px; font-size: 9px; font-weight: 750; }
.score em{margin-top:2px;font-size:8px;font-style:normal;opacity:.75}
.score.high { background: var(--success-soft); color: var(--success); }.score.medium { background: var(--primary-soft); color: var(--primary); }.score.low { background: var(--warning-soft); color: var(--warning); }
.job-core { min-width: 0; }
.company-line { display: flex; align-items: center; gap: 7px; }
.company { display: block; overflow: hidden; color: var(--primary); font-size: 11px; font-weight: 800; text-overflow: ellipsis; white-space: nowrap; }
.target-kind { flex: 0 0 auto; padding: 2px 6px; border-radius: 999px; background: var(--success-soft); color: var(--success); font-size: 9px; font-weight: 800; }
.target-kind.source_extracted { background: var(--warning-soft); color: var(--warning); }
.job-core > button { width: 100%; display: -webkit-box; overflow: hidden; margin: 3px 0 5px; padding: 0; border: 0; background: transparent; color: var(--text-primary); font-size: 15px; font-weight: 800; line-height: 1.35; text-align: left; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.job-meta { display: flex; flex-wrap: wrap; gap: 5px; }
.job-meta span { min-height: 23px; display: inline-flex; align-items: center; gap: 3px; padding: 2px 6px; border-radius: 4px; background: var(--surface-subtle); color: var(--text-muted); font-size: 10px; }
.job-meta .recommendation-group { font-weight: 750; }
.job-meta .recommendation-group.high-match { background: var(--primary-soft); color: var(--primary); }
.job-meta .recommendation-group.worth-trying { background: var(--warning-soft); color: var(--warning); }
.job-meta .recommendation-group.insufficient-information { background: var(--violet-soft); color: var(--violet); }
.job-meta .recommendation-group.saved,.job-meta .recommendation-group.today-new { background: var(--success-soft); color: var(--success); }
.evidence-summary { min-width: 0; display: grid; gap: 8px; }
.evidence-line { min-width: 0; display: flex; align-items: center; gap: 5px; overflow: hidden; }
.evidence-line > svg { flex: 0 0 auto; }
.evidence-line b { flex: 0 0 auto; font-size: 10px; }
.evidence-line span { overflow: hidden; flex: 0 1 auto; padding: 3px 6px; border-radius: 4px; color: var(--text-secondary); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.reason { color: var(--success); }.risk { color: var(--danger); }
.reason span { background: var(--success-soft); }.risk span { background: var(--danger-soft); }
.action { color: var(--primary); }.action span { max-width: 100%; background: var(--primary-soft); color: var(--primary); }
.probability-summary { display: flex; flex-wrap: wrap; gap: 5px; }
.probability-summary span { padding: 3px 6px; border-radius: 4px; background: var(--surface-subtle); color: var(--text-muted); font-size: 9px; }
.deadline { display: grid; grid-template-columns: 17px 1fr; align-items: center; color: var(--warning); }
.deadline strong { color: var(--text-primary); font-size: 12px; }.deadline small { grid-column: 2; color: var(--text-muted); font-size: 10px; }
.row-actions { display: grid; grid-template-columns: minmax(0,1fr) 34px 34px; gap: 6px; align-items: center; }
.row-actions :deep(.status) { width: 100%; max-width: none; }
.feedback-button { width: 34px; height: 34px; display: grid; place-items: center; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--text-muted); }
.feedback-button:hover { border-color: var(--primary); color: var(--primary); background: var(--primary-soft); }
.feedback-button.rejected:hover { border-color: var(--danger); color: var(--danger); background: var(--danger-soft); }
.detail-button { min-height: 36px; display: flex; align-items: center; justify-content: center; gap: 4px; border: 0; background: transparent; color: var(--primary); font-weight: 750; }
.filter-layer, .detail-layer { position: fixed; z-index: 80; inset: 0; background: rgba(8, 34, 29, .46); backdrop-filter: blur(2px); }
.filter-sheet { position: absolute; right: 0; bottom: 0; left: 0; max-height: 88vh; overflow: auto; padding: 16px 16px calc(140px + env(safe-area-inset-bottom)); background: var(--surface); border-radius: 16px 16px 0 0; }
.sheet-close, .drawer-close { position: absolute; z-index: 3; top: 10px; right: 10px; width: 44px; height: 44px; display: grid; place-items: center; border: 0; border-radius: 8px; background: var(--surface-subtle); color: var(--text-secondary); }
.apply-filter { position: fixed; right: 16px; bottom: calc(70px + env(safe-area-inset-bottom)); left: 16px; }
.detail-layer { z-index: 75; }
.detail-drawer { position: absolute; top: 0; right: 0; bottom: 0; width: min(720px, 58vw); background: var(--surface); box-shadow: -18px 0 48px rgba(0,0,0,.2); }
.detail-drawer :deep(.panel) { position: static; height: 100vh; border: 0; border-radius: 0; box-shadow: none; }
@media(max-width:1100px) {
  .recommend-row, .list-labels { grid-template-columns: 60px minmax(260px, 1.15fr) minmax(250px, 1fr) 90px 132px; gap: 10px; }
  .recommend-page { padding-inline: 18px; }
}
@media(max-width:900px) {
  .career-discovery { padding: 14px 12px; }.career-discovery > header { display: grid; gap: 5px; }.career-discovery header small { max-width: none; text-align: left; }.direction-list { grid-template-columns: 1fr; gap: 7px; }
  .recommend-page { padding: 10px 14px 100px; }
  .ai-concierge > header { grid-template-columns: 38px minmax(0, 1fr); }
  .ai-concierge header button { grid-column: 1 / -1; justify-content: center; }
  .chat-body { padding-left: 11px; }
  .chat-history p { max-width: 96%; }
  .chat-composer { grid-template-columns: 1fr; }
  .chat-composer button { justify-content: center; }
  .proposal-review header { align-items: flex-start; flex-direction: column; }
  .command-strip { position: sticky; z-index: 20; top: 56px; display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px; padding: 7px; }
  .search { width: auto; border-right: 0; }
  .command-strip nav { grid-row: 2; grid-column: 1 / -1; overflow-x: auto; }
  .command-strip nav button { flex: 0 0 auto; }
  .profile-link { display: none; }
  .filter-trigger { grid-row: 1; grid-column: 2; }
  .profile-basis { grid-template-columns: auto minmax(0, 1fr) auto; padding: 8px 10px; }.profile-basis > div { grid-column: 1 / -1; grid-row: 2; }.profile-basis small:nth-child(n+3) { display: none; }
  .list-labels, .results-head p { display: none; }
  .results-head { min-height: 48px; }
  .recommend-list { overflow: visible; background: transparent; border: 0; box-shadow: none; }
  .recommend-row { min-height: 0; grid-template-columns: 56px minmax(0, 1fr); gap: 10px; margin-bottom: 10px; padding: 13px; background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--primary); border-radius: 10px; box-shadow: 0 4px 14px color-mix(in srgb, var(--text-primary) 5%, transparent); }
  .score { width: 52px; height: 58px; grid-row: 1; }
  .job-core { grid-column: 2; }
  .evidence-summary { grid-column: 1 / -1; padding-top: 10px; border-top: 1px dashed var(--border); }
  .deadline { grid-column: 1; align-self: start; grid-template-columns: 15px 1fr; }
  .row-actions { grid-column: 2; grid-template-columns: minmax(0,1fr) 32px 32px 64px; }
  .detail-layer { display: none; }
}
@media(min-width:901px) {
  .filter-sheet { top: 64px; right: 0; bottom: 0; left: auto; width: 460px; max-height: none; padding: 18px 18px 88px; border-radius: 16px 0 0 16px; box-shadow: -18px 0 48px rgba(8, 34, 29, .2); }
  .apply-filter { right: 18px; bottom: 16px; left: auto; width: 424px; }
}
@media(max-width:360px) {
  .recommend-page { padding-inline: 10px; }
  .recommend-row { padding: 11px 10px; }
  .command-strip nav { display: grid; grid-template-columns: .72fr 1.1fr 1.1fr; gap: 0; overflow: visible; }
  .command-strip nav button { width: 100%; padding-inline: 2px; font-size: 12px; }
  .profile-basis > span { display: none; }.profile-basis { grid-template-columns: minmax(0, 1fr) auto; }
}

/* Launch readability pass: dense, high-contrast product surfaces. */
.ai-concierge,.career-discovery,.command-strip,.profile-basis,.recommend-list{border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}
.ai-concierge{border-color:var(--border);background:var(--surface)}
.bot-mark{border-radius:8px;background:var(--primary)}
.ai-concierge header strong,.job-core button{font-size:16px}.ai-concierge header small,.chat-history p,.proposal-review header small,.proposal-review p{font-size:14px;line-height:1.6}
.ai-concierge header button,.chat-composer button,.proposal-review footer button,.preference-suggestions button{font-size:15px}
.career-discovery{padding:20px;border:1px solid var(--border)}.career-discovery header span{font-size:13px}.career-discovery h2,.results-head h2{font-size:20px}.career-discovery p,.direction-list p{font-size:15px;line-height:1.6}.career-discovery header small,.direction-list small{font-size:13px;line-height:1.55}
.direction-list{grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.direction-list article{padding:16px;border:1px solid var(--border);border-top:4px solid var(--primary);border-left-width:1px;background:var(--surface)}.direction-list h3{font-size:17px}.direction-list h3 span{width:28px;height:28px;border-radius:50%;font-size:14px}
.career-discovery footer button{min-height:44px;font-size:15px}.career-discovery footer button.active{border-color:var(--primary);background:var(--primary);color:var(--on-primary);box-shadow:var(--shadow-sm)}
.command-strip button,.command-strip a,.daily-toggle,.profile-basis,.profile-basis strong,.profile-basis small,.profile-basis a{font-size:14px}.command-strip nav button{font-size:15px}.command-strip nav button.active{background:var(--primary);color:var(--on-primary);box-shadow:none}
.recommend-row{background:var(--surface)}.score strong{font-size:21px}.score span,.score em,.company-line,.job-meta,.evidence-line,.probability-summary,.deadline,.row-actions button{font-size:13px}.evidence-line b{font-size:14px}.decision-dimensions span{padding:4px 7px;font-size:13px}.results-head p{font-size:14px}.list-labels{font-size:13px}
@media(max-width:900px){.direction-list{grid-template-columns:1fr}.recommend-row{border-radius:8px}.career-discovery{padding:16px}.command-strip nav button{font-size:14px}}
</style>
