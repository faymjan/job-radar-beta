<script setup lang="ts">
import { computed, ref } from 'vue'
import { Bell, BellRing, Building2, ChevronLeft, CircleOff, ExternalLink, MapPin } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getCompany, setCompanyWatch } from '../../api/jobs'
import { useUiStore } from '../../stores/ui'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import Pagination from '../jobs/Pagination.vue'
import CompanyJobCard from './CompanyJobCard.vue'
import { splitLocations } from '../jobs/locations'
import { displayPublicSubject } from '../jobs/presentation'

const route = useRoute()
const router = useRouter()
const key = computed(() => String(route.params.key || ''))
const page = computed(() => {
  const value = Number(route.query.page || 1)
  return Number.isInteger(value) && value > 0 ? value : 1
})
const pageSize = 12
const queryClient = useQueryClient()
const ui = useUiStore()
const companyNameStatus = computed(() => {
  const value = String(route.query.companyNameStatus || '').toUpperCase()
  return value === 'NAME_PENDING' || value === 'ENTITY_REVIEW' ? value : ''
})
const query = useQuery({
  queryKey: computed(() => ['company', key.value, page.value, companyNameStatus.value]),
  queryFn: ({ signal }) => getCompany(key.value, { page: page.value, pageSize, ...(companyNameStatus.value ? { companyNameStatus: companyNameStatus.value } : {}) }, signal),
  placeholderData: previous => previous,
})
const company = computed(() => query.data.value?.company)
const companyName = computed(() => displayPublicSubject(
  company.value?.canonical_employer_name || company.value?.company_name || company.value?.company,
  '公司名称待确认',
))
const ownershipType = computed(() => company.value?.enterprise_nature_display || '企业性质待确认')
const recruitingOrganizations = computed(() => query.data.value?.recruitingOrganizations || [])
const organizationName = (value?: string | null) => displayPublicSubject(
  value, '招聘组织待确认',
)
const recruitmentRegions = computed(() => splitLocations((company.value?.recruitment_regions || company.value?.locations || []).join(',')))
const regionsExpanded = ref(false)
const visibleRecruitmentRegions = computed(() => regionsExpanded.value ? recruitmentRegions.value : recruitmentRegions.value.slice(0, 6))
const hiddenRecruitmentRegionCount = computed(() => Math.max(0, recruitmentRegions.value.length - 6))
const companyLocationType = computed(() => company.value?.company_location_type || company.value?.location_type || '')
const companyLocationLabel = computed(() => companyLocationType.value === 'REGISTERED_OFFICE' ? '注册地' : '公司所在地')
const locationVerified = computed(() => !!company.value?.company_location_verified)
const profileNeedsReview = computed(() => !!company.value && (
  !company.value.industry || !company.value.company_location
))
const watchMutation = useMutation({
  mutationFn: (enabled: boolean) => setCompanyWatch(key.value, enabled),
  onSuccess: (_data, enabled) => {
    queryClient.invalidateQueries({ queryKey: ['company', key.value] })
    queryClient.invalidateQueries({ queryKey: ['companies'] })
    queryClient.invalidateQueries({ queryKey: ['company-watch-list'] })
    ui.toast(enabled ? '已关注该公司' : '已取消关注')
  },
  onError: () => ui.toast('公司关注更新失败，请稍后重试'),
})
const updatePage = (value: number) => {
  if (query.isFetching.value) return
  router.push({ query: { ...route.query, page: value > 1 ? String(value) : undefined } })
}
const goBack = () => {
  if (window.history.state?.back) router.back()
  else router.push('/jobs-next/companies')
}
</script>

