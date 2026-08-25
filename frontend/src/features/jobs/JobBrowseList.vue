<script setup lang="ts">
import { ArrowUpRight, BriefcaseBusiness, GraduationCap, MapPin, UsersRound } from 'lucide-vue-next'
import type { ApplicationStatus, Job } from '../../types'
import { displayCompanyName, displayEnterpriseNature, displayIndustry, displayJobLocation, displayPositionSummary, displayPositionTitle, displayPublicSubject, displayRecruitmentTarget } from './presentation'
import { splitLocations } from './locations'
import JobVisibilityBadges from './JobVisibilityBadges.vue'
import { isForeignEnterpriseLocked } from './access'

defineProps<{ jobs: Job[]; selected?: string }>()
defineEmits<{
  select: [Job]
  prefetch: [Job]
  status: [Job, ApplicationStatus]
}>()

const target = (job: Job) => [job.batch, displayRecruitmentTarget(job)].filter(Boolean).join(' · ')
const deadline = (job: Job) => ({
  ROLLING: '长期有效', UNKNOWN: '待确认', OPEN: '开放中', CLOSING_SOON: '即将截止',
  DUE_TODAY: '今日截止', EXPIRED: '已截止', OFFICIAL_CLOSED: '已关闭',
}[job.deadline_status || ''] || job.deadline_status || '待确认')
const score = (job: Job) => typeof job.match?.overall_score === 'number' ? Math.round(job.match.overall_score) : null
const companyMark = (job: Job) => displayCompanyName(job).trim().slice(0, 2)
const enterpriseNature = (job: Job) => displayEnterpriseNature(job)
const canonicalEmployer = (job: Job) => displayPublicSubject(job.canonical_employer_name, '规范主体待确认')
const statusLabel = (job: Job) => {
  if (score(job) !== null) return `AI 匹配 ${score(job)}`
  if (['CLOSING_SOON', 'DUE_TODAY'].includes(job.deadline_status || '')) return '尽快投递'
  return '当前可投'
}
const statusTone = (job: Job) => score(job) !== null ? 'matched' : ['CLOSING_SOON', 'DUE_TODAY'].includes(job.deadline_status || '') ? 'urgent' : 'neutral'
const updatedAt = (job: Job) => (job.last_change_at || job.date_posted || '').slice(0, 10)
const coreTags = (job: Job) => [displayPositionSummary(job), job.employment_type, ...(job.skills || [])].filter(Boolean) as string[]
const sourceLabel = (job: Job) => job.source_reliability === 'verified_source' ? '官方来源' : job.sources?.length ? '来源可追溯' : ''
const aiReason = (job: Job) => job.match?.reasons?.[0] || ''
const locations = (job: Job) => splitLocations(displayJobLocation(job))
const locationLabel = (job: Job) => {
  const values = locations(job)
  return `${values.slice(0, 3).join(' · ')}${values.length > 3 ? ` · 等 ${values.length - 3} 地` : ''}`
}
const detailLabel = (job: Job) => isForeignEnterpriseLocked(job)
  ? '查看 VIP 权益'
  : score(job) !== null ? '查看 AI 分析' : '查看详情'
</script>

