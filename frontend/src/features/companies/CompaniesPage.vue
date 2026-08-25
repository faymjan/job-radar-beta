<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Bell, BellRing, Building2, BriefcaseBusiness, ChevronRight, CircleOff, MapPin, RotateCcw, Search, SlidersHorizontal, Sparkles, X } from 'lucide-vue-next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { useRoute, useRouter } from 'vue-router'
import { getCompanies, getCompanyFilters, setCompanyWatch } from '../../api/jobs'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import Pagination from '../jobs/Pagination.vue'
import { useUiStore } from '../../stores/ui'
import type { CompaniesResponse, CompanySummary } from '../../types'
import LocationMultiSelect from '../jobs/LocationMultiSelect.vue'
import { splitLocations } from '../jobs/locations'
import { displayEnterpriseNature, displayIndustry, displayPublicSubject } from '../jobs/presentation'

const queryClient = useQueryClient()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()
type CompanyStatus = 'all' | 'active' | 'inactive' | 'watched' | 'name_pending' | 'entity_review'
type CompanyRouteState = { keyword:string; status:CompanyStatus; sort:string; enterpriseNature:string; companyLocation:string; recruitmentRegion:string; page:number; pageSize:number }
const positiveInt = (value: unknown, fallback: number) => {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback
}
const statusFromRoute = (value: unknown): CompanyStatus => {
  const parsed = String(value || 'all')
  return ['all', 'active', 'inactive', 'watched', 'name_pending', 'entity_review'].includes(parsed) ? parsed as CompanyStatus : 'all'
}
const stateFromRoute = (): CompanyRouteState => ({
  keyword: String(route.query.keyword || ''),
  status: statusFromRoute(route.query.status),
  sort: String(route.query.sort || 'quality'),
  enterpriseNature: String(route.query.enterprise_nature || route.query.enterpriseNature || route.query.companyNature || ''),
  companyLocation: String(route.query.companyLocation || ''),
  recruitmentRegion: String(route.query.recruitmentRegion || ''),
  page: positiveInt(route.query.page, 1),
  pageSize: positiveInt(route.query.pageSize || route.query.page_size, 12),
})
const initial = stateFromRoute()
const keyword = ref(initial.keyword)
const keywordDraft = ref(initial.keyword)
const status = ref<CompanyStatus>(initial.status)
const sort = ref(initial.sort)
const enterpriseNature = ref(initial.enterpriseNature)
const companyLocation = ref(initial.companyLocation)
const recruitmentRegion = ref(initial.recruitmentRegion)
const moreOpen = ref(false)
const page = ref(initial.page)
const pageSize = ref(initial.pageSize)
const pageError = ref<unknown>()
const failedState = ref<CompanyRouteState>()
const pendingScroll = ref(false)
const displayData = ref<CompaniesResponse>()
const companyStatuses = [
  { value: 'all', label: '全部公司', icon: Building2 },
  { value: 'active', label: '当前有在招', icon: BriefcaseBusiness },
  { value: 'inactive', label: '暂无在招', icon: CircleOff },
  { value: 'watched', label: '我关注的公司', icon: BellRing },
  { value: 'name_pending', label: '名称待核验', icon: CircleOff },
  { value: 'entity_review', label: '主体待确认', icon: CircleOff },
] as const
const params = computed(() => ({ keyword: keyword.value, status: status.value, sort: sort.value, enterprise_nature: enterpriseNature.value, companyLocation: companyLocation.value, recruitmentRegion: recruitmentRegion.value, page: page.value, pageSize: pageSize.value }))
const query = useQuery({
  queryKey: computed(() => ['companies', params.value]),
  queryFn: ({ signal }) => getCompanies(params.value, signal),
  placeholderData: previous => previous,
})
const filterOptionsQuery = useQuery({ queryKey: ['company-filters'], queryFn: ({ signal }) => getCompanyFilters(signal), staleTime: 5 * 60_000 })
watch([() => query.data.value, () => query.isFetching.value, () => query.error.value], ([data, fetching, error]) => {
  if (!fetching && !error && data && data.page === page.value) displayData.value = data
}, { immediate: true })
const queryFor = (value: CompanyRouteState) => ({
  ...(value.keyword ? { keyword: value.keyword } : {}),
  ...(value.status !== 'all' ? { status: value.status } : {}),
  ...(value.sort !== 'quality' ? { sort: value.sort } : {}),
  ...(value.enterpriseNature ? { enterprise_nature: value.enterpriseNature } : {}),
  ...(value.companyLocation ? { companyLocation: value.companyLocation } : {}),
  ...(value.recruitmentRegion ? { recruitmentRegion: value.recruitmentRegion } : {}),
  ...(value.page !== 1 ? { page: String(value.page) } : {}),
  ...(value.pageSize !== 12 ? { pageSize: String(value.pageSize) } : {}),
})
const currentState = (): CompanyRouteState => ({ keyword: keyword.value, status: status.value, sort: sort.value, enterpriseNature: enterpriseNature.value, companyLocation: companyLocation.value, recruitmentRegion: recruitmentRegion.value, page: page.value, pageSize: pageSize.value })
const sameState = (left: CompanyRouteState, right: CompanyRouteState) => JSON.stringify(left) === JSON.stringify(right)
const navigate = (value: CompanyRouteState, history = true) => {
  const query = queryFor(value)
  if (JSON.stringify(route.query) === JSON.stringify(query)) return
  return history ? router.push({ query }) : router.replace({ query })
}
watch(() => route.query, () => {
  const next = stateFromRoute()
  if (!sameState(next, currentState())) {
    keyword.value = next.keyword
    keywordDraft.value = next.keyword
    status.value = next.status
    sort.value = next.sort
    enterpriseNature.value = next.enterpriseNature
    companyLocation.value = next.companyLocation
    recruitmentRegion.value = next.recruitmentRegion
    page.value = next.page
    pageSize.value = next.pageSize
  }
}, { deep: true })
watch([keyword, status, sort, enterpriseNature, companyLocation, recruitmentRegion, page, pageSize], () => {
  const next = currentState()
  if (!sameState(next, stateFromRoute())) navigate(next, false)
})
let keywordTimer: ReturnType<typeof setTimeout> | undefined
const updateKeyword = (value: string) => {
  keywordDraft.value = value
  if (keywordTimer) clearTimeout(keywordTimer)
  keywordTimer = setTimeout(() => navigate({ ...currentState(), keyword: value.trim(), page: 1 }, false), 300)
}
const updateStatus = (value: CompanyStatus) => navigate({ ...currentState(), status: value, page: 1 })
const updateSort = (value: string) => navigate({ ...currentState(), sort: value, page: 1 })
const updateFilter = (key: 'enterpriseNature'|'companyLocation'|'recruitmentRegion', value: string) => navigate({ ...currentState(), [key]: value, page: 1 })
const selectedNatures = computed(() => enterpriseNature.value.split(',').filter(Boolean))
const toggleNature = (value: string, checked: boolean) => {
  const next = selectedNatures.value.filter(item => item !== value)
  if (checked) next.push(value)
  updateFilter('enterpriseNature', next.join(','))
}
const resetFilters = () => navigate({ keyword: '', status: 'all', sort: 'quality', enterpriseNature: '', companyLocation: '', recruitmentRegion: '', page: 1, pageSize: pageSize.value })
type CompanyFilterKey = 'keyword'|'status'|'enterpriseNature'|'companyLocation'|'recruitmentRegion'
const companyFilterChips = computed(() => {
  const chips: Array<{ id:string; key:CompanyFilterKey; value?:string; label:string }> = []
  if (keyword.value) chips.push({ id: 'keyword', key: 'keyword', label: `搜索：${keyword.value}` })
  if (status.value !== 'all') chips.push({ id: 'status', key: 'status', label: companyStatuses.find(item => item.value === status.value)?.label || status.value })
  selectedNatures.value.forEach(value => chips.push({ id: `enterpriseNature:${value}`, key: 'enterpriseNature', value, label: `企业性质：${value}` }))
  splitLocations(companyLocation.value).forEach(value => chips.push({ id: `companyLocation:${value}`, key: 'companyLocation', value, label: `公司所在地：${value}` }))
  splitLocations(recruitmentRegion.value).forEach(value => chips.push({ id: `recruitmentRegion:${value}`, key: 'recruitmentRegion', value, label: `招聘地区：${value}` }))
  return chips
})
const removeCompanyFilter = (key: CompanyFilterKey, value?: string) => {
  const next = currentState()
  if (key === 'keyword') {
    keywordDraft.value = ''
    navigate({ ...next, keyword: '', page: 1 })
  } else if (key === 'status') navigate({ ...next, status: 'all', page: 1 })
  else if (key === 'enterpriseNature' && value) {
    navigate({ ...next, enterpriseNature: selectedNatures.value.filter(item => item !== value).join(','), page: 1 })
  } else if ((key === 'companyLocation' || key === 'recruitmentRegion') && value) {
    const remaining = splitLocations(next[key]).filter(item => item !== value).join(',')
    navigate({ ...next, [key]: remaining, page: 1 })
  } else navigate({ ...next, [key]: '', page: 1 })
}
const updatePage = (value: number) => {
  if (query.isFetching.value) return
  pageError.value = undefined
  pendingScroll.value = true
  navigate({ ...currentState(), page: value })
}
const updatePageSize = (value: number) => navigate({ ...currentState(), pageSize: value, page: 1 })
watch(() => query.error.value, error => {
  if (!error || !displayData.value) return
  failedState.value = currentState()
  pageError.value = error
  const displayedPage = displayData.value.page
  if (page.value !== displayedPage) navigate({ ...currentState(), page: displayedPage }, false)
})
watch([() => displayData.value?.page, () => query.isFetching.value], ([resolvedPage, fetching]) => {
  if (fetching || resolvedPage !== page.value) return
  if (pageError.value) return
  pageError.value = undefined
  failedState.value = undefined
  if (pendingScroll.value) document.querySelector('.company-grid')?.scrollIntoView({ block: 'start' })
  pendingScroll.value = false
})
const retryPage = () => {
  const target = failedState.value
  if (!target || query.isFetching.value) return
  pageError.value = undefined
  navigate(target)
}
const watchMutation = useMutation({
  mutationFn: ({ key, enabled }: { key: string; enabled: boolean }) => setCompanyWatch(key, enabled),
  onSuccess: (_data, variables) => {
    queryClient.invalidateQueries({ queryKey: ['companies'] })
    ui.toast(variables.enabled ? '已关注公司，有新岗位时会进入提醒候选' : '已取消关注')
  },
  onError: () => ui.toast('公司关注更新失败'),
})
const companyTone = (name: string) => `tone-${[...name].reduce((sum, char) => sum + (char.codePointAt(0) || 0), 0) % 5}`
const companyName = (company: CompanySummary) => displayPublicSubject(
  company.canonical_employer_name || company.company_name || company.company,
  '公司名称待确认',
)
const companyMeta = (company: CompanySummary) => [
  company.company_name_review_label,
  displayIndustry(company),
  displayEnterpriseNature(company),
].filter(Boolean)
const publicJobCount = (company: CompanySummary) => Number.isInteger(company.public_job_count) && company.public_job_count >= 0
  ? company.public_job_count
  : null