<template>
  <main class="company-page">
    <button class="back-link" type="button" @click="goBack"><ChevronLeft :size="17" />返回公司库</button>

    <SkeletonList v-if="query.isPending.value && !query.data.value" />
    <ErrorState v-else-if="query.isError.value && !query.data.value" :error="query.error.value" @retry="query.refetch()" />
    <template v-else-if="query.data.value && company">
      <section class="company-hero">
        <span class="company-mark" aria-hidden="true">{{ companyName.slice(0, 2) }}</span>
        <div class="company-heading">
          <span class="section-label">用人单位</span>
          <h1>{{ companyName }}</h1>
          <div v-if="company.company_name_review_label || company.industry || ownershipType || company.company_location" class="company-tags">
            <span v-if="company.company_name_review_label">{{ company.company_name_review_label }}</span>
            <span v-if="company.industry">{{ company.industry }}</span>
            <span v-if="ownershipType">{{ ownershipType }}</span>
            <span v-if="company.company_location"><MapPin :size="13" />{{ companyLocationLabel }}：{{ company.company_location }}<em v-if="locationVerified" class="location-verified">已核验</em></span>
          </div>
        </div>
        <div class="company-actions">
          <div class="job-count"><strong>{{ query.data.value.total }}</strong><span>条在招信息</span></div>
          <button type="button" :class="['watch-button',{active:company.is_watched}]" :disabled="watchMutation.isPending.value"
            @click="watchMutation.mutate(!company.is_watched)">
            <BellRing v-if="company.is_watched" :size="17" /><Bell v-else :size="17" />{{ company.is_watched ? '已关注' : '关注公司' }}
          </button>
        </div>
      </section>

      <section class="company-description" aria-labelledby="company-description-title">
        <header><span class="section-label">公司简介</span><h2 id="company-description-title">关于 {{ companyName }}</h2></header>
        <p>{{ company.summary_text }}</p>
        <footer>
          <span>{{ company.summary_generated_by_ai ? '基于公开证据的 AI 摘要' : '基于公开事实整理' }}</span>
          <a v-if="company.summary_source_url" :href="company.summary_source_url" target="_blank" rel="noopener noreferrer">查看简介来源 <ExternalLink :size="13" /></a>
        </footer>
      </section>

      <section class="company-information" aria-labelledby="company-information-title">
        <header>
          <span class="section-label">公司资料</span>
          <h2 id="company-information-title">公司信息</h2>
        </header>
        <dl v-if="company.industry || ownershipType || company.company_location || company.official_sources?.length || company.last_verified_at">
          <div v-if="company.industry"><dt>行业</dt><dd>{{ company.industry }}</dd></div>
          <div v-if="ownershipType"><dt>企业性质</dt><dd>{{ ownershipType }}</dd></div>
          <div v-if="company.company_location"><dt>{{ companyLocationLabel }}</dt><dd>{{ company.company_location }}<em v-if="locationVerified" class="location-verified">已核验</em></dd></div>
          <div v-if="company.official_sources?.length" class="source-row">
            <dt>官方招聘来源</dt>
            <dd><a v-for="source in company.official_sources" :key="source.url" :href="source.url" target="_blank" rel="noopener noreferrer">{{ source.label }}<ExternalLink :size="13" /></a></dd>
          </div>
          <div v-if="company.last_verified_at"><dt>最近验证</dt><dd>{{ company.last_verified_at.slice(0, 10) }}</dd></div>
          <div v-if="company.last_updated"><dt>岗位最近更新</dt><dd>{{ company.last_updated.slice(0, 10) }}</dd></div>
        </dl>
        <p v-if="profileNeedsReview" class="profile-note">未展示的公司资料暂无可靠公开依据</p>
      </section>

      <section v-if="recruitingOrganizations.length" class="recruiting-organizations" aria-labelledby="recruiting-organizations-title">
        <header>
          <span class="section-label">招聘组织</span>
          <h2 id="recruiting-organizations-title">{{ companyName }}的招聘组织</h2>
        </header>
        <div class="organization-list">
          <RouterLink
            v-for="organization in recruitingOrganizations"
            :key="organization.recruiting_organization_id"
            :to="{ path: '/jobs-next', query: { recruiting_organization_id: organization.recruiting_organization_id } }"
          >
            <Building2 :size="18" />
            <span><strong>{{ organizationName(organization.recruiting_organization_name) }}</strong><small>{{ organization.recruiting_organization_type }}</small></span>
            <em :class="{ 'pending-count': organization.current_job_count_status === 'PENDING_SPLIT' || organization.current_job_count_status === 'PARTIAL_PENDING_SPLIT' }">
              {{ organization.current_job_count_display || `${organization.current_job_count} 个岗位` }}
            </em>
          </RouterLink>
        </div>
      </section>

      <section class="opportunities" aria-labelledby="company-opportunities-title">
        <header class="opportunities-head">
          <div>
            <span class="section-label">招聘机会</span>
            <h2 id="company-opportunities-title">当前在招岗位</h2>
          </div>
          <span class="opportunity-total">{{ query.data.value.total }} 条招聘</span>
        </header>
        <div v-if="recruitmentRegions.length" class="recruitment-regions">
          <MapPin :size="16" /><strong>招聘地区</strong>
          <span v-for="location in visibleRecruitmentRegions" :key="location">{{ location }}</span>
          <button v-if="hiddenRecruitmentRegionCount" type="button" @click="regionsExpanded = !regionsExpanded">{{ regionsExpanded ? '收起' : `等 ${hiddenRecruitmentRegionCount} 地` }}</button>
        </div>
        <div v-if="query.isFetching.value" class="page-loading" role="status">正在加载第 {{ page }} 页岗位</div>
        <div v-if="!query.data.value.items.length" class="empty-jobs">
          <CircleOff :size="23" /><strong>当前暂无在招岗位</strong>
          <p>关注后，新岗位发布时将及时提醒你。</p>
        </div>
        <div v-else class="company-jobs" :aria-busy="query.isFetching.value">
          <CompanyJobCard v-for="job in query.data.value.items" :key="job.job_id" :job="job" />
        </div>
        <Pagination v-if="query.data.value.totalPages > 1" :page="query.data.value.page" :page-size="query.data.value.pageSize"
          :total="query.data.value.total" :total-pages="query.data.value.totalPages" :loading="query.isFetching.value" :loading-page="page"
          unit="条招聘" @page="updatePage" />
      </section>
    </template>
  </main>
