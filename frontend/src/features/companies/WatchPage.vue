<script setup lang="ts">
import { computed } from 'vue'
import { BellOff, Building2, ChevronRight, Clock3, Radar, Sparkles } from 'lucide-vue-next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getCompanies, setCompanyWatch } from '../../api/jobs'
import type { CompanySummary } from '../../types'
import ErrorState from '../../components/ui/ErrorState.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import { useUiStore } from '../../stores/ui'
import { displayEnterpriseNature, displayIndustry, displayPublicSubject } from '../jobs/presentation'

const queryClient = useQueryClient()
const ui = useUiStore()
const query = useQuery({
  queryKey: ['company-watch-list'],
  queryFn: ({ signal }) => getCompanies({ watched: 1, sort: 'updated', page: 1, pageSize: 50 }, signal),
  staleTime: 30_000,
})
const watchedCompanies = computed(() => query.data.value?.items || [])
const companyName = (company: CompanySummary) => displayPublicSubject(
  company.canonical_employer_name || company.company_name || company.company,
  '公司名称待确认',
)
const totalJobs = computed(() => watchedCompanies.value.reduce((sum, item) => sum + item.public_job_count, 0))
const unwatchMutation = useMutation({
  mutationFn: (company: CompanySummary) => setCompanyWatch(company.company_key, false),
  onSuccess: (_data, company) => {
    queryClient.invalidateQueries({ queryKey: ['company-watch-list'] })
    queryClient.invalidateQueries({ queryKey: ['companies'] })
    ui.toast(`已取消关注 ${companyName(company)}`)
  },
  onError: () => ui.toast('取消关注失败，请稍后重试'),
})
const openDate = (value?: string | null) => value ? value.slice(0, 10) : '最近更新时间未知'
// Beta 公共契约：ownership_type / company_location_type 为主显示来源，旧字段仅兼容回退
const companyMeta = (company: CompanySummary) => [
  displayIndustry(company), displayEnterpriseNature(company),
]
const recruitmentRegions = (company: CompanySummary) => company.recruitment_regions || company.locations || []
const companyLocationLabel = (company: CompanySummary) => (company.company_location_type || company.location_type) === 'REGISTERED_OFFICE' ? '注册地' : '公司所在地'
</script>

<template>
  <main class="watch-page">
    <section class="watch-hero">
      <div>
        <span class="eyebrow">COMPANY WATCH</span>
        <h1><Radar :size="24" />公司监控</h1>
        <p>把关注的公司集中到一页，持续查看仍在招聘的全部岗位和最近更新。</p>
      </div>
      <div class="watch-stats" aria-label="监控概览">
        <span><strong>{{ watchedCompanies.length }}</strong> 家公司</span>
        <span><strong>{{ totalJobs.toLocaleString() }}</strong> 个在招岗位</span>
      </div>
    </section>

    <div class="watch-actions">
      <RouterLink class="button secondary" to="/jobs-next/companies"><Building2 :size="16" />继续发现公司</RouterLink>
      <small v-if="watchedCompanies.length">列表按最近变化排序，岗位库更新后会自动刷新</small>
    </div>

    <SkeletonList v-if="query.isPending.value" />
    <ErrorState v-else-if="query.isError.value" :error="query.error.value" @retry="query.refetch()" />
    <EmptyState
      v-else-if="!watchedCompanies.length"
      title="还没有关注任何公司"
      description="去公司库选择一家企业，关注后它的岗位会集中出现在这里。"
    >
      <RouterLink class="button" to="/jobs-next/companies"><Building2 :size="16" />去公司库</RouterLink>
    </EmptyState>
    <section v-else class="watch-grid" aria-label="已关注公司">
      <article v-for="company in watchedCompanies" :key="company.company_key" class="watch-card" data-testid="watch-card" :data-company-key="company.company_key">
        <header>
          <span class="company-mark">{{ companyName(company).slice(0, 2) }}</span>
          <div class="company-heading">
            <h2>{{ companyName(company) }}</h2>
            <p v-if="companyMeta(company).length">{{ companyMeta(company).join(' · ') }}</p>
          </div>
          <button
            class="icon-button"
            type="button"
            data-testid="unwatch-button"
            :aria-label="`取消关注${companyName(company)}`"
            title="取消关注"
            @click="unwatchMutation.mutate(company)"
          >
            <BellOff :size="17" />
          </button>
        </header>

        <div class="metrics">
          <div><strong>{{ company.public_job_count }}</strong><span>个在招岗位</span></div>
          <div v-if="company.urgent_count" class="urgent"><strong>{{ company.urgent_count }}</strong><span>个即将截止</span></div>
          <div><Clock3 :size="15" /><span>更新于 {{ openDate(company.last_updated) }}</span></div>
        </div>
        <div v-if="company.company_location" class="locations"><strong>{{ companyLocationLabel(company) }}</strong><span>{{ company.company_location }}</span></div>
        <div v-if="recruitmentRegions(company).length" class="locations">
          <strong>招聘地区</strong><span v-for="location in recruitmentRegions(company).slice(0, 4)" :key="location">{{ location }}</span>
        </div>
        <div v-if="company.reputation" class="reputation">
          <Sparkles :size="14" />
          <span v-if="company.reputation.worklife_score != null">工作节奏 {{ company.reputation.worklife_score }}/5</span>
          <span v-if="company.reputation.benefits_score != null">福利 {{ company.reputation.benefits_score }}/5</span>
          <span v-if="company.reputation.overtime_risk === 'low'">加班风险较低</span>
        </div>
        <RouterLink class="open-company" :to="`/jobs-next/companies/${company.company_key}`">
          查看该公司的全部岗位 <ChevronRight :size="16" />
        </RouterLink>
      </article>
    </section>
  </main>
