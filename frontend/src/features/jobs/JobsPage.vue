<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { List, Table2, X } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import type { ApplicationStatus, Job, JobFilters, JobsResponse } from '../../types'
import { createApplication, getCompanies, getJob, getJobFilters, getJobs, updateApplication } from '../../api/jobs'
import { useUiStore } from '../../stores/ui'
import GlobalSearch from './GlobalSearch.vue'
import MobileFilterSheet from './MobileFilterSheet.vue'
import ActiveFilterChips from './ActiveFilterChips.vue'
import SortSelect from './SortSelect.vue'
import JobList from './JobList.vue'
import JobBrowseList from './JobBrowseList.vue'
import JobDetailPanel from './JobDetailPanel.vue'
import Pagination from './Pagination.vue'
import SkeletonList from './SkeletonList.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import { clearFilters, jobTarget, patchJobStatus } from './model'
import { getSessionRole, isVipSession } from '../../api/client'

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const ui = useUiStore()
const isAdmin = ['admin', 'superadmin'].includes(getSessionRole())
const isVip = isVipSession()
const standaloneDetail = () => matchMedia('(max-width: 980px)').matches
const viewMode = ref<'browse' | 'table'>(route.query.view === 'browse' ? 'browse' : 'table')

const filters = ref<JobFilters>({
  keyword: String(route.query.keyword || ''),
  company: String(route.query.company || ''),
  location: String(route.query.location || ''),
  position: String(route.query.position || ''),
  industry: String(route.query.industry || ''),
  company_nature: String(route.query.company_nature || ''),
  batch: String(route.query.batch || ''),
  jiebie: String(route.query.jiebie || ''),
  salary: String(route.query.salary || ''),
  education: String(route.query.education || ''),
  employment_type: String(route.query.employment_type || ''),
  deadline_status: String(route.query.deadline_status || ''),
  app_status: String(route.query.app_status || ''),
  scope: 'opportunities',
  source: isAdmin ? String(route.query.source || '') : '',
  sort: String(route.query.sort || 'recommended'),
  page: Number(route.query.page || 1),
  pageSize: Number(route.query.pageSize || route.query.page_size || 40),
  selected: String(route.query.selected || ''),
})

const keyword = computed({
  get: () => filters.value.keyword || '',
  set: value => { filters.value = { ...filters.value, keyword: value, page: 1 } },
})
const activeFilterCount = computed(() => ['keyword','company','location','position','industry','company_nature','batch','jiebie','salary','education','employment_type','deadline_status','app_status','source']
  .filter(key => filters.value[key as keyof JobFilters]).length)
const selectedId = computed(() => filters.value.selected || '')
const clean = (value: JobFilters) => Object.fromEntries(
  Object.entries(value).filter(([, item]) => item !== '' && item != null),
)
const syncRoute = () => router.replace({
  query: {
    ...clean(filters.value),
    ...(viewMode.value === 'browse' ? { view: 'browse' } : {}),
  },
})
watch(filters, syncRoute, { deep: true })
watch(viewMode, syncRoute)

const jobsQuery = useQuery({
  queryKey: computed(() => ['jobs', filters.value]),
  queryFn: ({ signal }) => getJobs(filters.value, signal),
})
const filterOptionsQuery = useQuery({
  queryKey: ['job-filter-options'],
  queryFn: ({ signal }) => getJobFilters(signal),
  staleTime: 5 * 60_000,
})
const companyCountQuery = useQuery({
  queryKey: ['companies-count'],
  queryFn: ({ signal }) => getCompanies({ page: 1, pageSize: 1 }, signal),
  staleTime: 5 * 60_000,
})
const catalogStats = computed(() => jobsQuery.data.value?.catalogStats)
const independentJobTotal = computed(() => (catalogStats.value?.directJobs || 0) + (catalogStats.value?.splitJobs || 0))
const detailQuery = useQuery({
  queryKey: computed(() => ['job', selectedId.value]),
  queryFn: ({ signal }) => getJob(selectedId.value, signal),
  enabled: computed(() => !!selectedId.value),
})

watch([viewMode, () => jobsQuery.data.value?.items], ([mode, items]) => {
  if (mode !== 'browse' || standaloneDetail() || !items?.length) return
  if (items.some(job => job.job_id === selectedId.value)) return
  filters.value = { ...filters.value, selected: items[0].job_id }
}, { immediate: true })

