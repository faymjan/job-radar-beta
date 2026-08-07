<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { List, RotateCcw, SlidersHorizontal, Table2, X } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import type { ApplicationStatus, Job, JobFilters, JobsResponse } from '../../types'
import { createApplication, getCompanies, getCompany, getJob, getJobCatalogStats, getJobFilters, getJobs, updateApplication } from '../../api/jobs'
import { useUiStore } from '../../stores/ui'
import GlobalSearch from './GlobalSearch.vue'
import MobileFilterSheet from './MobileFilterSheet.vue'
import ActiveFilterChips from './ActiveFilterChips.vue'
import LocationMultiSelect from './LocationMultiSelect.vue'
import RecruitmentTargetMultiSelect from './RecruitmentTargetMultiSelect.vue'
import SortSelect from './SortSelect.vue'
import JobList from './JobList.vue'
import JobBrowseList from './JobBrowseList.vue'
import JobDetailPanel from './JobDetailPanel.vue'
import Pagination from './Pagination.vue'
import SkeletonList from './SkeletonList.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import { clearFilters, currentJobsResponse, jobTarget, normalizeSubjectFilters, patchJobStatus } from './model'
import { isVipSession } from '../../api/client'
import { displayPublicSubject } from './presentation'

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const ui = useUiStore()
const isVip = isVipSession()
const standaloneDetail = () => typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  ? window.matchMedia('(max-width: 980px)').matches
  : false
// Cards are the primary browsing surface; the dense comparison table remains an explicit opt-in.
const viewMode = ref<'browse' | 'table'>(route.query.view === 'table' ? 'table' : 'browse')

const positiveInt = (value: unknown, fallback: number) => {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback
}
const filtersFromRoute = (): JobFilters => ({
  keyword: String(route.query.keyword || ''),
  company: String(route.query.company || ''),
  canonical_employer_id: String(route.query.canonical_employer_id || ''),
  recruiting_organization_id: String(route.query.recruiting_organization_id || ''),
  enterprise_nature: String(route.query.enterprise_nature || route.query.companyNature || ''),
  location: String(route.query.location || ''),
  position: String(route.query.position || ''),
  industry: String(route.query.industry || ''),
  company_nature: String(route.query.company_nature || ''),
  batch: String(route.query.batch || ''),
  jiebie: String(route.query.jiebie || ''),
  salary: String(route.query.salary || ''),
  education: String(route.query.education || ''),
  employment_type: String(route.query.employment_type || ''),
  experience: String(route.query.experience || ''),
  remote: String(route.query.remote || ''),
  audience: String(route.query.audience || ''),
  updated: String(route.query.updated || ''),
  deadline_status: String(route.query.deadline_status || ''),
  app_status: String(route.query.app_status || ''),
  scope: 'opportunities',
  source: '',
  sort: String(route.query.sort || 'quality'),
  page: positiveInt(route.query.page, 1),
  pageSize: positiveInt(route.query.pageSize || route.query.page_size, 12),
  selected: String(route.query.selected || ''),
})
const filters = ref<JobFilters>(filtersFromRoute())
const pageError = ref<unknown>()
const failedFilters = ref<JobFilters>()
const pendingScroll = ref(false)
const displayData = ref<JobsResponse>()
const duplicatePublicJobs = computed(() => {
  const groups = new Map<string, Job[]>()
  for (const job of displayData.value?.items || []) {
    const key = [job.company, job.position, job.location, job.apply_url]
      .map(value => String(value || '').trim().toLocaleLowerCase()).join('|')
    if (!key.replaceAll('|', '')) continue
    groups.set(key, [...(groups.get(key) || []), job])
  }
  return [...groups.values()].filter(group => group.length > 1)
})

const keyword = computed({
  get: () => filters.value.keyword || '',
  set: value => { navigate({ ...filters.value, keyword: value, page: 1 }, false) },
})
const activeFilterCount = computed(() => ['keyword','company','canonical_employer_id','recruiting_organization_id','enterprise_nature','location','position','jiebie','audience','updated','deadline_status','app_status']
  .filter(key => filters.value[key as keyof JobFilters]).length)