</template>

<style scoped>
.company-page{width:min(1180px,100%);margin:auto;padding:18px 24px 96px}.back-link{min-height:44px;display:inline-flex;align-items:center;gap:5px;margin-bottom:9px;padding:0 5px;border:0;background:transparent;color:var(--primary);font-size:12px;font-weight:800;text-decoration:none;cursor:pointer}.back-link:hover{text-decoration:underline}
.company-hero{display:grid;grid-template-columns:64px minmax(0,1fr) auto;align-items:center;gap:17px;padding:23px 25px;border:1px solid color-mix(in srgb,var(--primary) 20%,var(--border));border-radius:8px;background:linear-gradient(128deg,color-mix(in srgb,var(--teal-soft) 64%,var(--surface)),var(--surface) 58%,color-mix(in srgb,var(--violet-soft) 46%,var(--surface)));box-shadow:var(--shadow)}.company-mark{width:64px;height:64px;display:grid;place-items:center;border-radius:8px;background:var(--primary);color:var(--on-primary);font-size:16px;font-weight:900}.company-heading{min-width:0}.section-label{color:var(--teal);font-size:9px;font-weight:900;letter-spacing:0}.company-heading h1{overflow-wrap:anywhere;margin:3px 0 7px;font-size:26px;line-height:1.2;letter-spacing:0}.company-tags{display:flex;flex-wrap:wrap;gap:6px}.company-tags span{display:inline-flex;align-items:center;gap:4px;padding:4px 7px;border:1px solid var(--border);border-radius:5px;background:var(--glass-bg-strong);color:var(--text-secondary);font-size:10px}.company-actions{display:flex;align-items:center;gap:10px}.job-count{display:grid;gap:1px;min-width:88px;text-align:right}.job-count strong{color:var(--primary);font-size:25px;line-height:1}.job-count span{color:var(--text-muted);font-size:10px}.watch-button{min-height:44px;display:inline-flex;align-items:center;justify-content:center;gap:6px;padding:0 13px;border:1px solid color-mix(in srgb,var(--violet) 32%,var(--border));border-radius:7px;background:var(--surface);color:var(--violet);font-weight:800}.watch-button.active{background:var(--violet-soft)}.watch-button:disabled{cursor:not-allowed;opacity:.55}
.company-information{display:grid;grid-template-columns:170px minmax(0,1fr);gap:20px;margin:18px 0 27px;padding:18px 4px;border-top:1px solid var(--border);border-bottom:1px solid var(--border)}.company-information header h2,.opportunities-head h2{margin:3px 0 0;font-size:19px;letter-spacing:0}.company-information dl{display:grid;grid-template-columns:1fr 1fr;gap:0 22px;margin:0}.company-information dl>div{display:grid;grid-template-columns:92px minmax(0,1fr);gap:10px;padding:9px 0;border-bottom:1px solid color-mix(in srgb,var(--border) 70%,transparent)}.company-information dt{color:var(--text-muted);font-size:10px}.company-information dd{min-width:0;margin:0;color:var(--text-secondary);font-size:12px;font-weight:700}.source-row dd{display:flex;flex-wrap:wrap;gap:7px}.source-row a{display:inline-flex;align-items:center;gap:4px;color:var(--primary);text-decoration:none}.source-row a:hover{text-decoration:underline}.profile-note{grid-column:2;margin:9px 0 0;color:var(--text-muted);font-size:10px}
.company-description{display:grid;grid-template-columns:170px minmax(0,1fr);gap:20px;margin-top:18px;padding:20px 4px;border-top:1px solid var(--border)}.company-description h2{margin:3px 0 0;font-size:19px}.company-description>p{margin:0;color:var(--text-secondary);font-size:13px;line-height:1.75}.company-description>footer{grid-column:2;display:flex;align-items:center;gap:12px;margin-top:-10px;color:var(--text-muted);font-size:9px}.company-description>footer a{display:inline-flex;align-items:center;gap:3px;color:var(--primary);text-decoration:none}
.recruiting-organizations{margin:0 0 24px;padding:20px;border:1px solid var(--border);border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}.recruiting-organizations h2{margin:3px 0 12px;font-size:var(--font-section-title)}.organization-list{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.organization-list a{min-width:0;display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:9px;padding:11px;border:1px solid var(--border);border-radius:7px;color:var(--text-primary);text-decoration:none}.organization-list a:hover{border-color:var(--primary)}.organization-list svg{color:var(--primary)}.organization-list span{display:grid;min-width:0}.organization-list strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.organization-list small{margin-top:2px;color:var(--text-muted)}.organization-list em{color:var(--primary);font-size:13px;font-style:normal;font-weight:750;white-space:nowrap}.organization-list em.pending-count{color:var(--warning)}
.opportunities{min-width:0}.opportunities-head{display:flex;align-items:end;justify-content:space-between;gap:16px;margin-bottom:11px}.opportunity-total{color:var(--text-muted);font-size:11px;font-weight:750}.recruitment-regions{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:11px;padding:9px 11px;border-left:3px solid var(--teal);background:color-mix(in srgb,var(--teal-soft) 48%,var(--surface));color:var(--text-secondary);font-size:10px}.recruitment-regions svg{color:var(--teal)}.recruitment-regions strong{margin-right:3px}.recruitment-regions span{padding:3px 6px;border-radius:4px;background:var(--surface);color:var(--text-secondary)}.recruitment-regions button{min-height:30px;padding:0 7px;border:0;border-radius:5px;background:var(--jr-brand-soft);color:var(--primary);font-size:var(--font-caption);font-weight:750}.company-jobs{display:grid;grid-template-columns:1fr 1fr;gap:10px}.page-loading{margin-bottom:9px;padding:8px 10px;border-radius:6px;background:var(--primary-soft);color:var(--primary);font-size:10px;font-weight:750}.empty-jobs{display:grid;place-content:center;justify-items:center;min-height:240px;padding:24px;border:1px dashed var(--border);border-radius:8px;color:var(--text-muted);text-align:center}.empty-jobs svg{color:var(--primary)}.empty-jobs strong{margin-top:9px;color:var(--text-primary);font-size:16px}.empty-jobs p{margin:5px 0 0;font-size:12px}
.location-verified{margin-left:5px;padding:1px 5px;border-radius:4px;background:color-mix(in srgb,var(--success) 12%,var(--surface));color:var(--success);font-size:9px;font-style:normal;font-weight:800}
@media(max-width:900px){.company-hero{grid-template-columns:56px minmax(0,1fr)}.company-mark{width:56px;height:56px}.company-actions{grid-column:1/-1;justify-content:space-between;padding-top:12px;border-top:1px solid var(--glass-border)}.job-count{text-align:left}.company-description,.company-information{grid-template-columns:1fr}.company-description>footer{grid-column:1}.company-information dl{grid-template-columns:1fr 1fr}.profile-note{grid-column:1}.company-jobs{grid-template-columns:1fr}}
@media(max-width:599px){.company-page{padding:10px 12px 84px}.back-link{margin-bottom:6px}.company-hero{grid-template-columns:48px minmax(0,1fr);gap:11px;padding:17px 15px}.company-mark{width:48px;height:48px;font-size:13px}.company-heading h1{font-size:21px}.company-tags{grid-column:1/-1}.company-actions{align-items:stretch}.watch-button{min-width:126px}.company-information{gap:11px;margin:13px 0 23px;padding:15px 2px}.company-information dl{grid-template-columns:1fr}.company-information dl>div{grid-template-columns:88px minmax(0,1fr)}.organization-list{grid-template-columns:1fr}.organization-list a{grid-template-columns:auto minmax(0,1fr)}.organization-list em{grid-column:2}.opportunities-head{align-items:flex-start}.recruitment-regions{align-items:flex-start}.recruitment-regions strong{width:calc(100% - 28px)}.company-jobs{gap:9px}.empty-jobs{min-height:210px}}

/* Launch readability pass. */
.back-link{font-size:15px}.company-hero{background:var(--surface);box-shadow:var(--shadow-sm)}.section-label{font-size:13px}.company-heading h1{font-size:28px}.company-tags span,.job-count span,.opportunity-total{font-size:14px}.watch-button{font-size:15px}
.company-description,.company-information{padding:22px;border:1px solid var(--border);border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}.company-description h2,.company-information header h2,.opportunities-head h2{font-size:20px}.company-description>p,.company-information dd,.recruitment-regions,.profile-note,.empty-jobs p{font-size:15px;line-height:1.65}.company-information dt,.company-description>footer,.page-loading,.location-verified{font-size:13px}.recruitment-regions{border:1px solid var(--border);border-left:4px solid var(--primary);background:var(--surface)}
@media(max-width:900px){.company-description,.company-information{padding:18px}}@media(max-width:599px){.company-heading h1{font-size:24px}.company-description,.company-information{padding:16px}}
/* Unified detail typography and surface hierarchy. */
.company-page{padding:14px 20px 88px}.back-link{min-height:40px;font-size:var(--font-button)}.company-hero{padding:20px 22px;border-color:var(--jr-border);background:var(--surface);box-shadow:var(--shadow-sm)}.company-heading h1{font-size:var(--font-page-title)}.company-tags span{background:var(--jr-tag-bg);font-size:var(--font-caption)}.job-count strong{color:var(--jr-brand-active)}.job-count span,.opportunity-total{font-size:var(--font-secondary)}.watch-button{min-height:40px;border-color:var(--jr-border);color:var(--primary);font-size:var(--font-button)}
.company-description,.company-information{padding:20px;border-color:var(--jr-border);box-shadow:var(--shadow-sm)}.company-description h2,.company-information header h2,.opportunities-head h2{font-size:var(--font-section-title)}.company-description>p,.company-information dd,.recruitment-regions,.profile-note,.empty-jobs p{font-size:var(--font-body);line-height:1.55}.company-information dt,.company-description>footer,.page-loading,.location-verified{font-size:var(--font-caption)}.recruitment-regions{border-left-color:var(--jr-brand);background:var(--surface)}
@media(max-width:599px){.company-page{padding:8px 10px 74px}.company-hero{padding:14px}.company-heading h1{font-size:var(--font-page-title)}.company-description,.company-information{padding:14px}.company-description>p,.company-information dd,.recruitment-regions,.profile-note,.empty-jobs p{font-size:var(--font-body);line-height:1.5}.company-information dt,.company-description>footer,.page-loading,.location-verified{font-size:var(--font-caption)}}
</style>