const patchCache = (jobId: string, status: ApplicationStatus) => {
  queryClient.setQueriesData<JobsResponse>({ queryKey: ['jobs'] }, old => patchJobStatus(old, jobId, status))
}
const statusMutation = useMutation({
  mutationFn: ({ id, status }: { id: string; status: ApplicationStatus }) => updateApplication(id, { status }),
  onMutate: async value => {
    await queryClient.cancelQueries({ queryKey: ['jobs'] })
    const previous = queryClient.getQueriesData<JobsResponse>({ queryKey: ['jobs'] })
    patchCache(value.id, value.status)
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

const selectJob = (job: Job) => {
  const target = jobTarget(job.job_id, standaloneDetail())
  if (standaloneDetail()) router.push(target)
  else filters.value = { ...filters.value, selected: target }
}
const closeDetail = () => { filters.value = { ...filters.value, selected: '' } }
const setView = (mode: 'browse' | 'table') => {
  if (mode === viewMode.value) return
  if (mode === 'table') closeDetail()
  viewMode.value = mode
}
const prefetch = (job: Job) => queryClient.prefetchQuery({
  queryKey: ['job', job.job_id],
  queryFn: ({ signal }) => getJob(job.job_id, signal),
  staleTime: 60_000,
})
const intend = async () => {
  if (!selectedId.value) return
  await createApplication(selectedId.value, 'intended')
  patchCache(selectedId.value, 'intended')
  queryClient.invalidateQueries({ queryKey: ['job', selectedId.value] })
  ui.toast('已加入想投')
}
const saveNote = async (note: string) => {
  await updateApplication(selectedId.value, { note })
  queryClient.invalidateQueries({ queryKey: ['job', selectedId.value] })
  ui.toast('备注已保存')
}
const setFilters = (value: JobFilters) => { filters.value = value }
const remove = (key: keyof JobFilters) => { filters.value = { ...filters.value, [key]: '', page: 1 } }
const clear = () => { filters.value = clearFilters(filters.value) }
const onPage = (page: number) => {
  filters.value = { ...filters.value, page }
  document.querySelector('.table-scroll')?.scrollTo({ top: 0 })
  document.querySelector('#job-results')?.scrollIntoView()
}
const external = () => window.sessionStorage.setItem('lastExternalJob', selectedId.value)
const confirmExternal = () => {
  if (document.visibilityState !== 'visible') return
  const id = sessionStorage.getItem('lastExternalJob')
  if (!id) return
  sessionStorage.removeItem('lastExternalJob')
  ui.toast('刚才是否完成了投递？', () => statusMutation.mutate({ id, status: 'applied' }), '标记为已投递')
}

onMounted(() => {
  document.addEventListener('visibilitychange', confirmExternal)
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', confirmExternal)
})
</script>

<template>
  <div class="page">
    <header class="command-bar">
      <h1 class="sr-only">岗位库</h1>
      <GlobalSearch v-model="keyword" :active-count="activeFilterCount" @filter="ui.filterOpen = true" />
    </header>

    <div class="workspace">
      <section id="job-results" class="results">
        <div class="control-strip">
          <div class="result-count" aria-live="polite">
            <strong>{{ (independentJobTotal || jobsQuery.data.value?.total || 0).toLocaleString() }}</strong>
            <span>个独立岗位</span>
            <small v-if="catalogStats && companyCountQuery.data.value?.total">{{ catalogStats.splitJobs.toLocaleString() }} 个由合集逐岗拆分 · 覆盖 {{ companyCountQuery.data.value.total.toLocaleString() }} 家公司</small>
          </div>
          <p v-if="catalogStats?.pendingSplitRows" class="pending-note">另有 {{ catalogStats.pendingSplitRows.toLocaleString() }} 条明确招聘范围正在细分，仍可浏览</p>
          <details v-if="isAdmin && catalogStats" class="catalog-audit">
            <summary>数据口径</summary>
            <div :title="catalogStats.countDefinition">
              <span>可见 {{ catalogStats.visibleRows.toLocaleString() }}</span>
              <span>直接岗位 {{ catalogStats.directJobs.toLocaleString() }}</span>
              <span>已拆分 {{ catalogStats.splitJobs.toLocaleString() }}</span>
              <span>待细分 {{ catalogStats.pendingSplitRows.toLocaleString() }}</span>
            </div>
          </details>
          <SortSelect
            :model-value="filters.sort || 'recommended'"
            :is-vip="isVip"
            @update:model-value="filters = { ...filters, sort: $event, page: 1 }"
          />
          <div class="view-toggle" role="group" aria-label="结果显示方式">
            <button type="button" :class="{ active: viewMode === 'browse' }" aria-label="使用职位列表工作台" @click="setView('browse')"><List :size="17" />列表</button>
            <button type="button" :class="{ active: viewMode === 'table' }" aria-label="使用对比表格" @click="setView('table')"><Table2 :size="17" />表格</button>
          </div>
        </div>

        <ActiveFilterChips :filters="filters" @remove="remove" @clear="clear" />
        <SkeletonList v-if="jobsQuery.isPending.value" />
        <ErrorState
          v-else-if="jobsQuery.isError.value"
          :error="jobsQuery.error.value"
          @retry="jobsQuery.refetch()"
        />
        <EmptyState
          v-else-if="!jobsQuery.data.value?.items.length"
          title="没有找到符合条件的岗位"
          description="尝试减少筛选条件，或清除全部筛选。"
        >
          <button class="button" @click="clear">清除筛选</button>
        </EmptyState>
        <template v-else>
          <div v-if="viewMode === 'browse'" class="browse-layout">
            <JobBrowseList
              :jobs="jobsQuery.data.value.items"
              :selected="selectedId"
              @select="selectJob"
              @prefetch="prefetch"
              @status="(job, status) => statusMutation.mutate({ id: job.job_id, status })"
            />
            <JobDetailPanel
              class="browse-detail"
              :detail="detailQuery.data.value"
              :loading="detailQuery.isFetching.value"
              :is-admin="isAdmin"
              :is-vip="isVip"
              @intend="intend"
              @status="statusMutation.mutate({ id: selectedId, status: $event })"
              @note="saveNote"
              @external="external"
            />
          </div>
          <JobList
            v-else
            :jobs="jobsQuery.data.value.items"
            :selected="selectedId"
            :is-admin="isAdmin"
            :is-vip="isVip"
            @select="selectJob"
            @prefetch="prefetch"
            @status="(job, status) => statusMutation.mutate({ id: job.job_id, status })"
          />
          <Pagination
            :page="jobsQuery.data.value.page"
            :page-size="jobsQuery.data.value.pageSize"
            :total="jobsQuery.data.value.total"
            :total-pages="jobsQuery.data.value.totalPages"
            unit="条招聘目标"
            aria-label="岗位分页"
            @page="onPage"
            @page-size="filters = { ...filters, pageSize: $event, page: 1 }"
          />
        </template>
      </section>
    </div>

    <MobileFilterSheet
      :open="ui.filterOpen"
      :model-value="filters"
      :options="filterOptionsQuery.data.value"
      :total="jobsQuery.data.value?.total || 0"
      :is-admin="isAdmin"
      :is-vip="isVip"
      @update:open="ui.filterOpen = $event"
      @update:model-value="setFilters"
    />

    <Teleport to="body">
      <div v-if="viewMode === 'table' && selectedId" class="drawer-layer" role="presentation" @click.self="closeDetail">
        <section class="drawer" role="dialog" aria-modal="true" aria-label="岗位详情">
          <button class="drawer-close" type="button" aria-label="关闭岗位详情" @click="closeDetail">
            <X :size="20" />
          </button>
          <JobDetailPanel
            class="drawer-panel"
            :detail="detailQuery.data.value"
            :loading="detailQuery.isFetching.value"
            :is-admin="isAdmin"
            :is-vip="isVip"
            @intend="intend"
            @status="statusMutation.mutate({ id: selectedId, status: $event })"
            @note="saveNote"
            @external="external"
          />
        </section>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.page { max-width: 1520px; margin: auto; padding: 10px 24px 24px; }
.command-bar { min-height: 54px; margin-bottom: 8px; }
.command-bar :deep(.search) { width: 100%; }
.workspace { display: block; }
.results { min-width: 0; }
.control-strip { min-height: 52px; display: flex; align-items: center; gap: 8px; margin-bottom: 7px; padding: 3px 5px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); }
.result-count { min-width: 270px; display: flex; align-items: baseline; gap: 6px; padding: 0 13px 0 7px; border-right: 1px solid var(--border); white-space: nowrap; }
.result-count strong { color: var(--primary); font-size: 20px; letter-spacing: -.02em; }
.result-count span { color: var(--text-secondary); font-size: 12px; font-weight: 720; }
.result-count small { margin-left: 5px; color: var(--text-muted); font-size: 10.5px; }
.pending-note { flex: 1 1 auto; margin: 0; color: var(--text-muted); font-size: 11px; }
.catalog-audit { position: relative; flex: 0 0 auto; }
.catalog-audit summary { min-height: 36px; display: inline-flex; align-items: center; padding: 0 9px; border-radius: 7px; color: var(--text-muted); cursor: pointer; font-size: 11px; font-weight: 720; list-style: none; }
.catalog-audit summary::-webkit-details-marker { display: none; }
.catalog-audit[open] summary { background: var(--primary-soft); color: var(--primary); }
.catalog-audit > div { position: absolute; z-index: 10; top: 42px; right: 0; width: 250px; display: grid; grid-template-columns: 1fr 1fr; gap: 6px; padding: 10px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface-raised); box-shadow: var(--shadow); }
.catalog-audit span { padding: 7px 8px; border-radius: 7px; background: var(--surface-subtle); color: var(--text-secondary); font-size: 10.5px; font-weight: 720; white-space: nowrap; }
.control-strip :deep(.sort) { flex: 0 0 auto; }
.view-toggle { display: flex; flex: 0 0 auto; gap: 3px; padding: 3px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface-subtle); }
.view-toggle button { min-height: 36px; display: inline-flex; align-items: center; gap: 5px; padding: 0 9px; border: 0; border-radius: 6px; background: transparent; color: var(--text-muted); font-size: 12px; font-weight: 750; }
.view-toggle button.active { background: var(--surface); color: var(--primary); box-shadow: 0 1px 5px color-mix(in srgb, var(--text-primary) 9%, transparent); }
.browse-layout { display: grid; grid-template-columns: minmax(380px, 460px) minmax(0, 1fr); gap: 12px; align-items: start; }
.browse-detail { top: 80px; height: calc(100vh - 230px); min-height: 430px; }
.drawer-layer { position: fixed; z-index: 80; inset: 0; background: rgba(8, 34, 29, .34); backdrop-filter: blur(2px); }
.drawer { position: absolute; top: 0; right: 0; bottom: 0; width: min(580px, calc(100vw - 80px)); padding-top: 52px; background: var(--surface); box-shadow: -18px 0 45px rgba(8, 34, 29, .2); }
.drawer-close { position: absolute; z-index: 2; top: 6px; right: 12px; width: 44px; height: 44px; display: grid; place-items: center; border: 0; border-radius: 8px; background: var(--surface-subtle); color: var(--text-secondary); }
.drawer-panel { position: static; height: 100%; border: 0; border-top: 1px solid var(--border); border-radius: 0; box-shadow: none; }
.drawer :deep(.panel) { position: static; height: 100%; border: 0; border-top: 1px solid var(--border); border-radius: 0; box-shadow: none; }
@media (max-width: 1320px) { .page { max-width: none; } }
@media (max-width: 980px) {
  .control-strip { flex-wrap: wrap; }
  .result-count { order: -1; }
  .pending-note { flex: 1 1 100%; order: 2; }
  .browse-layout { display: block; }
  .browse-detail { display: none; }
}
@media (max-width: 520px) {
  .result-count { margin-left: 5px; }
}
@media (max-width: 768px) {
  .page { padding: 10px 12px 80px; }
  .command-bar { position: sticky; z-index: 20; top: 56px; display: block; min-height: auto; margin-bottom: 6px; padding: 7px 0 8px; background: var(--bg); }
  .workspace { display: block; }
  .control-strip { display: grid; grid-template-columns: 1fr auto; gap: 5px 8px; margin-bottom: 7px; padding: 0; overflow: visible; border: 0; background: transparent; }
  .result-count { min-width: 0; padding: 0; border: 0; }
  .result-count strong { font-size: 17px; }
  .result-count small, .pending-note, .catalog-audit { display: none; }
  .control-strip :deep(.sort) { grid-column: 2; grid-row: 1; }
  .view-toggle { display: none; }
  .drawer-layer { display: none; }
}
</style>