const selectedId = computed(() => filters.value.selected || '')
const clean = (value: JobFilters) => Object.fromEntries(
  Object.entries(value).filter(([, item]) => item !== '' && item != null),
)
const routeQueryFor = (value: JobFilters) => ({
  query: {
    ...Object.fromEntries(Object.entries(clean(value)).map(([key, item]) => [key, String(item)])),
    ...(viewMode.value === 'table' ? { view: 'table' } : {}),
  },
})
const sameQuery = (value: JobFilters) => JSON.stringify(route.query) === JSON.stringify(routeQueryFor(value).query)
const syncRoute = () => {
  if (!sameQuery(filters.value)) router.replace(routeQueryFor(filters.value))
}
const navigate = (value: JobFilters, history = true) => {
  const target = routeQueryFor(value)
  if (JSON.stringify(route.query) === JSON.stringify(target.query)) return
  return history ? router.push(target) : router.replace(target)
}
watch(() => route.query, () => {
  const next = filtersFromRoute()
  if (JSON.stringify(next) !== JSON.stringify(filters.value)) filters.value = next
  const nextView = route.query.view === 'table' ? 'table' : 'browse'
  if (nextView !== viewMode.value) viewMode.value = nextView
}, { deep: true })
watch(filters, syncRoute, { deep: true })
watch(viewMode, syncRoute)

const browseFilters = computed(() => {
  const { selected: _selected, ...requestFilters } = filters.value
  return requestFilters
})
const jobsQuery = useQuery({
  queryKey: computed(() => ['jobs', browseFilters.value]),
  queryFn: ({ signal }) => getJobs(browseFilters.value, signal),
  placeholderData: previous => previous,
  staleTime: 30_000,
})
watch([() => jobsQuery.data.value, () => jobsQuery.error.value], ([data, error]) => {
  const current = currentJobsResponse(data, error, filters.value.page)
  if (current) displayData.value = current
}, { immediate: true })
const primaryJobsReady = computed(() => jobsQuery.isSuccess.value)
const filterOptionsQuery = useQuery({
  queryKey: ['job-filter-options'],
  queryFn: ({ signal }) => getJobFilters(signal),
  staleTime: 5 * 60_000,
})
const selectedCompanyQuery = useQuery({
  queryKey: computed(() => ['company-filter-label', filters.value.canonical_employer_id || '']),
  queryFn: ({ signal }) => getCompany(filters.value.canonical_employer_id || '', { page: 1, pageSize: 1 }, signal),
  enabled: computed(() => !!filters.value.canonical_employer_id),
  staleTime: 5 * 60_000,
})
const selectedCompanyName = computed(() => {
  const company = selectedCompanyQuery.data.value?.company
  return displayPublicSubject(
    company?.canonical_employer_name || company?.company_name || company?.company,
    '公司名称待确认',
  )
})
watch(() => filterOptionsQuery.data.value?.recruitingOrganizations, organizations => {
  if (!organizations?.length || !filters.value.canonical_employer_id || !filters.value.recruiting_organization_id) return
  const selected = organizations.find(item => item.value === filters.value.recruiting_organization_id)
  if (!selected || selected.canonical_employer_id !== filters.value.canonical_employer_id) {
    navigate({ ...filters.value, recruiting_organization_id: '', page: 1 }, false)
  }
})
const catalogStatsQuery = useQuery({
  queryKey: computed(() => ['job-catalog-stats', displayData.value?.dataGeneration || '0']),
  queryFn: ({ signal }) => getJobCatalogStats(signal),
  enabled: primaryJobsReady,
  staleTime: 5 * 60_000,
})
const companyCountQuery = useQuery({
  queryKey: ['companies-count'],
  queryFn: ({ signal }) => getCompanies({ page: 1, pageSize: 1 }, signal),
  enabled: computed(() => primaryJobsReady.value && catalogStatsQuery.isSuccess.value),
  staleTime: 5 * 60_000,
})
const catalogStats = computed(() => catalogStatsQuery.data.value?.catalogStats)
const detailQuery = useQuery({
  queryKey: computed(() => ['job', selectedId.value]),
  queryFn: ({ signal }) => getJob(selectedId.value, signal),
  enabled: computed(() => !!selectedId.value),
})

