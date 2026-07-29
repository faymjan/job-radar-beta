<script setup lang="ts">
import { ArrowUpRight, Clock3, GraduationCap, MapPin, UsersRound } from 'lucide-vue-next'
import type { ApplicationStatus, Job } from '../../types'
import { displayCohorts, displayCompanyName, displayPositionSummary, displayPositionTitle } from './presentation'
import JobVisibilityBadges from './JobVisibilityBadges.vue'
import { isForeignEnterpriseLocked } from './access'

defineProps<{ jobs: Job[]; selected?: string }>()
defineEmits<{
  select: [Job]
  prefetch: [Job]
  status: [Job, ApplicationStatus]
}>()

// 招聘对象以 Graduate Eligibility V2 为主显示来源（jiebie_years 仅兼容回退）
const target = (job: Job) => [job.batch, displayCohorts(job)].filter(Boolean).join(' · ')
const deadline = (job: Job) => ({
  ROLLING: '长期有效', UNKNOWN: '待确认', OPEN: '开放中', CLOSING_SOON: '即将截止',
  DUE_TODAY: '今日截止', EXPIRED: '已截止', OFFICIAL_CLOSED: '已关闭',
}[job.deadline_status || ''] || job.deadline_status || '待确认')
const score = (job: Job) => typeof job.match?.overall_score === 'number' ? Math.round(job.match.overall_score) : null
const companyMark = (job: Job) => displayCompanyName(job).trim().slice(0, 2)
const companyTone = (company?: string) => `tone-${[...(company || '企')].reduce((sum, char) => sum + (char.codePointAt(0) || 0), 0) % 5}`
const statusLabel = (job: Job) => {
  if (score(job) !== null) return `${score(job)} 分匹配`
  if (['CLOSING_SOON', 'DUE_TODAY'].includes(job.deadline_status || '')) return '尽快投递'
  return '可查看'
}
const statusTone = (job: Job) => score(job) !== null ? 'matched' : ['CLOSING_SOON', 'DUE_TODAY'].includes(job.deadline_status || '') ? 'urgent' : 'neutral'
const updatedAt = (job: Job) => (job.last_change_at || job.date_posted || '').slice(0, 10)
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
            <small v-if="job.position_zh && job.position_zh !== job.position">{{ job.position_zh }}</small>
            <JobVisibilityBadges :job="job" />
          </div>
          <div class="headline-side">
            <strong v-if="job.salary_text" class="salary">{{ job.salary_text }}</strong>
            <span :class="['decision', statusTone(job)]">{{ statusLabel(job) }}</span>
          </div>
        </div>
        <div class="facts" aria-label="岗位关键条件">
          <span v-if="job.location">
            <MapPin :size="15" aria-hidden="true" />
            <span class="location-copy">{{ job.location }}<small v-if="job.location_zh && job.location_zh !== job.location">{{ job.location_zh }}</small></span>
          </span>
          <span v-if="target(job)"><UsersRound :size="15" aria-hidden="true" />{{ target(job) }}</span>
          <span v-if="job.education_text"><GraduationCap :size="15" aria-hidden="true" />{{ job.education_text }}</span>
          <span :class="{ urgent: ['CLOSING_SOON', 'DUE_TODAY'].includes(job.deadline_status || '') }">
            <Clock3 :size="15" aria-hidden="true" />{{ deadline(job) }}<template v-if="job.days_left != null"> · {{ job.days_left }}天</template>
          </span>
        </div>
        <div class="tags">
          <span v-if="displayPositionSummary(job)" class="direction" :title="displayPositionSummary(job)">{{ displayPositionSummary(job) }}</span>
          <span v-if="job.employment_type" class="employment">{{ job.employment_type }}</span>
          <span v-if="job.education_text" class="education">{{ job.education_text }}</span>
          <span v-for="skill in (job.skills || []).slice(0, 2)" :key="skill" class="skill">{{ skill }}</span>
        </div>
        <div class="company-row">
          <span :class="['company-mark', companyTone(job.company)]" aria-hidden="true">{{ companyMark(job) }}</span>
          <span class="company-copy">
            <strong>{{ displayCompanyName(job) }}</strong>
            <small v-if="job.company_zh && job.company_zh !== job.company" class="company-translation">{{ job.company_zh }}</small>
          </span>
        </div>
        <p v-if="job.basic_summary" class="basic-summary">{{ job.basic_summary }}</p>
      </button>
      <footer>
        <small v-if="updatedAt(job)">更新于 {{ updatedAt(job) }}</small>
        <button type="button" @click="$emit('select', job)">{{ detailLabel(job) }} <ArrowUpRight :size="16" /></button>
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
  border: 0;
  border-left: 4px solid var(--accent);
  border-radius: 10px;
  box-shadow: 0 2px 9px color-mix(in srgb, var(--text-primary) 5%, transparent);
  transition: border-color 180ms, box-shadow 180ms, background 180ms;
}
.result-item:hover, .result-item.selected {
  outline: 1px solid color-mix(in srgb, var(--primary) 48%, var(--border));
  box-shadow: 0 7px 20px color-mix(in srgb, var(--primary) 10%, transparent);
}
.result-item.selected { background: color-mix(in srgb, var(--primary-soft) 34%, var(--surface)); }
.result-main { width: 100%; padding: 14px 15px 12px; border: 0; background: transparent; color: inherit; text-align: left; }
.title-row { display: flex; min-width: 0; align-items: flex-start; gap: 10px; }
.translated-title{min-width:0;flex:1}.translated-title small{display:block;overflow:hidden;margin-top:2px;color:var(--primary);font-size:11px;font-weight:760;text-overflow:ellipsis;white-space:nowrap}h2 { display: -webkit-box; overflow: hidden; margin: 0; color: var(--text-primary); font-size: 17px; line-height: 1.35; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.headline-side { display: grid; flex: 0 0 auto; justify-items: end; gap: 5px; }
.salary { color: var(--success); font-size: 14px; white-space: nowrap; }
.decision { flex: 0 0 auto; padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 800; white-space: nowrap; }
.decision.matched { background: var(--success-soft); color: var(--success); }
.decision.urgent { background: var(--orange-soft); color: var(--orange); }
.decision.neutral { background: var(--primary-soft); color: var(--primary); }
.facts { display: flex; flex-wrap: wrap; gap: 7px 14px; margin-top: 11px; }
.facts span { display: inline-flex; min-width: 0; align-items: center; gap: 4px; color: var(--text-secondary); font-size: 12px; }
.facts span:first-child { max-width: 100%; }
.facts .location-copy{display:grid;gap:1px}.facts .location-copy small{color:var(--primary);font-size:10px;font-weight:720}
.facts svg { flex: 0 0 auto; color: var(--text-muted); }
.facts .urgent { color: var(--danger); font-weight: 750; }
.tags { display: flex; min-width: 0; gap: 6px; margin-top: 11px; overflow: hidden; }
.tags span { overflow: hidden; flex: 0 1 auto; padding: 3px 7px; border-radius: 5px; font-size: 11px; font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
.tags .direction { max-width: 48%; background: var(--teal-soft); color: var(--teal); }
.tags .employment { background: var(--violet-soft); color: var(--violet); }
.tags .education { background: var(--orange-soft); color: var(--orange); }
.tags .skill { background: var(--surface-subtle); color: var(--text-secondary); }
.company-row { display: flex; min-width: 0; align-items: center; gap: 8px; margin-top: 12px; }
.company-mark { display: grid; flex: 0 0 auto; place-items: center; width: 30px; height: 30px; border: 1px solid transparent; border-radius: 8px; font-size: 10px; font-weight: 850; }
.company-mark.tone-0 { border-color: color-mix(in srgb, var(--primary) 26%, var(--border)); background: var(--primary-soft); color: var(--primary); }
.company-mark.tone-1 { border-color: color-mix(in srgb, var(--teal) 26%, var(--border)); background: var(--teal-soft); color: var(--teal); }
.company-mark.tone-2 { border-color: color-mix(in srgb, var(--violet) 26%, var(--border)); background: var(--violet-soft); color: var(--violet); }
.company-mark.tone-3 { border-color: color-mix(in srgb, var(--orange) 26%, var(--border)); background: var(--orange-soft); color: var(--orange); }
.company-mark.tone-4 { border-color: color-mix(in srgb, var(--success) 26%, var(--border)); background: var(--success-soft); color: var(--success); }
.company-copy { min-width: 0; }
.company-copy strong, .company-copy small { display: flex; overflow: hidden; align-items: center; gap: 4px; text-overflow: ellipsis; white-space: nowrap; }
.company-copy strong { color: var(--text-primary); font-size: 13px; }
.company-copy small { color: var(--text-muted); font-size: 10px; }
.company-copy .company-translation{color:var(--primary)}
.company-tags { display: flex; min-width: 0; margin-left: auto; gap: 6px; overflow: hidden; }
.company-tags b { overflow: hidden; max-width: 132px; padding: 3px 7px; border-radius: 6px; background: var(--teal-soft); color: var(--teal); font-size: 10px; font-weight: 730; text-overflow: ellipsis; white-space: nowrap; }
.company-tags b:last-child { background: var(--violet-soft); color: var(--violet); }
.basic-summary { overflow: hidden; margin: 8px 0 0; color: var(--text-secondary); font-size: 12px; line-height: 1.5; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
footer { min-height: 48px; display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 2px 14px; border-top: 1px solid color-mix(in srgb, var(--border) 72%, transparent); background: color-mix(in srgb, var(--surface-subtle) 48%, var(--surface)); }
footer small { color: var(--text-muted); font-size: 13px; }
footer button { min-height: 40px; display: inline-flex; align-items: center; gap: 3px; border: 0; background: transparent; color: var(--primary); font-size: 14px; font-weight: 800; }

@media (max-width: 980px) {
  .rail { max-height: none; overflow: visible; contain: none; }
  .result-main { padding: 13px 14px 11px; }
  .facts { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(92px, .8fr) minmax(94px, .8fr); gap: 8px; }
  .facts span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
}
@media (max-width: 520px) {
  .facts { grid-template-columns: 1fr 1fr; }
  .facts span:first-child { grid-column: 1 / -1; }
  h2 { font-size: 16px; }
  .headline-side { gap: 4px; }
  .salary { font-size: 13px; }
  .company-tags { display: none; }
  .tags .direction { max-width: 62%; }
}
h2{font-size:18px}.translated-title small,.decision,.facts span,.facts .location-copy small,.tags span,.company-copy small,.company-tags b{font-size:13px}.salary,.company-copy strong{font-size:15px}
@media(max-width:520px){h2{font-size:17px}.salary{font-size:14px}}
</style>
