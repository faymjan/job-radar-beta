<script setup lang="ts">
import { computed, ref } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { ArrowUpRight, BriefcaseBusiness, CalendarClock, Search } from 'lucide-vue-next'
import type { Application, ApplicationStatus } from '../../types'
import { getApplications } from '../../api/applications'
import { updateApplication } from '../../api/jobs'
import { useUiStore } from '../../stores/ui'
import ApplicationStatusMenu from '../jobs/ApplicationStatusMenu.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import { displayPublicSubject } from '../jobs/presentation'

const queryClient = useQueryClient()
const ui = useUiStore()
const keyword = ref('')
const stage = ref<ApplicationStatus | 'all'>('all')
const applicationsQuery = useQuery({
  queryKey: ['applications'],
  queryFn: ({ signal }) => getApplications(signal),
})

const stages: { value: ApplicationStatus | 'all'; label: string }[] = [
  { value: 'all', label: '全部记录' },
  { value: 'intended', label: '准备投递' },
  { value: 'applied', label: '已投递' },
  { value: 'written', label: '笔试' },
  { value: 'interview', label: '面试' },
  { value: 'offer', label: 'Offer' },
]
const statusText: Record<ApplicationStatus, string> = {
  intended: '准备投递', applied: '已投递', written: '笔试', interview: '面试', offer: 'Offer', rejected: '未通过', ignored: '暂不考虑',
}
const items = computed(() => {
  const needle = keyword.value.trim().toLowerCase()
  return (applicationsQuery.data.value?.items || []).filter(item => {
    const stageMatch = stage.value === 'all' || item.status === stage.value
    const textMatch = !needle || [item.company, item.position, item.location, item.industry, item.note]
      .some(value => (value || '').toLowerCase().includes(needle))
    return stageMatch && textMatch
  })
})
const count = (value: ApplicationStatus | 'all') => value === 'all'
  ? applicationsQuery.data.value?.items.length || 0
  : applicationsQuery.data.value?.items.filter(item => item.status === value).length || 0
const isCollection = (item: Application) => item.record_kind === 'collection'
const displayCompany = (item: Application) => displayPublicSubject(
  item.job_display_subject || item.recruiting_organization_name || item.company,
  '岗位展示主体待确认',
)
const displayPosition = (item: Application) => item.position || '岗位名称整理中'
const detailTarget = (item: Application) => `/jobs-next/job/${encodeURIComponent(item.job_id)}`
const formatDate = (value?: string) => value ? value.replace('T', ' ').slice(0, 16) : '时间未记录'

const statusMutation = useMutation({
  mutationFn: ({ id, status }: { id: string; status: ApplicationStatus }) => updateApplication(id, { status }),
  onMutate: async value => {
    await queryClient.cancelQueries({ queryKey: ['applications'] })
    const previous = queryClient.getQueryData<{ items: Application[] }>(['applications'])
    queryClient.setQueryData<{ items: Application[] }>(['applications'], old => old ? {
      ...old,
      items: old.items.map(item => item.job_id === value.id ? { ...item, status: value.status } : item),
    } : old)
    return { previous }
  },
  onError: (_error, _value, context) => {
    queryClient.setQueryData(['applications'], context?.previous)
    ui.toast('状态更新失败，已恢复原状态')
  },
  onSuccess: () => ui.toast('投递进度已更新'),
  onSettled: () => queryClient.invalidateQueries({ queryKey: ['applications'] }),
})
</script>

