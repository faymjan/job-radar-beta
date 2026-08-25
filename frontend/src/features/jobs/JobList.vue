<script setup lang="ts">
import type { ApplicationStatus, Job } from '../../types'
import ApplicationStatusMenu from './ApplicationStatusMenu.vue'
import JobCard from './JobCard.vue'
import JobVisibilityBadges from './JobVisibilityBadges.vue'
import { canTrackApplication, displayAnalysisText, displayCompanyName, displayEnterpriseNature, displayIndustry, displayJobLocation, displayPositionSummary, displayPositionTitle, displayRecruitmentTarget } from './presentation'

defineProps<{ jobs: Job[]; selected?: string; isVip?: boolean }>()
const emit = defineEmits<{
  select: [Job]
  prefetch: [Job]
  status: [Job, ApplicationStatus]
}>()

const deadline = (status?: string) => ({
  ROLLING: '长期有效',
  UNKNOWN: '待确认',
  OPEN: '开放中',
  CLOSING_SOON: '即将截止',
  DUE_TODAY: '今日截止',
  EXPIRED: '已截止',
  OFFICIAL_CLOSED: '已关闭',
}[status || ''] || status || '待确认')

const targetYears = (job: Job) => displayRecruitmentTarget(job)
const updateLabel = (job: Job) => (job.date_posted || job.last_change_at || '').slice(0, 10)

const score = (job: Job) => typeof job.match?.overall_score === 'number'
  ? Math.round(job.match.overall_score)
  : null

const companyMark = (company?: string) => (company || '企').trim().slice(0, 2)
const location = (job: Job) => displayJobLocation(job)
const industry = (job: Job) => displayIndustry(job)
const nature = (job: Job) => displayEnterpriseNature(job)
</script>