</template>

<style scoped>
.watch-page{width:min(1180px,100%);margin:auto;padding:22px 24px 90px}
.watch-hero{display:flex;align-items:center;justify-content:space-between;gap:24px;padding:26px 28px;border:1px solid color-mix(in srgb,var(--teal) 25%,var(--border));border-radius:18px;background:linear-gradient(120deg,color-mix(in srgb,var(--teal-soft) 78%,var(--surface)),var(--surface) 58%,color-mix(in srgb,var(--orange-soft) 60%,var(--surface)));box-shadow:var(--shadow)}
.eyebrow{color:var(--teal);font-size:10px;font-weight:900;letter-spacing:0}
.watch-hero h1{display:flex;align-items:center;gap:8px;margin:5px 0;font-size:27px;letter-spacing:0}
.watch-hero h1 svg{color:var(--teal)}
.watch-hero p{margin:0;color:var(--text-secondary)}
.watch-stats{display:flex;gap:16px;flex:none}
.watch-stats span{display:grid;gap:2px;min-width:112px;padding:11px 13px;border:1px solid var(--glass-border);border-radius:11px;background:var(--glass-bg-strong);color:var(--text-muted);font-size:11px}
.watch-stats strong{color:var(--text-primary);font-size:23px;line-height:1}
.watch-actions{display:flex;align-items:center;gap:12px;margin:14px 0}
.watch-actions small{color:var(--text-muted)}
.watch-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.watch-card{padding:18px;border:1px solid var(--border);border-radius:14px;background:var(--surface);box-shadow:var(--shadow-sm);transition:transform var(--motion-fast),box-shadow var(--motion-fast),border-color var(--motion-fast)}
.watch-card:hover{transform:translateY(-2px);border-color:color-mix(in srgb,var(--teal) 36%,var(--border));box-shadow:var(--shadow)}
.watch-card header{display:grid;grid-template-columns:44px minmax(0,1fr) 40px;align-items:center;gap:10px}
.company-mark{display:grid;place-items:center;width:44px;height:44px;border-radius:12px;background:var(--teal-soft);color:var(--teal);font-size:12px;font-weight:900}
.company-heading{min-width:0}.company-heading h2{overflow:hidden;margin:0;font-size:17px;text-overflow:ellipsis;white-space:nowrap}.company-heading p{overflow:hidden;margin:2px 0 0;color:var(--text-muted);font-size:11px;text-overflow:ellipsis;white-space:nowrap}
.icon-button{width:40px;height:40px;display:grid;place-items:center;border:1px solid var(--border);border-radius:9px;background:var(--surface-subtle);color:var(--text-muted)}.icon-button:hover{border-color:var(--danger);color:var(--danger)}
.metrics{display:flex;align-items:center;gap:14px;margin:18px 0 10px;padding-bottom:12px;border-bottom:1px solid var(--border)}
.metrics div{display:flex;align-items:baseline;gap:5px;color:var(--text-muted);font-size:11px}.metrics div:first-child{display:grid;gap:1px}.metrics strong{color:var(--primary);font-size:24px;line-height:1}.metrics .urgent strong{color:var(--danger)}.metrics div:last-child{margin-left:auto;gap:4px}.metrics svg{color:var(--teal)}
.locations{display:flex;flex-wrap:wrap;align-items:center;gap:6px}.locations strong{color:var(--text-muted);font-size:9px}.locations span{padding:3px 7px;border-radius:5px;background:var(--surface-subtle);color:var(--text-secondary);font-size:10px}
.reputation{display:flex;flex-wrap:wrap;align-items:center;gap:7px;margin-top:12px;padding:8px 9px;border-radius:8px;background:var(--violet-soft);color:var(--violet);font-size:10px}.reputation svg{flex:none}
.open-company{min-height:44px;display:flex;align-items:center;justify-content:flex-end;gap:3px;margin-top:12px;color:var(--primary);font-size:12px;font-weight:800;text-decoration:none}
@media(max-width:800px){.watch-page{padding:14px 14px 86px}.watch-hero{display:grid;padding:20px}.watch-stats{display:grid;grid-template-columns:1fr 1fr}.watch-stats span{min-width:0}.watch-grid{grid-template-columns:1fr}}
@media(max-width:480px){.watch-hero h1{font-size:23px}.watch-actions{align-items:flex-start;flex-direction:column}.watch-actions small{font-size:10px}.metrics{gap:8px}.metrics div:last-child{font-size:10px}}
</style>