<template>
  <div class="applications-page">
    <section class="stage-strip" aria-label="投递阶段筛选">
      <button v-for="item in stages" :key="item.value" type="button" :class="{ active: stage === item.value }" @click="stage = item.value">
        <span>{{ item.label }}</span><strong>{{ count(item.value) }}</strong>
      </button>
    </section>

    <section class="toolbar">
      <label class="search">
        <Search :size="18" aria-hidden="true" />
        <span class="sr-only">搜索投递记录</span>
        <input v-model="keyword" type="search" placeholder="搜索公司、岗位、地点或备注" />
      </label>
      <p><strong>{{ items.length }}</strong> 条投递记录</p>
    </section>

    <div v-if="applicationsQuery.isPending.value" class="skeletons" aria-label="正在加载投递记录">
      <div v-for="index in 5" :key="index" />
    </div>
    <ErrorState v-else-if="applicationsQuery.isError.value" :error="applicationsQuery.error.value" @retry="applicationsQuery.refetch()" />
    <EmptyState v-else-if="!items.length" title="这里还没有对应的投递记录" description="在岗位库中选择“想投”或更新投递状态后，会自动出现在这里。" />

    <section v-else class="application-table" aria-label="投递进度列表">
      <div class="table-head" aria-hidden="true">
        <span>公司与岗位</span><span>关键信息</span><span>我的备注</span><span>最近更新</span><span>投递阶段</span>
      </div>
      <article v-for="item in items" :key="item.job_id" :class="{ collection: isCollection(item) }">
        <div class="identity">
          <span class="company-mark" aria-hidden="true">{{ displayCompany(item).slice(0, 2) }}</span>
          <div>
            <strong>{{ displayCompany(item) }}</strong>
            <RouterLink :to="detailTarget(item)">{{ displayPosition(item) }} <ArrowUpRight :size="14" /></RouterLink>
            <small v-if="isCollection(item)">历史投递记录 · 系统正在关联到具体岗位</small>
          </div>
        </div>
        <div class="facts">
          <span><BriefcaseBusiness :size="14" />{{ item.industry || '行业未注明' }}<template v-if="item.company_nature"> · {{ item.company_nature }}</template></span>
          <span>{{ item.location || '地点未注明' }}<template v-if="item.batch"> · {{ item.batch }}</template></span>
        </div>
        <p class="note">{{ item.note || '暂无备注' }}</p>
        <time :datetime="item.updated_at"><CalendarClock :size="14" />{{ formatDate(item.updated_at) }}</time>
        <div class="status-cell">
          <ApplicationStatusMenu
            :model-value="item.status"
            :label="`更新${displayCompany(item)} ${displayPosition(item)}投递状态`"
            @change="statusMutation.mutate({ id: item.job_id, status: $event })"
          />
          <small>{{ statusText[item.status] }}</small>
        </div>
      </article>
    </section>
  </div>
</template>