<template>
  <div :class="['desktop-table', { 'free-table': !isVip }]">
    <div class="table-scroll">
      <table>
        <caption class="sr-only">岗位库完整对比表，公司、岗位、地点、薪资、行业、企业性质、招聘对象和进度分列展示</caption>
        <colgroup>
          <col class="company-col"><col class="role-col"><col class="location-col"><col class="pay-col"><col class="industry-col"><col class="nature-col"><col class="target-col">
          <col class="deadline-col"><col v-if="isVip" class="match-col"><col class="status-col">
        </colgroup>
        <thead>
          <tr>
            <th scope="col">
              <span class="column-name">公司</span>
            </th>
            <th scope="col">
              <span class="column-name">岗位名称</span>
            </th>
            <th scope="col">
              <span class="column-name">工作地点</span>
            </th>
            <th scope="col">
              <span class="column-name">薪资 / 学历</span>
            </th>
            <th scope="col">
              <span class="column-name">所属行业</span>
            </th>
            <th scope="col">
              <span class="column-name">企业性质</span>
            </th>
            <th scope="col">
              <span class="column-name">类型 / 招聘对象</span>
            </th>
            <th scope="col">
              <span class="column-name">截止 / 更新</span>
            </th>
            <th v-if="isVip" scope="col">
              <span class="column-name">画像契合</span>
            </th>
            <th scope="col">
              <span class="column-name">投递状态</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="job in jobs"
            :key="job.job_id"
            :class="{ selected: selected === job.job_id, priority: ['prior', 'sprint'].includes(job.match?.daily_tier || '') || (score(job) ?? 0) >= 70 }"
            @mouseenter="$emit('prefetch', job)"
          >
            <td>
              <div class="company-cell">
                <span aria-hidden="true">{{ companyMark(displayCompanyName(job)) }}</span>
                <div>
                  <strong>{{ displayCompanyName(job) }}</strong>
                  <small v-if="job.company_zh && job.company_zh !== job.company">{{ job.company_zh }}</small>
                </div>
              </div>
            </td>
            <td>
              <button class="role-button" type="button" @click="$emit('select', job)">
                <strong>{{ displayPositionTitle(job) }}</strong>
                <span v-if="job.position_zh && job.position_zh !== job.position" class="role-translation">{{ job.position_zh }}</span>
                <span v-if="displayPositionSummary(job)" class="role-direction" :title="displayPositionSummary(job)">{{ displayPositionSummary(job) }}</span>
                <span v-if="job.basic_summary" class="role-summary">{{ job.basic_summary }}</span>
                <JobVisibilityBadges :job="job" />
              </button>
            </td>
            <td class="location-cell">
              <strong :title="location(job)">{{ location(job) }}</strong>
              <small v-if="job.location_zh && job.location_zh !== location(job)">{{ job.location_zh }}</small>
            </td>
            <td class="pay-cell"><strong v-if="job.salary_text" :title="job.salary_text">{{ job.salary_text }}</strong><small v-if="job.education_text">{{ job.education_text }}</small></td>
            <td class="industry-cell"><strong :title="industry(job)">{{ industry(job) }}</strong></td>
            <td class="nature-cell"><span>{{ nature(job) }}</span></td>
            <td><strong v-if="job.batch || job.employment_type">{{ job.batch || job.employment_type }}</strong><small v-if="targetYears(job)">{{ targetYears(job) }}</small></td>
            <td>
              <strong>{{ deadline(job.deadline_status) }}</strong>
              <small v-if="job.days_left != null">剩 {{ job.days_left }} 天</small>
              <small v-else-if="updateLabel(job)">{{ updateLabel(job) }}</small>
            </td>
            <td v-if="isVip" class="match-cell">
              <strong v-if="score(job) !== null">{{ score(job) }}<small>分</small></strong>
              <strong v-else class="no-score">—</strong>
              <span>{{ displayAnalysisText(job.match?.action_suggestion, '在 VIP 精选中分析') }}</span>
            </td>
            <td class="status-cell" @click.stop>
              <ApplicationStatusMenu v-if="canTrackApplication(job)"
                :model-value="job.applicationStatus"
                :label="`更新${displayCompanyName(job)} ${displayPositionTitle(job)}投递状态`"
                @change="$emit('status', job, $event)"
              />
              <span v-else class="collection-status">{{ job.opening_quality === 'pending_split' ? '已公开岗位范围 · 拆分中' : '具体岗位公开后可跟进' }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>

  <div class="mobile-cards">
    <JobCard
      v-for="job in jobs"
      :key="job.job_id"
      :job="job"
      :selected="selected === job.job_id"
      :is-vip="isVip"
      @select="$emit('select', $event)"
      @prefetch="$emit('prefetch', $event)"
      @status="(j, s) => $emit('status', j, s)"
    />
  </div>
</template>

<style scoped>
.desktop-table { min-width: 0; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); box-shadow: 0 4px 18px color-mix(in srgb, var(--text-primary) 5%, transparent); }
.table-scroll { max-height: none; overflow: visible; }
table { width: 100%; min-width: 1050px; border-spacing: 0; table-layout: fixed; }
.company-col { width: 12%; }.role-col { width: 20%; }.location-col { width: 9%; }.pay-col { width: 9%; }.industry-col { width: 10%; }.nature-col { width: 8%; }.target-col { width: 10%; }
.deadline-col { width: 8%; }.match-col { width: 6%; }.status-col { width: 8%; }
.free-table .company-col { width: 13%; }.free-table .role-col { width: 22%; }.free-table .location-col { width: 10%; }.free-table .pay-col { width: 10%; }.free-table .industry-col { width: 11%; }.free-table .nature-col { width: 9%; }.free-table .target-col { width: 11%; }.free-table .deadline-col { width: 9%; }.free-table .status-col { width: 9%; }
thead { position: static; }
th { position: sticky; z-index: 5; top: 64px; height: 44px; padding: 0 10px; border-right: 1px solid var(--border); border-bottom: 2px solid var(--primary); background: color-mix(in srgb,var(--primary-soft) 45%,var(--surface)); text-align: left; vertical-align: middle; }
th:last-child { border-right: 0; }
.column-name { display: block; color: var(--text-secondary); font-size: 11px; font-weight: 820; letter-spacing: 0; }
.column-filter { width: 100%; height: 44px; min-width: 0; padding: 5px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); color: var(--text-primary); font-size: 12px; }
.locked-filter { height: 44px; display: flex; align-items: center; color: var(--text-muted); font-size: 10px; font-weight: 650; }
.vip-lock { color: var(--violet) !important; font-size: 12px !important; }
td { height: 76px; padding: 8px 10px; border-right: 1px solid color-mix(in srgb, var(--border) 78%, transparent); border-bottom: 1px solid var(--border); color: var(--text-secondary); vertical-align: middle; }
td:last-child { border-right: 0; }
tbody tr { --row-accent: var(--primary); box-shadow: inset 3px 0 0 var(--row-accent); transition: background 180ms; }
tbody tr.priority { --row-accent: var(--warning); }
tbody tr:nth-child(even) { background: color-mix(in srgb, var(--surface-subtle) 44%, var(--surface)); }
tbody tr:hover, tbody tr.selected { background: color-mix(in srgb, var(--primary-soft) 48%, var(--surface)); }
td > strong { display: -webkit-box; overflow: hidden; color: var(--text-primary); font-size: 13px; line-height: 1.45; -webkit-box-orient: vertical; -webkit-line-clamp: 3; }
td > small { display: block; margin-top: 3px; color: var(--text-muted); font-size: 10px; }
.industry-cell strong { -webkit-line-clamp: 2; }
.nature-cell span { display: inline-flex; max-width: 100%; padding: 3px 7px; overflow: hidden; border-radius: 6px; background: var(--violet-soft); color: var(--violet); font-size: 11px; font-weight: 760; text-overflow: ellipsis; white-space: nowrap; }
.nature-cell span[title] { background: transparent; color: var(--text-muted); }
.role-button { width: 100%; min-height: 50px; padding: 0 3px; border: 0; background: transparent; color: inherit; text-align: left; }
.role-button strong { display: -webkit-box; overflow: hidden; color: var(--text-primary); font-size: 14px; font-weight: 780; line-height: 1.32; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.role-translation { display:block; overflow:hidden; margin-top:3px; color:var(--primary); font-size:11px; font-weight:760; text-overflow:ellipsis; white-space:nowrap; }
.role-direction,.role-summary { display:block; overflow:hidden; margin-top:3px; color:var(--text-secondary); font-size:11px; text-overflow:ellipsis; white-space:nowrap; }
.pay-cell strong { color: var(--success); }
.company-cell { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 8px; align-items: center; }
.company-cell > span { display: grid; place-items: center; width: 34px; height: 34px; border: 1px solid color-mix(in srgb, var(--primary) 24%, var(--border)); border-radius: 7px; background: var(--primary-soft); color: var(--primary); font-size: 10px; font-weight: 850; }
.company-cell>div{min-width:0}.company-cell strong { display: -webkit-box; overflow: hidden; color: var(--text-primary); font-size: 14px; line-height: 1.38; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }.company-cell small{display:-webkit-box;overflow:hidden;margin-top:2px;color:var(--text-muted);font-size:10px;line-height:1.35;-webkit-box-orient:vertical;-webkit-line-clamp:2}
.match-cell strong { color: var(--success); font-size: 20px; line-height: 1; }.match-cell strong small { font-size: 10px; }.match-cell .no-score { color: var(--text-muted); }
.match-cell span { display: block; margin-top: 6px; color: var(--text-muted); font-size: 10px; line-height: 1.3; }
.inferred { color: var(--primary); }
.status-cell :deep(.status) { width: 100%; min-height: 44px; height: 44px; padding: 4px 6px; font-size: 11px; }
.collection-status { display: block; color: var(--warning); font-size: 10px; line-height: 1.4; }
.mobile-cards { display: none; }
@media (max-width: 1100px) {
  .desktop-table { display: none; }
  .mobile-cards { display: grid; gap: 11px; }
}
.column-name,.column-filter,.locked-filter{font-size:13px}.column-filter{font-size:15px}td>strong,.role-button strong,.company-cell strong{font-size:15px}td>small,.role-translation,.role-direction,.company-cell small,.match-cell span,.collection-status{font-size:13px;line-height:1.5}.nature-cell span,.status-cell :deep(.status){font-size:14px}.match-cell strong small{font-size:13px}
</style>