const companySummary = (company: CompanySummary) => {
  const summary = company.summary_text?.trim() || ''
  return /^(目前|当前)有\s*\d+\s*个公开招聘岗位(?:[，,。]|$)/.test(summary) ? '' : summary
}
const recruitmentRegions = (company: CompanySummary) => splitLocations((company.recruitment_regions || company.locations || []).join(','))
const visibleRecruitmentRegions = (company: CompanySummary) => recruitmentRegions(company).slice(0, 3)
const remainingRecruitmentRegionCount = (company: CompanySummary) => Math.max(0, recruitmentRegions(company).length - 3)
onBeforeUnmount(() => { if (keywordTimer) clearTimeout(keywordTimer) })
onMounted(() => {
  if ((route.query.companyNature || route.query.enterpriseNature) && !route.query.enterprise_nature) {
    navigate(currentState(), false)
  }
})
</script>

<template>
  <main class="companies-page">
    <section class="company-hero">
      <div>
        <span>COMPANY RADAR</span>
        <h1>浏览全部用人单位</h1>
        <p>同一公司的岗位集中在一个主页，关注后持续查看新增、变更和临近截止岗位。</p>
      </div>
      <div class="hero-actions">
        <RouterLink class="watch-link" to="/jobs-next/account/companies"><BellRing :size="16" />打开我的监控</RouterLink>
        <div class="hero-stat"><Building2 /><strong>{{ displayData?.total.toLocaleString() || 0 }}</strong><small>{{ status === 'all' ? '家公开用人单位' : '家符合筛选的单位' }}</small></div>
      </div>
    </section>

    <section class="company-toolbar">
      <label><Search :size="18" /><span class="sr-only">搜索公司</span><input :value="keywordDraft" placeholder="搜索公司或行业" @input="updateKeyword(($event.target as HTMLInputElement).value)" /></label>
      <div class="status-tabs" role="tablist" aria-label="公司范围">
        <button v-for="item in companyStatuses" :key="item.value" :class="{ active: status === item.value }" type="button" role="tab"
          :aria-selected="status === item.value" @click="updateStatus(item.value)">
          <component :is="item.icon" :size="16" />{{ item.label }}
        </button>
      </div>
      <div class="mobile-catalog-controls">
        <select :value="sort" aria-label="公司排序" @change="updateSort(($event.target as HTMLSelectElement).value)">
          <option value="quality">综合质量</option><option value="jobs">在招岗位最多</option><option value="updated">最近更新</option><option value="name">公司名称</option>
        </select>
        <button type="button" class="mobile-filter-toggle" :aria-expanded="moreOpen" aria-controls="company-filter-panel" @click="moreOpen = !moreOpen"><SlidersHorizontal :size="16" />筛选</button>
      </div>
    </section>

    <section id="company-filter-panel" :class="['company-filters', { 'mobile-open': moreOpen }]" aria-label="公司筛选">
      <fieldset class="company-natures">
        <legend>企业性质</legend>
        <label v-for="item in filterOptionsQuery.data.value?.enterpriseNatures || []" :key="item.value">
          <input type="checkbox" :checked="selectedNatures.includes(item.value)" @change="toggleNature(item.value, ($event.target as HTMLInputElement).checked)" />
          <span>{{ item.label }}</span><small>{{ item.count.toLocaleString() }}</small>
        </label>
      </fieldset>
      <LocationMultiSelect label="公司所在地" hint="企业自身已核验的所在地" :model-value="companyLocation" @update:model-value="updateFilter('companyLocation', $event)" />
      <LocationMultiSelect label="招聘地区" hint="当前岗位工作地点，不作为公司所在地" :model-value="recruitmentRegion" @update:model-value="updateFilter('recruitmentRegion', $event)" />
      <div class="more-company-wrap">
        <button type="button" class="more-company-filters" :aria-expanded="moreOpen" aria-controls="company-filter-note" @click="moreOpen = !moreOpen"><SlidersHorizontal :size="16" />更多筛选</button>
        <div v-if="moreOpen" id="company-filter-note" class="filter-note" role="note">
          <strong>地点口径</strong>
          <p>公司所在地仅使用已核验的企业地点；招聘地区来自当前岗位工作地点，两者不会混用。</p>
        </div>
      </div>
      <button type="button" class="reset-company-filters" @click="resetFilters"><RotateCcw :size="16" />一键重置</button>
    </section>

    <div v-if="companyFilterChips.length" class="company-filter-chips" aria-label="已选筛选条件">
      <span>已选条件</span>
      <button v-for="chip in companyFilterChips" :key="chip.id" type="button" :aria-label="`移除${chip.label}`" @click="removeCompanyFilter(chip.key, chip.value)">{{ chip.label }}<X :size="14" /></button>
      <button type="button" class="clear" @click="resetFilters">清除全部</button>
    </div>

    <div v-if="query.isFetching.value && displayData" class="browse-loading" role="status">正在加载第 {{ page }} 页，公司卡片会在请求完成后更新</div>
    <div v-if="pageError && displayData" class="page-load-error" role="alert">目标页加载失败，已保留第 {{ displayData.page }} 页。<button type="button" @click="retryPage">重试</button></div>
    <SkeletonList v-if="query.isPending.value && !displayData" />
    <ErrorState v-else-if="query.isError.value && !displayData" :error="query.error.value" @retry="query.refetch()" />
    <section v-else-if="displayData?.items.length" class="company-grid" aria-label="公开用人单位" :aria-busy="query.isFetching.value">
      <article v-for="company in displayData.items" :key="company.company_key" data-testid="company-card" :data-company-key="company.company_key">
        <header>
          <span :class="['company-mark', companyTone(companyName(company))]">{{ companyName(company).slice(0,2) }}</span>
          <div>
            <h2>{{ companyName(company) }}</h2>
            <p v-if="companyMeta(company).length">{{ companyMeta(company).join(' · ') }}</p>
          </div>
          <button type="button" data-testid="watch-toggle" :data-watched="company.is_watched ? 'true' : 'false'"
            :aria-label="company.is_watched ? `取消关注${companyName(company)}` : `关注${companyName(company)}`"
            @click="watchMutation.mutate({key:company.company_key,enabled:!company.is_watched})">
            <BellRing v-if="company.is_watched" :size="17" /><Bell v-else :size="17" />
          </button>
        </header>
        <p v-if="companySummary(company)" class="company-summary">{{ companySummary(company) }}</p>
        <div :class="['company-count', { inactive: publicJobCount(company) === 0, pending: publicJobCount(company) === null }]">
          <span>{{ publicJobCount(company) === null ? '岗位数整理中' : '在招岗位' }}</span><strong v-if="publicJobCount(company) !== null">{{ publicJobCount(company) }}</strong><em v-if="company.urgent_count">{{ company.urgent_count }} 个即将截止</em>
        </div>
        <div v-if="recruitmentRegions(company).length" class="locations">
          <MapPin :size="15" />
          <strong>招聘地区</strong>
          <span v-for="location in visibleRecruitmentRegions(company)" :key="location">{{ location }}</span>
          <span v-if="remainingRecruitmentRegionCount(company)">等 {{ remainingRecruitmentRegionCount(company) }} 地</span>
        </div>
        <footer>
          <small v-if="company.last_updated">最近更新 {{ company.last_updated.slice(0,10) }}</small>
            <RouterLink :to="{ path: `/jobs-next/companies/${company.company_key}`, query: company.company_name_status && company.company_name_status !== 'VERIFIED' ? { companyNameStatus: company.company_name_status } : undefined }">查看全部岗位 <ChevronRight :size="16" /></RouterLink>
        </footer>
      </article>
    </section>
    <div v-else class="empty"><Sparkles /><strong>还没有符合条件的用人单位</strong><p>调整关键词或公司范围后重试。</p></div>
    <Pagination v-if="displayData" :page="displayData.page" :page-size="displayData.pageSize"
      :total="displayData.total" :total-pages="displayData.totalPages" :loading="query.isFetching.value" :loading-page="page" unit="家公司" @page="updatePage" @page-size="updatePageSize" />
  </main>