watch([viewMode, () => displayData.value?.items], ([mode, items]) => {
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
const setFilters = (value: JobFilters) => {
  const next = normalizeSubjectFilters(filters.value, { ...value, page: 1 },
    filterOptionsQuery.data.value?.recruitingOrganizations || [])
  navigate(next)
}
const setQuickFilter = (key: keyof JobFilters, value: string) => navigate({ ...filters.value, [key]: value, page: 1 })
const remove = (key: keyof JobFilters, value?: string) => {
  if ((key === 'location' || key === 'audience' || key === 'enterprise_nature') && value) {
    const values = String(filters.value[key] || '').split(',').filter(item => item && item !== value)
    navigate({ ...filters.value, [key]: values.join(','), page: 1 })
    return
  }
  navigate({ ...filters.value, [key]: '',
    ...(key === 'canonical_employer_id' ? { recruiting_organization_id: '' } : {}), page: 1 })
}
const clear = () => { navigate(clearFilters(filters.value)) }
const onPage = (page: number) => {
  if (jobsQuery.isFetching.value) return
  pageError.value = undefined
  pendingScroll.value = true
  navigate({ ...filters.value, page })
}
const onPageSize = (pageSize: number) => navigate({ ...filters.value, pageSize, page: 1 })
const onSort = (sort: string) => navigate({ ...filters.value, sort, page: 1 })
watch(() => jobsQuery.error.value, error => {
  if (!error || !displayData.value) return
  failedFilters.value = { ...filters.value }
  pageError.value = error
  const displayedPage = displayData.value.page
  if (filters.value.page !== displayedPage) navigate({ ...filters.value, page: displayedPage }, false)
})
watch([() => displayData.value?.page, () => jobsQuery.isFetching.value], ([resolvedPage, fetching]) => {
  if (fetching || resolvedPage !== filters.value.page) return
  if (pageError.value) return
  pageError.value = undefined
  failedFilters.value = undefined
  if (pendingScroll.value) {
    document.querySelector('.table-scroll')?.scrollTo({ top: 0 })
    document.querySelector('#job-results')?.scrollIntoView({ block: 'start' })
  }
  pendingScroll.value = false
})
const retryPage = () => {
  const target = failedFilters.value
  if (!target || jobsQuery.isFetching.value) return
  pageError.value = undefined
  navigate(target)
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
  syncRoute()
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

    <section class="quick-filters" aria-label="岗位快捷筛选">
      <LocationMultiSelect
        class="quick-location"
        :model-value="filters.location"
        allow-nationwide
        @update:model-value="setQuickFilter('location', $event)"
      />
      <RecruitmentTargetMultiSelect
        :model-value="filters.audience"
        :options="filterOptionsQuery.data.value?.audienceOptions || []"
        @update:model-value="setQuickFilter('audience', $event)"
      />
      <label>更新时间<select class="field" :value="filters.updated" @change="setQuickFilter('updated', ($event.target as HTMLSelectElement).value)"><option value="">不限</option><option value="1">24 小时内</option><option value="7">7 天内</option><option value="30">30 天内</option></select></label>
      <button type="button" class="more-filters" @click="ui.filterOpen = true"><SlidersHorizontal :size="16" />更多筛选</button>
      <button type="button" class="reset-filters" :disabled="!activeFilterCount" @click="clear"><RotateCcw :size="16" /><span>重置</span></button>
    </section>

    <div class="workspace">
      <section id="job-results" class="results" :aria-busy="jobsQuery.isFetching.value">
        <div class="control-strip">
          <div class="result-count" aria-live="polite">
            <strong>{{ (displayData?.total || 0).toLocaleString() }}</strong>
            <span>个独立岗位</span>
            <small v-if="catalogStats && companyCountQuery.data.value?.total">{{ catalogStats.splitJobs.toLocaleString() }} 个由合集逐岗拆分 · 覆盖 {{ companyCountQuery.data.value.total.toLocaleString() }} 家公司</small>
          </div>
          <p v-if="catalogStats?.pendingSplitRows" class="pending-note">另有 {{ catalogStats.pendingSplitRows.toLocaleString() }} 条明确招聘范围正在细分，仍可浏览</p>
          <SortSelect
            :model-value="filters.sort || 'recommended'"
            :is-vip="isVip"
            @update:model-value="onSort($event)"
          />
          <div class="view-toggle" role="group" aria-label="结果显示方式">
            <button type="button" :class="{ active: viewMode === 'browse' }" aria-label="使用职位列表工作台" @click="setView('browse')"><List :size="17" />列表</button>
            <button type="button" :class="{ active: viewMode === 'table' }" aria-label="使用对比表格" @click="setView('table')"><Table2 :size="17" />表格</button>
          </div>
        </div>

        <ActiveFilterChips
          :filters="filters"
          :canonical-employer-name="selectedCompanyName"
          :enterprise-nature-options="filterOptionsQuery.data.value?.enterpriseNatures || []"
          :recruiting-organization-options="filterOptionsQuery.data.value?.recruitingOrganizations || []"
          @remove="remove"
          @clear="clear"
        />
        <div v-if="duplicatePublicJobs.length" class="duplicate-warning" role="alert">
          当前页发现 {{ duplicatePublicJobs.length }} 组公开岗位内容完全相同；记录仍按 API 原样展示，总数未被前端修改。
        </div>
        <div v-if="jobsQuery.isFetching.value && displayData" class="browse-loading" role="status">正在加载第 {{ filters.page }} 页，当前岗位卡片会保留到请求完成</div>
        <div v-if="pageError && displayData" class="page-load-error" role="alert">目标页加载失败，已保留第 {{ displayData.page }} 页。<button type="button" @click="retryPage">重试</button></div>
        <SkeletonList v-if="jobsQuery.isPending.value && !displayData" />
        <ErrorState
          v-else-if="jobsQuery.isError.value && !displayData"
          :error="jobsQuery.error.value"
          @retry="jobsQuery.refetch()"
        />
        <EmptyState
          v-else-if="!displayData?.items.length"
          title="没有找到符合条件的岗位"
          description="尝试减少筛选条件，或清除全部筛选。"
        >
          <button class="button" @click="clear">清除筛选</button>
        </EmptyState>
        <template v-else>
          <div v-if="viewMode === 'browse'" class="browse-layout">
            <JobBrowseList
              :jobs="displayData.items"
              :selected="selectedId"
              @select="selectJob"
              @prefetch="prefetch"
              @status="(job, status) => statusMutation.mutate({ id: job.job_id, status })"
            />
            <ErrorState
              v-if="detailQuery.isError.value"
              class="browse-detail"
              :error="detailQuery.error.value"
              @retry="detailQuery.refetch()"
            />
            <JobDetailPanel
              v-else
              class="browse-detail"
              :class="{ 'detail-loading': detailQuery.isFetching.value }"
              :detail="detailQuery.data.value"
              :loading="detailQuery.isFetching.value"
              :is-vip="isVip"
              @intend="intend"
              @status="statusMutation.mutate({ id: selectedId, status: $event })"
              @note="saveNote"
              @external="external"
            />
          </div>
          <JobList
            v-else
            :jobs="displayData.items"
            :selected="selectedId"
            :is-vip="isVip"
            @select="selectJob"
            @prefetch="prefetch"
            @status="(job, status) => statusMutation.mutate({ id: job.job_id, status })"
          />
          <Pagination
            :page="displayData.page"
            :page-size="displayData.pageSize"
            :total="displayData.total"
            :total-pages="displayData.totalPages"
            :loading="jobsQuery.isFetching.value"
            :loading-page="filters.page"
            unit="条招聘目标"
            aria-label="岗位分页"
            @page="onPage"
            @page-size="onPageSize"
          />
        </template>
      </section>
    </div>

    <MobileFilterSheet
      :open="ui.filterOpen"
      :model-value="filters"
      :options="filterOptionsQuery.data.value"
      :total="displayData?.total || 0"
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
          <ErrorState
            v-if="detailQuery.isError.value"
            class="drawer-panel"
            :error="detailQuery.error.value"
            @retry="detailQuery.refetch()"
          />
          <JobDetailPanel
            v-else
            class="drawer-panel"
            :detail="detailQuery.data.value"
            :loading="detailQuery.isFetching.value"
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
.page { max-width: 1240px; margin: auto; padding: 12px 20px 24px; }
.command-bar { min-height: 54px; margin-bottom: 8px; }
.command-bar :deep(.search) { width: 100%; }
.quick-filters { position: sticky; z-index: 18; top: 63px; display: grid; grid-template-columns: minmax(300px, 1.5fr) minmax(150px, .65fr) minmax(130px, .55fr) auto 44px; gap: 8px; align-items: end; margin-bottom: 10px; padding: 10px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); box-shadow: var(--shadow-sm); }
.quick-filters>label:not(.remote-toggle) { display: grid; gap: 4px; color: var(--text-muted); font-size: 9px; }
.quick-filters .field { height: 42px; padding: 0 8px; }
.more-filters,.reset-filters { min-height: 42px; display: inline-flex; align-items: center; justify-content: center; gap: 5px; padding: 0 9px; border: 1px solid var(--border); border-radius: 7px; background: var(--surface); color: var(--primary); font-size: 10px; font-weight: 780; white-space: nowrap; }
.reset-filters { width: 42px; padding: 0; color: var(--text-muted); }.reset-filters span{display:none}.reset-filters:disabled{opacity:.45}
.workspace { display: block; }
.results { min-width: 0; }
.browse-loading,.page-load-error{margin:7px 0;padding:9px 12px;border-radius:8px;background:var(--primary-soft);color:var(--primary);font-size:11px;font-weight:750}.page-load-error{display:flex;align-items:center;justify-content:space-between;background:var(--danger-soft);color:var(--danger)}.page-load-error button{min-height:36px;padding:0 12px;border:1px solid currentColor;border-radius:7px;background:var(--surface);color:inherit;font-weight:800}
.duplicate-warning{margin:7px 0;padding:9px 12px;border-left:3px solid var(--jr-warning);border-radius:6px;background:var(--warning-soft);color:var(--text-secondary);font-size:var(--font-secondary);line-height:1.45}
.control-strip { min-height: 52px; display: flex; align-items: center; gap: 8px; margin-bottom: 7px; padding: 3px 5px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); }
.result-count { min-width: 180px; display: flex; align-items: baseline; gap: 6px; padding: 0 13px 0 7px; border-right: 1px solid var(--border); white-space: nowrap; }
.result-count strong { color: var(--primary); font-size: 20px; letter-spacing: 0; }
.result-count span { color: var(--text-secondary); font-size: 12px; font-weight: 720; }
.result-count small { margin-left: 5px; color: var(--text-muted); font-size: 10.5px; }
.pending-note { flex: 1 1 auto; margin: 0; color: var(--text-muted); font-size: 11px; }
.control-strip :deep(.sort) { flex: 0 0 auto; }
.view-toggle { display: flex; flex: 0 0 auto; gap: 3px; padding: 3px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface-subtle); }
.view-toggle button { min-height: 36px; display: inline-flex; align-items: center; gap: 5px; padding: 0 9px; border: 0; border-radius: 6px; background: transparent; color: var(--text-muted); font-size: 12px; font-weight: 750; }
.view-toggle button.active { background: var(--surface); color: var(--primary); box-shadow: 0 1px 5px color-mix(in srgb, var(--text-primary) 9%, transparent); }
.browse-layout { display: grid; grid-template-columns: minmax(400px, 440px) minmax(0, 1fr); gap: 12px; align-items: start; }
.browse-layout :deep(.rail){max-height:calc(100vh - 224px);overflow:auto;padding-right:5px}.browse-detail { top: 72px; height: calc(100vh - 224px); min-height: 430px; }
.browse-detail.detail-loading{height:310px;min-height:310px}
.drawer-layer { position: fixed; z-index: 80; inset: 0; background: rgb(25 31 57 / 34%); backdrop-filter: blur(2px); }
.drawer { position: absolute; top: 0; right: 0; bottom: 0; width: min(580px, calc(100vw - 80px)); padding-top: 52px; background: var(--surface); box-shadow: -18px 0 45px rgb(25 31 57 / 20%); }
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
  .command-bar { position: sticky; z-index: 20; top: 54px; display: block; min-height: auto; margin-bottom: 6px; padding: 6px 0 7px; background: var(--bg); }
  .workspace { display: block; }
  .control-strip { display: grid; grid-template-columns: 1fr auto; gap: 5px 8px; margin-bottom: 7px; padding: 0; overflow: visible; border: 0; background: transparent; }
  .result-count { min-width: 0; padding: 0; border: 0; }
  .result-count strong { font-size: 17px; }
  .result-count small, .pending-note { display: none; }
  .control-strip :deep(.sort) { grid-column: 2; grid-row: 1; }
  .view-toggle { display: none; }
  .drawer-layer { display: none; }
}
@media (max-width: 1100px) { .quick-filters { position: static; grid-template-columns: minmax(280px,1fr) repeat(2,minmax(130px,.45fr)) auto auto; } }
@media (max-width: 768px) { .quick-filters { display:none; } }

/* Launch readability pass. */
.command-bar,.quick-filters,.control-strip{border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}
.command-bar :deep(input),.quick-filters label,.quick-filters button,.quick-filters select,.more-filters,.reset-filters{font-size:15px}
.result-count strong{font-size:24px}.result-count span{font-size:14px}.view-toggle button{font-size:15px}.view-toggle button.active{background:var(--primary);color:var(--on-primary);box-shadow:none}
.browse-layout{gap:14px}.drawer{background:var(--surface)}
@media(max-width:768px){.page{padding:8px 10px 76px}.result-count strong{font-size:20px}.command-bar{background:var(--bg);box-shadow:none}.command-bar :deep(.search){height:44px;border-color:var(--border);box-shadow:var(--shadow-sm)}.control-strip{padding:2px 1px}.control-strip :deep(.sort){min-width:126px}.result-count span{font-size:13px}.browse-layout :deep(.rail){max-height:none;overflow:visible;padding-right:0}}
</style>
