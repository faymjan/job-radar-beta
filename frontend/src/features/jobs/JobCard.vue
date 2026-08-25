<script setup lang="ts">
import type { ApplicationStatus, Job } from '../../types'
import ApplicationStatusMenu from './ApplicationStatusMenu.vue'
import JobVisibilityBadges from './JobVisibilityBadges.vue'
import { canTrackApplication, displayAnalysisText, displayCompanyName, displayEnterpriseNature, displayIndustry, displayJobLocation, displayPositionSummary, displayPositionTitle, displayPublicSubject, displayRecruitmentTarget } from './presentation'

const props = defineProps<{ job: Job; selected: boolean; isVip?: boolean }>()
defineEmits<{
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

const targetYears = () => [
  props.job.education_text,
  displayRecruitmentTarget(props.job),
].filter(Boolean).join(' · ')

const score = () => typeof props.job.match?.overall_score === 'number'
  ? Math.round(props.job.match.overall_score)
  : null

const matchLabel = () => displayAnalysisText(
  props.job.match?.action_suggestion || props.job.match?.rec_level,
  '完善画像后评估',
)

const isPriority = () => ['prior', 'sprint'].includes(props.job.match?.daily_tier || '')
  || (score() !== null && score()! >= 70)
const hasMatch = () => score() !== null || !!props.job.match?.action_suggestion || !!props.job.match?.rec_level

const displayCompany = () => displayCompanyName(props.job)
const companyMark = () => displayCompany().trim().slice(0, 2)
const canonicalCompany = () => displayPublicSubject(props.job.canonical_employer_name, '规范主体待确认')
const location = () => displayJobLocation(props.job)
const industry = () => displayIndustry(props.job)
const nature = () => displayEnterpriseNature(props.job)
</script>

<template>
  <article
    class="card"
    :class="{ selected, priority: isPriority() }"
    @mouseenter="$emit('prefetch', job)"
  >
    <button
      class="main"
      type="button"
      :aria-label="`查看${displayCompany()} ${displayPositionTitle(job)}详情`"
      @click="$emit('select', job)"
    >
      <div class="job-row" :class="{ 'no-match': !hasMatch() }">
        <div class="cell role">
          <div class="company-line">
            <span class="company-mark" aria-hidden="true">{{ companyMark() }}</span>
            <span><strong>{{ displayCompany() }}</strong><small v-if="canonicalCompany() && canonicalCompany() !== displayCompany()">所属主体：{{ canonicalCompany() }}</small></span>
          </div>
          <div class="role-heading">
            <div><h3>{{ displayPositionTitle(job) }}</h3><small v-if="job.position_zh && job.position_zh !== job.position">{{ job.position_zh }}</small></div>
            <span v-if="job.salary_text" class="salary">{{ job.salary_text }}</span>
          </div>
          <JobVisibilityBadges :job="job" />
          <p v-if="job.basic_summary" class="basic-summary">{{ job.basic_summary }}</p>
          <p v-if="displayPositionSummary(job)">{{ displayPositionSummary(job) }}</p>
        </div>

        <div v-if="hasMatch()" class="cell match">
          <span class="cell-label">匹配</span>
          <strong v-if="score() !== null">{{ score() }}<small>分</small></strong>
          <strong v-else class="empty-value">—</strong>
          <p :class="{ good: job.match?.eligible === 1 }">{{ matchLabel() }}</p>
        </div>

        <div class="cell location-cell">
          <template>
            <span class="cell-label">工作地点</span>
            <strong>{{ location() }}</strong>
            <p v-if="job.location_zh && job.location_zh !== location()">{{ job.location_zh }}</p>
          </template>
        </div>

        <div class="cell target-cell">
          <template>
            <span class="cell-label">批次 · 学历/对象</span>
            <strong v-if="job.batch">{{ job.batch }}</strong>
            <p v-if="targetYears()">{{ targetYears() }}</p>
          </template>
        </div>

        <div class="cell deadline-cell">
          <span class="cell-label">截止</span>
          <strong>{{ deadline(job.deadline_status) }}</strong>
          <p v-if="job.days_left != null">剩 {{ job.days_left }} 天</p>
          <p v-else-if="job.deadline_at">{{ job.deadline_at }}</p>
        </div>
      </div>

      <div class="company-facts" aria-label="公司信息">
        <span><small>所属行业</small>{{ industry() }}</span>
        <span><small>企业性质</small>{{ nature() }}</span>
        <span v-if="job.recruiting_organization_name"><small>招聘组织</small>{{ job.recruiting_organization_name }}</span>
      </div>

      <div v-if="job.match?.reasons?.[0] || job.match?.gaps?.[0]" class="insights">
        <p v-if="job.match?.reasons?.[0]" class="advantage"><span>优势</span>{{ job.match.reasons[0] }}</p>
        <p v-if="job.match?.gaps?.[0]" class="risk"><span>注意</span>{{ job.match.gaps[0] }}</p>
      </div>
    </button>

    <div class="actions">
      <ApplicationStatusMenu v-if="canTrackApplication(job)"
        :model-value="job.applicationStatus"
        :label="`更新${displayCompany()} ${displayPositionTitle(job)}投递状态`"
        @change="$emit('status', job, $event)"
      />
      <span v-else class="collection-action">{{ job.opening_quality === 'pending_split' ? '岗位范围已公开 · 拆分中' : '具体岗位公开后可跟进' }}</span>
      <button class="detail" type="button" @click="$emit('select', job)">{{ isVip ? '查看完整分析' : '查看岗位详情' }} →</button>
    </div>
  </article>
</template>

<style scoped>
.card {
  --card-accent: var(--primary);
  position: relative;
  overflow: hidden;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  box-shadow: 0 2px 9px color-mix(in srgb, var(--text-primary) 5%, transparent);
  transition: border-color 180ms, box-shadow 180ms, transform 180ms;
}
.card::before {
  position: absolute;
  inset: 0 auto 0 0;
  width: 5px;
  content: '';
  background: var(--card-accent);
}
.card.priority { --card-accent: var(--warning); }
.card:hover,
.card.selected {
  border-color: color-mix(in srgb, var(--card-accent) 62%, var(--border));
  box-shadow: 0 8px 20px color-mix(in srgb, var(--primary) 12%, transparent);
}
.card.selected { background: color-mix(in srgb, var(--primary-soft) 38%, var(--surface)); }
.main {
  width: 100%;
  padding: 15px 14px 10px 19px;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
}
.job-row {
  display: grid;
  grid-template-columns: minmax(160px, 1.65fr) 68px minmax(92px, 1fr) minmax(82px, .82fr) minmax(80px, .75fr);
  gap: 9px;
  align-items: start;
}
.cell { min-width: 0; }
.cell-label {
  display: block;
  margin-bottom: 5px;
  color: var(--text-muted);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0;
}
.cell h3,
.cell strong,
.cell p { margin: 0; }
.role-heading { display: flex; min-width: 0; align-items: flex-start; gap: 7px; }
.role-heading>div{min-width:0;flex:1}.role-heading h3 { flex: 1; }.role-heading>div small{display:block;overflow:hidden;margin-top:2px;color:var(--primary);font-size:10px;font-weight:760;text-overflow:ellipsis;white-space:nowrap}
.role-heading .salary { flex: 0 0 auto; color: var(--success); font-size: 12px; font-weight: 800; white-space: nowrap; }
.company-line { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.company-line>span:last-child{display:grid;min-width:0}.company-line strong { overflow:hidden;color: var(--text-secondary); font-size: 12px;text-overflow:ellipsis;white-space:nowrap }.company-line small{overflow:hidden;color:var(--text-muted);font-size:9px;text-overflow:ellipsis;white-space:nowrap}
.company-mark { display: grid; flex: 0 0 auto; place-items: center; width: 30px; height: 30px; border: 1px solid color-mix(in srgb, var(--primary) 24%, var(--border)); border-radius: 7px; background: var(--primary-soft); color: var(--primary); font-size: 10px; font-weight: 850; }
.cell h3 {
  display: -webkit-box;
  overflow: hidden;
  max-height: 2.84em;
  color: var(--text-primary);
  font-size: 15px;
  line-height: 1.42;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.cell strong {
  display: block;
  overflow: hidden;
  color: var(--text-primary);
  font-size: 13px;
  line-height: 1.4;
  text-overflow: ellipsis;
}
.cell p {
  display: -webkit-box;
  overflow: hidden;
  margin-top: 4px;
  color: var(--text-muted);
  font-size: 11px;
  line-height: 1.35;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.cell p small { margin-left: 3px; color: var(--primary); font-size: 10px; }
.company-facts { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 9px; }
.company-facts span { display: inline-flex; min-height: 28px; align-items: center; gap: 6px; padding: 3px 9px; border: 1px solid var(--border); border-radius: 7px; background: var(--surface-subtle); color: var(--text-secondary); font-size: 11px; font-weight: 720; }
.company-facts span:first-child { background: var(--teal-soft); color: var(--teal); }
.company-facts span:last-child { background: var(--violet-soft); color: var(--violet); }
.company-facts small { color: inherit; font-size: 9px; font-weight: 650; opacity: .76; }
.match strong {
  color: var(--success);
  font-size: 24px;
  line-height: 1;
}
.match strong small { margin-left: 1px; font-size: 11px; }
.match .empty-value { color: var(--text-muted); }
.match p.good { color: var(--success); font-weight: 700; }
.insights {
  display: grid;
  gap: 3px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
}
.insights p {
  overflow: hidden;
  margin: 0;
  color: var(--text-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.insights span { margin-right: 7px; font-weight: 750; }
.advantage span { color: var(--success); }
.risk span { color: var(--danger); }
.actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 49px;
  padding: 4px 12px 4px 19px;
  border-top: 1px solid var(--border);
  background: var(--surface-subtle);
}
.actions :deep(.status) { min-height: 44px; height: 44px; }
.collection-action { color: var(--warning); font-size: 11px; font-weight: 750; }
.detail {
  min-height: 44px;
  padding: 0 5px;
  border: 0;
  background: transparent;
  color: var(--primary);
  font-weight: 700;
}

@media (min-width: 600px) and (max-width: 768px) {
  .main { padding: 12px 14px 9px 19px; }
  .job-row {
    grid-template-columns: minmax(190px, 1.55fr) 68px minmax(125px, 1fr) minmax(105px, .8fr) minmax(90px, .72fr);
    gap: 10px;
  }
  .job-row.no-match { grid-template-columns: minmax(210px, 1.6fr) minmax(145px, 1fr) minmax(115px, .82fr) minmax(100px, .72fr); }
  .role { grid-column: auto; padding-bottom: 0; border-bottom: 0; }
  .company-line { margin-bottom: 5px; }
  .company-mark { width: 27px; height: 27px; }
  .cell-label { margin-bottom: 3px; }
  .cell h3 { max-height: 2.84em; font-size: 15px; -webkit-line-clamp: 2; }
  .cell strong { white-space: normal; }
  .match strong { font-size: 22px; }
  .insights { grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 8px; padding-top: 7px; }
  .insights p { white-space: nowrap; }
}

@media (max-width: 599px) {
  .main { padding: 12px 12px 9px 17px; }
  .job-row { position: relative; grid-template-columns: 1.25fr .95fr .8fr; gap: 10px; }
  .role { grid-column: 1 / -1; min-height: 78px; padding: 0 70px 9px 0; border-bottom: 1px solid var(--border); }
  .location-cell { grid-column: 1; padding: 0; border: 0; }
  .target-cell { grid-column: 2; }
  .deadline-cell { grid-column: 3; }
  .match { position: absolute; top: 39px; right: 0; width: 64px; text-align: right; }
  .match .cell-label, .match p { display: none; }
  .cell-label { margin-bottom: 3px; font-size: 10px; }
  .cell h3 { max-height: 2.84em; font-size: 15px; -webkit-line-clamp: 2; }
  .role-heading { display: grid; gap: 2px; }
  .role-heading .salary { font-size: 12px; }
  .cell strong { white-space: normal; }
  .cell p { -webkit-line-clamp: 2; }
  .match strong { font-size: 22px; }
  .insights { margin-top: 8px; padding-top: 7px; }
  .insights p { display: -webkit-box; white-space: normal; -webkit-box-orient: vertical; -webkit-line-clamp: 1; }
  .job-row.no-match { grid-template-columns: 1.25fr .95fr .8fr; gap: 10px; }
  .job-row.no-match .role { padding-right: 0; }
}

@media (max-width: 350px) {
  .job-row, .job-row.no-match { grid-template-columns: 1.18fr .96fr .86fr; gap: 6px; }
  .cell-label { font-size: 9px; }
  .cell:not(.role) strong { font-size: 11px; }
  .actions { display: grid; grid-template-columns: minmax(112px, .9fr) minmax(120px, 1.1fr); gap: 4px; padding: 4px 10px 4px 19px; }
  .actions :deep(.status) { width: 100%; max-width: none; min-height: 44px; height: 44px; }
  .detail { width: 100%; }
}
.cell-label,.role-heading>div small,.company-line small,.company-facts small,.collection-action{font-size:13px}.role-heading .salary,.company-line strong,.cell p small,.company-facts span,.cell:not(.role) strong{font-size:14px}.cell h3{font-size:17px;line-height:1.4}.actions :deep(.status),.detail{font-size:14px}
@media(max-width:350px){.cell-label{font-size:12px}.cell:not(.role) strong{font-size:13px}}
</style>