</template>

<style scoped>
.companies-page{width:min(1400px,100%);margin:auto;padding:18px 24px 90px}.company-hero{display:flex;align-items:center;justify-content:space-between;gap:24px;padding:26px 28px;border:1px solid color-mix(in srgb,var(--primary) 18%,var(--border));border-radius:18px;background:linear-gradient(128deg,color-mix(in srgb,var(--teal-soft) 82%,var(--surface)),var(--surface) 48%,color-mix(in srgb,var(--violet-soft) 74%,var(--surface)) 76%,var(--orange-soft));box-shadow:var(--shadow)}.company-hero>div>span{color:var(--teal);font-size:10px;font-weight:900;letter-spacing:0}.company-hero h1{margin:5px 0 6px;font-size:28px;letter-spacing:0}.company-hero p{margin:0;color:var(--text-secondary)}.hero-actions{display:flex;align-items:center;gap:10px}.watch-link{display:flex;align-items:center;gap:6px;min-height:42px;padding:0 11px;border:1px solid color-mix(in srgb,var(--violet) 26%,var(--border));border-radius:9px;background:var(--violet-soft);color:var(--violet);font-size:11px;font-weight:800;text-decoration:none}.hero-stat{min-width:158px;display:grid;grid-template-columns:auto 1fr;align-items:center;gap:0 10px;padding:15px 17px;border:1px solid var(--glass-border);border-radius:14px;background:var(--glass-bg-strong);box-shadow:var(--glass-shadow);color:var(--primary)}.hero-stat svg{grid-row:1/3}.hero-stat strong{font-size:27px;line-height:1}.hero-stat small{color:var(--text-muted)}.company-toolbar{display:grid;grid-template-columns:minmax(260px,1fr) auto 170px;gap:9px;margin:14px 0}.company-toolbar label{min-height:48px;display:flex;align-items:center;gap:8px;padding:0 13px;border:1px solid var(--border);border-radius:11px;background:var(--surface);box-shadow:var(--shadow-sm);color:var(--text-muted)}.company-toolbar input{width:100%;border:0;background:transparent;color:var(--text-primary)}.company-toolbar button,.company-toolbar select{min-height:48px;padding:0 14px;border:1px solid var(--border);border-radius:11px;background:var(--surface);color:var(--text-secondary);font-weight:750}.company-toolbar button{display:flex;align-items:center;gap:6px}.company-toolbar button.active{border-color:color-mix(in srgb,var(--violet) 30%,var(--border));background:var(--violet-soft);color:var(--violet)}.company-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.company-grid article{display:flex;min-width:0;min-height:258px;flex-direction:column;padding:18px 18px 13px;border:1px solid var(--border);border-radius:14px;background:var(--surface);box-shadow:var(--shadow-sm);transition:transform var(--motion-fast),box-shadow var(--motion),border-color var(--motion-fast)}.company-grid article:hover{transform:translateY(-2px);border-color:color-mix(in srgb,var(--primary) 30%,var(--border));box-shadow:var(--shadow)}article header{display:grid;grid-template-columns:44px minmax(0,1fr) 44px;align-items:center;gap:10px}.company-mark{width:44px;height:44px;display:grid;place-items:center;border-radius:12px;background:var(--primary-soft);color:var(--primary);font-size:11px;font-weight:900}.company-mark.tone-1{background:var(--teal-soft);color:var(--teal)}.company-mark.tone-2{background:var(--violet-soft);color:var(--violet)}.company-mark.tone-3{background:var(--orange-soft);color:var(--orange)}.company-mark.tone-4{background:var(--success-soft);color:var(--success)}article h2{overflow:hidden;margin:0;font-size:17px;text-overflow:ellipsis;white-space:nowrap}article header p{overflow:hidden;margin:2px 0 0;color:var(--text-muted);font-size:11px;text-overflow:ellipsis;white-space:nowrap}article header button{width:44px;height:44px;border:0;border-radius:10px;background:var(--surface-subtle);color:var(--violet)}.company-count{display:flex;align-items:baseline;gap:6px;margin:18px 0 10px}.company-count strong{color:var(--primary);font-size:28px}.company-count span{color:var(--text-secondary);font-size:12px}.company-count em{margin-left:auto;padding:3px 6px;border-radius:5px;background:var(--danger-soft);color:var(--danger);font-size:9px;font-style:normal;font-weight:800}.company-location,.locations{display:flex;align-items:flex-start;gap:5px;margin-top:6px;overflow:hidden;color:var(--text-muted);font-size:10px}.company-location svg,.locations svg{flex:0 0 auto;margin-top:3px}.company-location strong,.locations strong{flex:0 0 auto;color:var(--text-secondary);font-size:9px}.company-location span,.locations span{flex:0 0 auto;padding:3px 6px;border-radius:5px;background:var(--surface-subtle);font-size:10px}.reputation{display:flex;align-items:center;gap:6px;min-height:28px;margin-top:8px;padding:5px 7px;border-radius:6px;background:var(--violet-soft);color:var(--violet);font-size:10px}.company-grid footer{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:auto -4px 0;padding-top:12px;border-top:1px solid var(--border)}footer small{color:var(--text-muted);font-size:9px}footer a{min-height:44px;display:flex;align-items:center;gap:3px;color:var(--primary);font-size:12px;font-weight:800;text-decoration:none}.empty{min-height:320px;display:grid;place-content:center;justify-items:center;color:var(--text-muted)}.empty svg{color:var(--violet)}.empty strong{margin-top:10px;color:var(--text-primary);font-size:17px}.empty p{margin:4px}
.status-tabs{display:flex;min-width:0;gap:5px;overflow:auto;padding:3px;border:1px solid var(--border);border-radius:11px;background:var(--surface-subtle)}.status-tabs button{display:flex;min-height:40px;align-items:center;justify-content:center;flex:1;gap:5px;padding:0 9px;border:0;border-radius:8px;background:transparent;color:var(--text-secondary);font-size:11px;font-weight:750;white-space:nowrap}.status-tabs button.active{background:var(--surface);color:var(--primary);box-shadow:var(--shadow-sm)}.company-toolbar{grid-template-columns:minmax(260px,1fr) minmax(0,2fr) 170px}
.company-filters{position:sticky;z-index:17;top:67px;display:grid;grid-template-columns:minmax(300px,1.4fr) minmax(230px,1fr) minmax(230px,1fr) auto auto;gap:8px;align-items:start;margin:-5px 0 12px;padding:10px;border:1px solid var(--border);border-radius:8px;background:color-mix(in srgb,var(--surface) 96%,transparent);box-shadow:var(--shadow-sm);backdrop-filter:blur(12px)}.company-filters>label{display:grid;gap:5px;color:var(--text-secondary);font-size:15px;font-weight:650}.company-filters .field{height:44px;padding:0 9px;font-size:15px}.company-natures{display:flex;flex-wrap:wrap;gap:5px;margin:0;padding:7px;border:1px solid var(--border);border-radius:7px}.company-natures legend{padding:0 4px;color:var(--text-secondary);font-size:14px;font-weight:700}.company-natures label{display:flex;align-items:center;gap:4px;padding:3px 5px;border-radius:4px;background:var(--surface-subtle);font-size:12px}.company-natures label:has(input:checked){background:var(--primary-soft);color:var(--primary)}.company-natures input{accent-color:var(--primary)}.company-natures small{color:var(--text-muted)}.reset-company-filters,.more-company-filters{min-height:44px;display:inline-flex;align-items:center;justify-content:center;gap:6px;margin-top:24px;padding:0 11px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--primary);font-size:15px;font-weight:780;white-space:nowrap}.more-company-wrap{position:relative}.filter-note{position:absolute;z-index:35;top:73px;right:0;width:300px;padding:12px;border:1px solid var(--border-strong);border-radius:8px;background:var(--surface-raised);box-shadow:var(--shadow-lg)}.filter-note strong{font-size:15px}.filter-note p{margin:5px 0 0;color:var(--text-secondary);font-size:14px;line-height:1.55}.company-filter-chips{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:-2px 0 12px}.company-filter-chips>span{color:var(--text-secondary);font-size:14px;font-weight:750}.company-filter-chips button{min-height:36px;display:inline-flex;align-items:center;gap:5px;padding:4px 10px;border:1px solid color-mix(in srgb,var(--primary) 34%,var(--border));border-radius:7px;background:var(--primary-soft);color:var(--primary);font-size:14px;font-weight:700}.company-filter-chips .clear{border-color:transparent;background:transparent;color:var(--text-muted)}.company-summary{display:-webkit-box;overflow:hidden;min-height:3em;margin:12px 0 0;color:var(--text-secondary);font-size:11px;line-height:1.5;-webkit-box-orient:vertical;-webkit-line-clamp:2}.company-grid article{border-radius:8px}.company-mark{border-radius:8px}
.browse-loading,.page-load-error{margin:8px 0;padding:9px 12px;border-radius:8px;background:var(--primary-soft);color:var(--primary);font-size:11px;font-weight:750}.page-load-error{display:flex;align-items:center;justify-content:space-between;background:var(--danger-soft);color:var(--danger)}.page-load-error button{min-height:36px;padding:0 12px;border:1px solid currentColor;border-radius:7px;background:var(--surface);color:inherit;font-weight:800}
.location-verified{margin-left:2px;padding:1px 5px;border-radius:4px;background:color-mix(in srgb,var(--success) 12%,var(--surface));color:var(--success);font-size:9px;font-style:normal;font-weight:800}
@media(max-width:1200px){.company-filters{position:static;grid-template-columns:1fr 1fr}.company-filters>:nth-child(n+3){grid-column:span 1}.more-company-filters,.reset-company-filters{width:100%;margin-top:0}.filter-note{top:50px;right:auto;left:0}}@media(max-width:1050px){.company-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:700px){.companies-page{padding:12px 12px 84px}.company-hero{align-items:flex-start;flex-direction:column;padding:20px}.company-hero h1{font-size:23px}.hero-stat{width:100%}.company-toolbar{grid-template-columns:1fr}.company-toolbar select{grid-column:1/-1}.status-tabs{display:grid;grid-row:2;grid-template-columns:1fr 1fr;overflow:visible}.company-filters{grid-template-columns:1fr}.company-filters>*{grid-column:1!important}.filter-note{position:static;width:auto;margin-top:6px}.company-filter-chips>span{flex:1 0 100%}.company-grid{grid-template-columns:1fr}}