<style scoped>
.applications-page { width: min(1440px, 100%); min-height: calc(100vh - 64px); margin: 0 auto; padding: 18px 24px 90px; }
.stage-strip { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); overflow: hidden; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); box-shadow: var(--shadow-sm); }
.stage-strip button { min-height: 64px; display: flex; align-items: center; justify-content: center; gap: 9px; border: 0; border-right: 1px solid var(--border); background: transparent; color: var(--text-secondary); }
.stage-strip button:last-child { border-right: 0; }
.stage-strip button:hover { background: var(--surface-subtle); }
.stage-strip button.active { box-shadow: inset 0 -3px var(--primary); background: var(--primary-soft); color: var(--primary); }
.stage-strip span { font-size: 12px; font-weight: 750; }.stage-strip strong { font-size: 19px; }
.toolbar { min-height: 58px; display: flex; align-items: center; gap: 16px; margin-top: 12px; }
.search { width: min(560px, 100%); min-height: 44px; display: flex; align-items: center; gap: 9px; padding: 0 13px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); color: var(--text-muted); }
.search:focus-within { border-color: var(--primary); box-shadow: 0 0 0 3px color-mix(in srgb, var(--primary) 15%, transparent); }
.search input { width: 100%; border: 0; outline: 0; background: transparent; color: var(--text-primary); }
.toolbar p { margin-left: auto; color: var(--text-muted); }.toolbar p strong { color: var(--primary); font-size: 17px; }
.application-table { overflow: hidden; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); box-shadow: var(--shadow-sm); }
.table-head, article { display: grid; grid-template-columns: minmax(300px, 2.1fr) minmax(200px, 1.35fr) minmax(170px, 1.1fr) 150px 140px; }
.table-head { min-height: 40px; align-items: center; border-bottom: 2px solid var(--primary); background: color-mix(in srgb, var(--primary-soft) 42%, var(--surface)); color: var(--primary); font-size: 11px; font-weight: 850; letter-spacing: .04em; }
.table-head span, article > * { min-width: 0; padding: 10px 13px; border-right: 1px solid var(--border); }.table-head span:last-child, article > *:last-child { border-right: 0; }
article { min-height: 86px; align-items: center; border-bottom: 1px solid var(--border); box-shadow: inset 4px 0 var(--primary); }article:last-child { border-bottom: 0; }article:hover { background: color-mix(in srgb, var(--primary-soft) 34%, var(--surface)); }article.collection { box-shadow: inset 4px 0 var(--warning); }
.identity { display: flex; align-items: center; gap: 10px; }.identity > div { min-width: 0; }.identity strong, .identity a, .identity small { display: flex; overflow: hidden; align-items: center; gap: 4px; text-overflow: ellipsis; white-space: nowrap; }.identity strong { color: var(--text-primary); font-size: 13px; }.identity a { margin-top: 3px; color: var(--primary); font-weight: 760; text-decoration: none; }.identity small { margin-top: 3px; color: var(--warning); font-size: 10px; }
.company-mark { width: 34px; height: 34px; display: grid; flex: 0 0 auto; place-items: center; border-radius: 8px; background: var(--teal-soft); color: var(--teal); font-size: 10px; font-weight: 850; }
.facts { display: grid; gap: 5px; color: var(--text-secondary); font-size: 11px; }.facts span { display: flex; overflow: hidden; align-items: center; gap: 5px; text-overflow: ellipsis; white-space: nowrap; }
.note { display: -webkit-box; overflow: hidden; margin: 0; color: var(--text-muted); font-size: 11px; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
time { display: flex; align-items: center; gap: 5px; color: var(--text-muted); font-size: 11px; white-space: nowrap; }.status-cell { display: grid; justify-items: stretch; gap: 2px; }.status-cell small { color: var(--text-muted); font-size: 9px; text-align: center; }.status-cell :deep(.status) { width: 100%; min-height: 44px; font-size: 11px; }
.skeletons { display: grid; gap: 8px; }.skeletons div { height: 86px; border-radius: 9px; background: linear-gradient(90deg, var(--surface), var(--surface-subtle), var(--surface)); background-size: 200% 100%; animation: loading 1.2s infinite; }@keyframes loading { to { background-position: -200% 0; } }
@media(max-width: 980px) { .table-head { display: none; }.application-table { display: grid; gap: 10px; border: 0; background: transparent; box-shadow: none; }article { grid-template-columns: 1fr 135px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); }article > * { border-right: 0; }.identity, .facts, .note { grid-column: 1; }.identity { grid-row: 1; }.facts { grid-row: 2; padding-top: 0; }.note { grid-row: 3; padding-top: 0; }.status-cell { grid-column: 2; grid-row: 1 / span 2; align-self: center; }time { grid-column: 2; grid-row: 3; justify-content: center; padding-top: 0; } }
@media(max-width: 700px) { .applications-page { min-height: calc(100vh - 56px); padding: 12px 12px 88px; }.stage-strip { grid-template-columns: repeat(3, 1fr); }.stage-strip button { min-height: 54px; border-bottom: 1px solid var(--border); }.stage-strip button:nth-child(3n) { border-right: 0; }.stage-strip button:nth-child(n+4) { border-bottom: 0; }.toolbar { display: grid; gap: 4px; }.toolbar p { margin: 0; }.application-table article { grid-template-columns: 1fr; padding: 8px 9px; }.identity, .facts, .note, .status-cell, time { grid-column: 1; grid-row: auto; padding: 7px 8px; }.status-cell { grid-template-columns: 1fr auto; align-items: center; }.status-cell small { padding: 0 5px; } }
</style>