<template>
  <section class="rail" aria-label="招聘信息结果列表">
    <article
      v-for="job in jobs"
      :key="job.job_id"
      :class="['result-item', { selected: selected === job.job_id }]"
      @mouseenter="$emit('prefetch', job)"
    >
      <button class="result-main" type="button" @click="$emit('select', job)">
        <div class="title-row">
          <div class="translated-title">
            <h2>{{ displayPositionTitle(job) }}</h2>
            <span v-if="job.record_kind === 'collection'" class="collection-label">招聘方向合集</span>
            <small v-if="job.position_zh && job.position_zh !== job.position">{{ job.position_zh }}</small>
            <JobVisibilityBadges :job="job" />
          </div>
          <div class="headline-side">
            <strong v-if="job.salary_text" class="salary">{{ job.salary_text }}</strong>
          <span :class="['decision', statusTone(job)]">{{ statusLabel(job) }}</span>
          </div>
        </div>
        <div class="facts" aria-label="岗位关键条件">
          <span>
            <MapPin :size="15" aria-hidden="true" />
            <span class="location-copy">{{ locationLabel(job) }}<small v-if="job.location_zh && job.location_zh !== displayJobLocation(job)">{{ job.location_zh }}</small></span>
          </span>
          <span v-if="job.experience_text"><BriefcaseBusiness :size="15" aria-hidden="true" />{{ job.experience_text }}</span>
          <span v-if="job.education_text"><GraduationCap :size="15" aria-hidden="true" />{{ job.education_text }}</span>
          <span v-if="target(job)"><UsersRound :size="15" aria-hidden="true" />{{ target(job) }}</span>
        </div>
        <div class="company-row">
          <span class="company-mark" aria-hidden="true">{{ companyMark(job) }}</span>
          <span class="company-copy">
            <strong>{{ displayCompanyName(job) }}</strong>
            <small v-if="job.company_zh && job.company_zh !== job.company" class="company-translation">{{ job.company_zh }}</small>
          </span>
          <span class="company-meta">{{ displayIndustry(job) }}</span>
        </div>
        <div class="subject-facts" aria-label="岗位主体信息">
          <span><b>企业性质</b>{{ enterpriseNature(job) }}</span>
          <span v-if="job.recruiting_organization_name"><b>招聘组织</b>{{ job.recruiting_organization_name }}</span>
          <span v-if="canonicalEmployer(job)"><b>规范主体</b>{{ canonicalEmployer(job) }}</span>
        </div>
        <div v-if="coreTags(job).length" class="tags">
          <span v-for="tag in coreTags(job).slice(0, 3)" :key="tag">{{ tag }}</span>
          <span v-if="coreTags(job).length > 3" class="tag-more">+{{ coreTags(job).length - 3 }}</span>
        </div>
        <p v-if="aiReason(job)" class="ai-reason">{{ aiReason(job) }}</p>
        <p v-if="job.basic_summary" class="basic-summary">{{ job.basic_summary }}</p>
      </button>
      <footer>
        <div><small v-if="updatedAt(job)">更新于 {{ updatedAt(job) }}</small><span :class="{ urgent: ['CLOSING_SOON', 'DUE_TODAY'].includes(job.deadline_status || '') }">{{ deadline(job) }}</span><span v-if="sourceLabel(job)">{{ sourceLabel(job) }}</span></div>
        <button type="button" @click="$emit('select', job)">{{ detailLabel(job) }} <ArrowUpRight :size="15" /></button>
      </footer>
    </article>
  </section>
</template>

