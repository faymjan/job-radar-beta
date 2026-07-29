<script setup lang="ts">
import { computed } from 'vue'
import { ArrowUpRight, BriefcaseBusiness, CalendarClock, CircleAlert, GraduationCap, MapPin } from 'lucide-vue-next'
import type { Job } from '../../types'
import { displayCohorts, displayPositionSummary, displayPositionTitle, displayStatusInfo } from '../jobs/presentation'
import JobVisibilityBadges from '../jobs/JobVisibilityBadges.vue'

const props = defineProps<{ job: Job }>()

const recruitmentType = computed(() => props.job.batch || props.job.employment_type || '')
// 招聘对象以 Graduate Eligibility V2 届别信息为主（jiebie_years 仅兼容回退）
const graduateYears = computed(() => displayCohorts(props.job))
const updatedAt = computed(() => (props.job.date_posted || props.job.last_change_at || '').slice(0, 10))
const deadlineLabels: Record<string, string> = {
  ROLLING: '长期有效',
  OPEN: '招聘中',
  CLOSING_SOON: '即将截止',
  DUE_TODAY: '今日截止',
  EXPIRED: '已截止',
  OFFICIAL_CLOSED: '已关闭',
}
const deadlineLabel = computed(() => deadlineLabels[props.job.deadline_status || ''] || '')
// 主状态来自契约 user_display_status（displayStatusInfo 内含旧布尔字段兼容回退）
const pendingNotice = computed(() => {
  const status = displayStatusInfo(props.job)
  if (status && !['closing-soon', 'expired', 'closed'].includes(status.tone)) return status.text
  if (!props.job.apply_url && !props.job.apply_instruction) return '投递入口核实中'
  if (props.job.deadline_status === 'UNKNOWN' && !status) return '招聘状态待确认'
  return ''
})
const applicationLabels: Record<string, string> = {
  intended: '已加入想投',
  applied: '已投递',
  written: '笔试阶段',
  interview: '面试阶段',
  offer: '已获 Offer',
  rejected: '流程结束',
  ignored: '暂不考虑',
}
const applicationLabel = computed(() => applicationLabels[props.job.applicationStatus || ''] || '')
</script>

<template>
  <article class="company-job-card">
    <div class="job-heading">
      <div>
        <h3>{{ displayPositionTitle(job) }}</h3>
        <p v-if="displayPositionSummary(job)">{{ displayPositionSummary(job) }}</p>
        <p v-if="job.basic_summary" class="basic-summary">{{ job.basic_summary }}</p>
        <JobVisibilityBadges :job="job" />
      </div>
      <span v-if="deadlineLabel" class="deadline" :class="job.deadline_status?.toLowerCase()">{{ deadlineLabel }}</span>
    </div>

    <div class="job-facts" aria-label="岗位信息">
      <span v-if="job.location"><MapPin :size="15" /><b>工作地点</b>{{ job.location }}</span>
      <span v-if="recruitmentType"><BriefcaseBusiness :size="15" /><b>招聘类型</b>{{ recruitmentType }}</span>
      <span v-if="graduateYears"><GraduationCap :size="15" /><b>适用毕业年份</b>{{ graduateYears }}</span>
      <span v-if="updatedAt"><CalendarClock :size="15" /><b>更新于</b>{{ updatedAt }}</span>
    </div>

    <div v-if="job.salary_text || job.education_text || job.experience_text" class="job-details">
      <span v-if="job.salary_text">{{ job.salary_text }}</span>
      <span v-if="job.education_text">{{ job.education_text }}</span>
      <span v-if="job.experience_text">{{ job.experience_text }}</span>
    </div>

    <div class="job-footer">
      <span v-if="pendingNotice" class="pending"><CircleAlert :size="14" />{{ pendingNotice }}</span>
      <span v-else-if="applicationLabel" class="application-state">{{ applicationLabel }}</span>
      <span v-else class="verified-state">岗位信息已收录</span>
      <RouterLink :to="`/jobs-next/job/${encodeURIComponent(job.job_id)}`">查看岗位详情 <ArrowUpRight :size="15" /></RouterLink>
    </div>
  </article>
</template>

<style scoped>
.company-job-card{display:grid;min-width:0;gap:13px;padding:17px 18px;border:1px solid var(--border);border-left:4px solid var(--primary);border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm);transition:border-color var(--motion-fast),box-shadow var(--motion-fast),transform var(--motion-fast)}
.company-job-card:hover{border-color:color-mix(in srgb,var(--primary) 42%,var(--border));box-shadow:var(--shadow);transform:translateY(-1px)}
.job-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:14px}.job-heading>div{min-width:0}.job-heading h3{margin:0;color:var(--text-primary);font-size:17px;line-height:1.35;letter-spacing:0}.job-heading p{margin:4px 0 0;color:var(--text-muted);font-size:11px;line-height:1.45}.deadline{flex:0 0 auto;padding:4px 7px;border-radius:5px;background:var(--success-soft);color:var(--success);font-size:10px;font-weight:800}.deadline.closing_soon,.deadline.due_today{background:var(--warning-soft);color:var(--warning)}.deadline.expired,.deadline.official_closed{background:var(--surface-subtle);color:var(--text-muted)}
.job-facts{display:flex;flex-wrap:wrap;gap:7px 14px}.job-facts span{display:inline-flex;min-width:0;align-items:center;gap:5px;color:var(--text-secondary);font-size:11px}.job-facts svg{flex:0 0 auto;color:var(--teal)}.job-facts b{color:var(--text-muted);font-size:9px;font-weight:700}
.job-details{display:flex;flex-wrap:wrap;gap:6px}.job-details span{padding:4px 7px;border-radius:5px;background:var(--surface-subtle);color:var(--text-secondary);font-size:10px}
.job-footer{display:flex;min-width:0;align-items:center;justify-content:space-between;gap:12px;padding-top:11px;border-top:1px solid var(--border)}.job-footer>span{display:inline-flex;min-width:0;align-items:center;gap:5px;font-size:10px;font-weight:750}.pending{color:var(--warning)}.application-state{color:var(--violet)}.verified-state{color:var(--text-muted)}.job-footer a{min-height:40px;display:inline-flex;flex:0 0 auto;align-items:center;gap:4px;color:var(--primary);font-size:11px;font-weight:800;text-decoration:none}.job-footer a:hover{text-decoration:underline}
@media(max-width:599px){.company-job-card{gap:11px;padding:14px 13px 13px}.job-heading{gap:8px}.job-heading h3{font-size:16px}.job-facts{display:grid;grid-template-columns:1fr 1fr;gap:8px}.job-facts span{align-items:flex-start;flex-wrap:wrap}.job-facts b{width:100%;padding-left:20px}.job-footer{align-items:flex-start;flex-direction:column}.job-footer a{width:100%;justify-content:center;border:1px solid var(--border);border-radius:7px;background:var(--surface-subtle)}}
.job-heading h3{font-size:18px}.job-heading p,.deadline,.job-facts span,.job-facts b,.job-details span,.job-footer>span,.job-footer a{font-size:13px;line-height:1.5}
@media(max-width:599px){.job-heading h3{font-size:17px}}
</style>