/* Launch readability pass. */
.company-hero{border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}.company-hero>div>span{font-size:13px}.company-hero h1{font-size:28px}.company-hero p{font-size:15px;line-height:1.6}.watch-link,.hero-stat small{font-size:14px}.hero-stat{border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle);box-shadow:none}
.company-toolbar label,.company-toolbar input,.company-toolbar button,.company-toolbar select,.status-tabs button,.company-filters>label,.reset-company-filters{font-size:15px}.status-tabs button.active{background:var(--primary);color:var(--on-primary);box-shadow:none}.company-grid article{border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}article h2{font-size:18px}article header p,.company-summary,.company-count span,.company-location,.locations,.company-location strong,.locations strong,.company-location span,.locations span,.reputation,footer small,footer a{font-size:13px}.company-summary{min-height:3.2em;font-size:15px;line-height:1.6}.company-count em,.location-verified{font-size:13px}.company-mark{font-size:15px}
@media(max-width:700px){.company-hero h1{font-size:24px}.company-toolbar,.company-filters{border-radius:8px}}

/* Public company catalog: hierarchy comes from spacing and typography, not decorative blocks. */
.company-hero{min-height:0;padding:18px 22px;border:0;border-left:4px solid var(--primary);background:var(--surface);box-shadow:var(--shadow-sm)}
.company-hero>div>span{color:var(--primary);font-size:14px}.company-hero h1{margin:3px 0 4px;font-size:28px;line-height:1.25}.company-hero p{max-width:720px;font-size:15px;line-height:1.55}.hero-stat{min-width:146px;padding:11px 14px;background:var(--surface-subtle)}.hero-stat strong{font-size:26px}.watch-link{border:0;background:var(--violet-soft)}
.company-toolbar{margin:12px 0 8px}.company-toolbar label,.company-toolbar select{border-color:transparent;box-shadow:var(--shadow-sm)}.status-tabs{border:0;background:var(--surface-subtle)}.status-tabs button.active{background:var(--primary);color:var(--on-primary)}
.company-grid{gap:16px}.company-grid article{min-height:264px;padding:19px 19px 14px;border:0;border-radius:8px;box-shadow:var(--shadow-sm)}.company-grid article:hover{outline:1px solid color-mix(in srgb,var(--primary) 36%,var(--border));border-color:transparent;box-shadow:var(--shadow)}.company-grid article:has(.company-count.inactive){background:color-mix(in srgb,var(--surface-subtle) 54%,var(--surface));box-shadow:none}.company-grid article:has(.company-count.inactive) .company-mark{opacity:.72}
article header{grid-template-columns:46px minmax(0,1fr) 40px;gap:11px}.company-mark{width:46px;height:46px;border-radius:8px;font-size:15px}article h2{font-size:18px;line-height:1.35}article header p{margin-top:3px;font-size:14px}.company-grid article header button{width:40px;height:40px;background:transparent;color:var(--text-muted)}.company-grid article header button:hover{background:var(--primary-soft);color:var(--primary)}
.company-summary{min-height:3.1em;margin:14px 0 0;color:var(--text-secondary);font-size:15px;line-height:1.6}.company-count{gap:8px;margin:17px 0 11px}.company-count span{order:1;color:var(--text-secondary);font-size:15px;font-weight:720}.company-count strong{order:2;color:var(--primary);font-size:30px;line-height:1}.company-count em{order:3;margin-left:auto;font-size:13px}.company-count.inactive strong{color:var(--text-muted)}.company-count.inactive span{color:var(--text-muted)}
.locations{align-items:center;gap:6px;margin-top:0;color:var(--text-secondary);font-size:14px}.locations svg{margin:0;color:var(--primary)}.locations strong{font-size:14px}.locations span{padding:0;background:transparent;color:var(--text-secondary);font-size:14px}.locations span+span::before{content:'·';margin-right:6px;color:var(--text-muted)}
.company-grid footer{margin:18px 0 0;padding-top:10px;border-top-color:color-mix(in srgb,var(--border) 70%,transparent)}.company-grid footer small{font-size:14px}.company-grid footer a{font-size:15px}
.mobile-catalog-controls{display:contents}.company-toolbar .mobile-filter-toggle{display:none}
@media(max-width:700px){.companies-page{padding:10px 12px 84px}.company-hero{padding:16px 15px;gap:12px}.company-hero h1{font-size:25px}.hero-actions{width:100%;justify-content:space-between}.hero-stat{min-width:132px;width:auto}.company-toolbar{gap:8px}.company-toolbar label{min-height:46px}.company-toolbar .mobile-catalog-controls{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px}.company-toolbar select{grid-column:auto}.company-toolbar .mobile-filter-toggle{min-height:48px;display:inline-flex;align-items:center;justify-content:center;gap:6px;border:0;border-radius:8px;background:var(--primary);color:var(--on-primary);font-size:15px;font-weight:800}.company-filters{display:none}.company-filters.mobile-open{display:grid;margin-top:0}.company-grid{gap:12px}.company-grid article{min-height:250px;padding:16px}.company-summary{margin-top:12px;font-size:15px}.company-count{margin:14px 0 10px}.company-count strong{font-size:28px}.locations{align-items:flex-start;flex-wrap:wrap;line-height:1.5}.locations strong{margin-right:2px}.company-grid footer{margin-top:15px}.company-grid footer small,.company-grid footer a{font-size:14px}}
/* Unified recruitment catalog visual layer. */
.companies-page{width:min(1240px,100%);padding:14px 20px 80px}.company-hero{padding:16px 20px;border-left:3px solid var(--jr-brand)}.company-hero h1{font-size:var(--font-page-title)}.company-hero p{font-size:var(--font-body)}.hero-stat{background:var(--jr-brand-soft)}.hero-stat strong{color:var(--jr-brand-active)}.watch-link{background:var(--jr-tag-bg);color:var(--text-secondary)}
.company-toolbar label,.company-toolbar select{min-height:44px;border:1px solid var(--jr-border);box-shadow:none}.status-tabs{background:var(--jr-tag-bg)}.company-toolbar button,.status-tabs button{font-size:var(--font-button)}.company-filters{top:63px;border-color:var(--jr-border);box-shadow:var(--shadow-sm)}.company-filters>label,.company-filters .field,.reset-company-filters,.more-company-filters{font-size:var(--font-button)}
.company-grid{gap:12px}.company-grid article{min-height:246px;padding:17px;border:1px solid var(--jr-border);box-shadow:var(--shadow-sm)}.company-grid article:hover{outline:0;border-color:var(--jr-brand-border);box-shadow:var(--shadow-sm)}.company-grid article:has(.company-count.inactive){background:var(--surface);opacity:.78}.company-mark,.company-mark.tone-1,.company-mark.tone-2,.company-mark.tone-3,.company-mark.tone-4{background:var(--jr-brand-soft);color:var(--jr-brand-active)}article h2{font-size:var(--font-card-title)}article header p{font-size:var(--font-secondary)}.company-summary{min-height:2.9em;margin-top:12px;font-size:var(--font-body);line-height:1.45}.company-count{margin:13px 0 9px}.company-count span{font-size:var(--font-body)}.company-count strong{font-size:26px}.company-count em{font-size:var(--font-caption)}.locations,.locations strong,.locations span{font-size:var(--font-secondary)}.company-grid footer{margin-top:14px}.company-grid footer small{font-size:var(--font-caption)}.company-grid footer a{font-size:var(--font-button)}
@media(max-width:767px){.companies-page{padding:8px 10px 74px}.company-hero{padding:12px 14px;gap:8px}.company-hero>div>span{font-size:var(--font-caption)}.company-hero h1{margin-top:2px;font-size:var(--font-page-title)}.company-hero p{display:-webkit-box;overflow:hidden;font-size:var(--font-secondary);line-height:1.4;-webkit-box-orient:vertical;-webkit-line-clamp:2}.hero-actions{gap:8px}.watch-link{min-height:38px;font-size:var(--font-button)}.hero-stat{min-width:126px;padding:9px 11px}.hero-stat strong{font-size:23px}.hero-stat small{font-size:var(--font-caption)}.company-toolbar{margin:8px 0;gap:7px}.company-toolbar label,.company-toolbar select,.mobile-filter-toggle{min-height:42px}.mobile-filter-toggle{font-size:var(--font-button)}.status-tabs button{min-height:38px;font-size:var(--font-secondary)}.company-grid article{min-height:226px;padding:14px}.company-mark{width:42px;height:42px}.company-summary{margin-top:10px;font-size:var(--font-body)}.company-count{margin:11px 0 8px}.company-count strong{font-size:24px}.locations,.locations strong,.locations span{font-size:var(--font-secondary)}.company-grid footer{margin-top:12px}.company-grid footer small{font-size:var(--font-caption)}.company-grid footer a{min-height:38px;font-size:var(--font-button)}}

/* Compact list summaries without hiding or rewriting company data. */
.company-summary{display:block;min-height:1.45em;overflow:hidden;line-height:1.45;text-overflow:ellipsis;white-space:nowrap;-webkit-line-clamp:unset}
.company-grid article{min-height:226px}
@media(max-width:767px){.company-grid article{min-height:206px}}

/* Brand actions are blue-violet; verified recruiting activity remains radar teal. */
.company-hero{border-left-color:var(--jr-radar)}
.company-hero>div>span{color:var(--jr-radar)}
.company-count strong{color:var(--jr-radar)}
.company-count.inactive strong{color:var(--text-muted)}
</style>