<style scoped>
.rail {
  display: grid;
  gap: 9px;
  padding: 1px 5px 1px 1px;
}
.result-item {
  --accent: var(--primary);
  overflow: hidden;
  background: var(--surface);
  border: 1px solid var(--jr-border);
  border-left: 3px solid transparent;
  border-radius: 9px;
  box-shadow: var(--shadow-sm);
  transition: border-color 180ms, box-shadow 180ms, background 180ms;
}
.result-item:hover { border-color: var(--jr-brand-border); background: var(--jr-surface-hover); }
.result-item.selected { border-color: var(--jr-brand-border); border-left-color: var(--jr-brand); background: color-mix(in srgb,var(--jr-brand-soft) 72%,var(--surface)); box-shadow: 0 3px 12px rgb(66 74 181 / 8%); }
.result-main { width: 100%; padding: 14px 15px 12px; border: 0; background: transparent; color: inherit; text-align: left; }
.title-row { display: flex; min-width: 0; align-items: flex-start; gap: 10px; }
.translated-title{min-width:0;flex:1}.translated-title small{display:block;overflow:hidden;margin-top:2px;color:var(--text-muted);font-size:var(--font-caption);font-weight:650;text-overflow:ellipsis;white-space:nowrap}h2 { display: -webkit-box; overflow: hidden; margin: 0; color: var(--text-primary); font-size: var(--font-card-title); line-height: 1.35; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.collection-label{width:fit-content;min-height:22px;display:inline-flex;align-items:center;margin-top:4px;padding:1px 6px;border-radius:4px;background:var(--jr-tag-bg);color:var(--jr-tag-text);font-size:var(--font-caption);font-weight:700}
.headline-side { display: grid; flex: 0 0 auto; justify-items: end; gap: 5px; }
.salary { color: var(--jr-salary); font-size: var(--font-salary); white-space: nowrap; }
.decision { flex: 0 0 auto; min-height:24px;display:inline-flex;align-items:center;padding: 2px 7px; border-radius: 5px; font-size: var(--font-caption); font-weight: 750; white-space: nowrap; }
.decision.matched { background: var(--jr-brand-soft); color: var(--jr-brand-active); }
.decision.urgent { background: var(--orange-soft); color: var(--orange); }
.decision.neutral { background: var(--jr-radar-soft); color: var(--jr-radar); }
.facts { display: flex; flex-wrap: wrap; gap: 7px 14px; margin-top: 11px; }
.facts span { display: inline-flex; min-width: 0; align-items: center; gap: 4px; color: var(--text-secondary); font-size: var(--font-secondary); }
.facts span:first-child { max-width: 100%; }
.facts .location-copy{display:grid;gap:1px}.facts .location-copy small{color:var(--primary);font-size:10px;font-weight:720}
.facts svg { flex: 0 0 auto; color: var(--text-muted); }
.facts .urgent { color: var(--danger); font-weight: 750; }
.tags { display: flex; min-width: 0; gap: 6px; margin-top: 11px; overflow: hidden; }
.tags span { min-height:24px;display:inline-flex;align-items:center;overflow: hidden; flex: 0 1 auto; padding: 2px 7px; border-radius: 5px; background:var(--jr-tag-bg);color:var(--jr-tag-text);font-size: var(--font-caption); font-weight: 650; text-overflow: ellipsis; white-space: nowrap; }
.tags .tag-more{flex:0 0 auto;color:var(--text-muted)}
.company-row { display: flex; min-width: 0; align-items: center; gap: 8px; margin-top: 12px; }
.company-mark { display: grid; flex: 0 0 auto; place-items: center; width: 30px; height: 30px; border: 1px solid var(--jr-brand-border); border-radius: 7px; background:var(--jr-brand-soft);color:var(--jr-brand-active);font-size: 11px; font-weight: 800; }
.company-copy { min-width: 0; }
.company-copy strong, .company-copy small { display: flex; overflow: hidden; align-items: center; gap: 4px; text-overflow: ellipsis; white-space: nowrap; }
.company-copy strong { color: var(--text-primary); font-size: var(--font-body); }
.company-copy small { color: var(--text-muted); font-size: var(--font-caption); }
.company-copy .company-translation{color:var(--primary)}
.company-meta{min-width:0;margin-left:auto;overflow:hidden;color:var(--text-muted);font-size:var(--font-caption);text-overflow:ellipsis;white-space:nowrap}
.subject-facts{display:flex;min-width:0;flex-wrap:wrap;gap:6px 12px;margin-top:8px;padding-left:38px;color:var(--text-secondary);font-size:var(--font-caption)}
.subject-facts span{display:inline-flex;min-width:0;align-items:center;gap:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.subject-facts b{flex:0 0 auto;color:var(--text-muted);font-weight:700}
.ai-reason{overflow:hidden;margin:9px 0 0;color:var(--text-secondary);font-size:var(--font-secondary);line-height:1.4;text-overflow:ellipsis;white-space:nowrap}
.basic-summary{display:-webkit-box;overflow:hidden;margin:9px 0 0;color:var(--text-secondary);font-size:var(--font-secondary);line-height:1.5;-webkit-box-orient:vertical;-webkit-line-clamp:2}
.company-tags { display: flex; min-width: 0; margin-left: auto; gap: 6px; overflow: hidden; }
.company-tags b { overflow: hidden; max-width: 132px; padding: 3px 7px; border-radius: 6px; background: var(--teal-soft); color: var(--teal); font-size: 10px; font-weight: 730; text-overflow: ellipsis; white-space: nowrap; }
.company-tags b:last-child { background: var(--violet-soft); color: var(--violet); }
footer { min-height: 44px; display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 2px 14px; border-top: 1px solid var(--jr-border); background: var(--surface); }
footer>div{min-width:0;display:flex;align-items:center;gap:8px;overflow:hidden}footer small,footer span{color:var(--text-muted);font-size:var(--font-caption);white-space:nowrap}footer span{padding-left:8px;border-left:1px solid var(--border)}footer span:first-of-type{color:var(--success)}footer span.urgent{color:var(--warning)}
footer button { min-height: 38px; display: inline-flex; flex:0 0 auto;align-items: center; gap: 3px; border: 0; background: transparent; color: var(--primary); font-size: var(--font-button); font-weight: 750; }

@media (max-width: 980px) {
  .rail { max-height: none; overflow: visible; contain: none; }
  .result-main { padding: 13px 14px 11px; }
  .facts { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(92px, .8fr) minmax(94px, .8fr); gap: 8px; }
  .facts span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
}
@media (max-width: 520px) {
  .result-main{padding:13px 14px 10px}.facts { grid-template-columns: 1fr 1fr;gap:6px 10px;margin-top:9px }
  .facts span:first-child { grid-column: 1 / -1; }
  h2 { font-size: var(--font-card-title); }
  .headline-side { gap: 4px; }
  .salary { font-size: var(--font-salary); }
  .company-tags { display: none; }
  .company-row{margin-top:10px}.company-meta{max-width:42%}.subject-facts{display:grid;grid-template-columns:1fr;padding-left:38px;gap:4px}.tags{margin-top:9px}.ai-reason{font-size:var(--font-caption)}footer{min-height:42px;padding-inline:13px}
}
</style>
