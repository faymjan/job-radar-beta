<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ApplicationStatus, JobDetailResponse } from '../../types'
import ApplicationStatusMenu from './ApplicationStatusMenu.vue'
import ApplyActionBar from './ApplyActionBar.vue'
import JobVisibilityBadges from './JobVisibilityBadges.vue'
import ForeignEnterpriseAccessNotice from '../../components/ui/ForeignEnterpriseAccessNotice.vue'
import { isForeignEnterpriseLocked } from './access'
import { cohortLabelText, descriptionBlocks, displayAnalysisText, displayCompanyName, displayEnterpriseNature, displayIndustry, displayJobLocation, displayPositionSummary, displayPublicSubject, displayRecruitmentTarget, eligibilityReasonText, eligibilityResultText, graduationStatusText, hasEligibilityV2, isPlaceholderPosition as placeholderPosition, positionFragments } from './presentation'

const props = defineProps<{ detail?: JobDetailResponse; loading: boolean; isVip?: boolean }>()
defineEmits<{
  intend: []
  status: [ApplicationStatus]
  note: [string]
  external: []
}>()

const note = ref('')
const showOriginalRequirements = ref(false)
watch(() => props.detail?.application?.note, value => { note.value = value || '' }, { immediate: true })
watch(() => props.detail?.job.job_id, () => { showOriginalRequirements.value = false })

const deadline = (status?: string) => ({
  ROLLING: '长期有效',
  UNKNOWN: '待确认',
  OPEN: '开放中',
  CLOSING_SOON: '即将截止',
  DUE_TODAY: '今日截止',
  EXPIRED: '已截止',
  OFFICIAL_CLOSED: '已关闭',
}[status || ''] || status || '待确认')
const dateText = (value?: string) => value ? value.split('T')[0] : ''

const target = computed(() => {
  const job = props.detail?.job
  if (!job) return ''
  return [job.batch, displayRecruitmentTarget(job)].filter(Boolean).join(' · ')
})
const targetYears = computed(() => props.detail?.job ? displayRecruitmentTarget(props.detail.job) : '')
const eligibility = computed(() => {
  const job = props.detail?.job
  if (!job || !hasEligibilityV2(job)) return null
  const window = [job.accepted_graduation_date_from, job.accepted_graduation_date_to]
    .filter(Boolean).join(' 至 ')
  return {
    result: job.eligibility_result || job.eligibility_status || 'UNKNOWN',
    resultText: eligibilityResultText(job.eligibility_result || job.eligibility_status || 'UNKNOWN'),
    reasonText: eligibilityReasonText(job.eligibility_reason),
    confidence: typeof job.eligibility_confidence === 'number' ? Math.round(job.eligibility_confidence * 100) : null,
    graduationStatus: graduationStatusText(job.graduation_status),
    actualDate: job.actual_graduation_date || '',
    expectedDate: job.expected_graduation_date || '',
    cohortYear: job.graduation_cohort_year ?? null,
    monthsSince: job.months_since_graduation ?? null,
    acceptedWindow: window,
    cohortLabels: (job.recruitment_cohort_labels || []).map(cohortLabelText),
  }
})

const score = computed(() => typeof props.detail?.match?.overall_score === 'number'
  ? Math.round(props.detail.match.overall_score)
  : null)

const providedFacts = computed(() => props.detail?.match?.capability_evidence?.provided_facts || [])
const inferredFacts = computed(() => props.detail?.match?.capability_evidence?.ai_inferred || [])
const riskEvidence = computed(() => inferredFacts.value.filter(item => /不足|偏低|低置信|缺少|待核验|冲突|不符/.test(item)))
const positiveEvidence = computed(() => inferredFacts.value.filter(item => !riskEvidence.value.includes(item)))
const isPlaceholderPosition = computed(() => placeholderPosition(props.detail?.job.position))
const positionTitle = computed(() => {
  const job = props.detail?.job
  if (!job) return ''
  if (job.record_kind === 'collection') return '多岗位招聘合集'
  if (isPlaceholderPosition.value) return (job.position_scope || job.direction || '').trim() || '在招岗位'
  return job.position
})
const positionSummary = computed(() => {
  const job = props.detail?.job
  if (!job) return ''
  return displayPositionSummary(job)
})
const collectionPositions = computed(() => positionFragments(props.detail?.job.position).slice(0, 8))
const collectionRemaining = computed(() => Math.max(0, positionFragments(props.detail?.job.position).length - collectionPositions.value.length))
const descriptionText = computed(() => {
  const job = props.detail?.job
  if (!job) return ''
  return !showOriginalRequirements.value && job.requirements_zh ? job.requirements_zh : job.requirements
})
const descriptionGroups = computed(() => descriptionBlocks(descriptionText.value || undefined))
const foreignEnterpriseLocked = computed(() => isForeignEnterpriseLocked(props.detail?.job))
const canonicalCompany = computed(() => displayPublicSubject(props.detail?.job.canonical_employer_name, '规范主体待确认'))
const displaySubject = computed(() => displayPublicSubject(
  props.detail?.job.job_display_subject || props.detail?.job.recruiting_organization_name || props.detail?.job.company,
  '岗位展示主体待确认',
))
const sourceSubject = computed(() => displayPublicSubject(
  props.detail?.job.source_display_subject || props.detail?.job.company,
  '来源主体待确认',
))
const jobLocation = computed(() => props.detail?.job ? displayJobLocation(props.detail.job) : '工作地点待确认')
const jobIndustry = computed(() => props.detail?.job ? displayIndustry(props.detail.job) : '所属行业待确认')
const enterpriseNature = computed(() => props.detail?.job ? displayEnterpriseNature(props.detail.job) : '企业性质待确认')
</script>

<template>
  <aside class="panel" aria-live="polite">
    <div v-if="loading" class="detail-skeleton" role="status" aria-label="正在加载岗位详情">
      <span class="sr-only">正在加载岗位详情</span>
      <div class="skeleton-kicker"></div>
      <div class="skeleton-title"></div>
      <div class="skeleton-pills"><i></i><i></i><i></i></div>
      <div class="skeleton-section"><b></b><span></span><span></span><span class="short"></span></div>
      <div class="skeleton-actions"><i></i><i></i></div>
    </div>
    <div v-else-if="!detail" class="empty">
      <span>JOB RADAR</span>
      <h2>选择一个岗位查看详情</h2>
      <p>企业、岗位条件、匹配结论和投递记录会在这里按字段展开。</p>
    </div>

    <article v-else>
      <header class="detail-head">
        <p v-if="displayCompanyName(detail.job)" class="eyebrow">{{ displaySubject }}</p>
        <p v-if="detail.job.company_zh && detail.job.company_zh !== detail.job.company" class="company-zh">{{ detail.job.company_zh }}</p>
        <div class="detail-title-row">
          <h2>{{ positionTitle }}</h2>
          <strong v-if="detail.job.salary_text" class="salary">{{ detail.job.salary_text }}</strong>
        </div>
        <p v-if="detail.job.position_zh && detail.job.position_zh !== detail.job.position" class="position-zh">{{ detail.job.position_zh }}</p>
        <div class="headline-meta">
          <span class="location-meta">
            {{ jobLocation }}
            <small v-if="detail.job.location_zh && detail.job.location_zh !== jobLocation">{{ detail.job.location_zh }}</small>
          </span>
          <span v-if="detail.job.record_kind !== 'collection' && positionSummary">{{ positionSummary }}</span>
          <span v-if="target">{{ target }}</span>
          <span v-if="detail.job.employment_type" class="violet">{{ detail.job.employment_type }}</span>
          <span v-if="detail.job.education_text" class="orange">{{ detail.job.education_text }}</span>
        </div>
        <JobVisibilityBadges :job="detail.job" />
        <div v-if="detail.job.record_kind === 'collection'" class="collection-scope">
          <strong>招聘主题中识别到的岗位候选</strong>
          <div v-if="collectionPositions.length" class="collection-chips">
            <span v-for="item in collectionPositions" :key="item">{{ item }}</span>
            <span v-if="collectionRemaining" class="more">+{{ collectionRemaining }} 项</span>
          </div>
          <p>候选名称仅用于阅读拆分；只有人工核验后才会计为独立岗位。</p>
        </div>
        <p v-if="detail.job.basic_summary" class="basic-summary">{{ detail.job.basic_summary }}</p>
        <div v-if="!foreignEnterpriseLocked && detail.job.skills?.length" class="skill-list" aria-label="岗位技能">
          <span v-for="skill in detail.job.skills.slice(0, 8)" :key="skill">{{ skill }}</span>
        </div>
        <ApplyActionBar v-if="!foreignEnterpriseLocked"
          :url="detail.job.apply_url || undefined"
          :can-intend="detail.job.opening_quality !== 'unpublished'"
          @intend="$emit('intend')"
          @external="$emit('external')"
        />
        <RouterLink v-if="!foreignEnterpriseLocked && isVip && detail.job.opening_quality !== 'unpublished'" class="resume-optimize" :to="{ path: '/jobs-next/resumes', query: { jobId: detail.job.job_id } }">
          用我的简历匹配并优化这个岗位 →
        </RouterLink>
      </header>

      <ForeignEnterpriseAccessNotice v-if="foreignEnterpriseLocked" />
      <template v-else>

      <section v-if="detail.verifiedOpenings?.length" class="verified-openings">
        <div class="section-title">
          <div><span>VERIFIED</span><h3>已核验独立岗位</h3></div>
          <small>{{ detail.verifiedOpenings.length }} 个</small>
        </div>
        <p class="verified-note">以下子岗位已经拆分和人工核验，可按独立岗位理解。</p>
        <article v-for="opening in detail.verifiedOpenings" :key="opening.opening_id" class="opening-row">
          <div><strong>{{ opening.position }}</strong><span>{{ opening.company }}<template v-if="opening.location"> · {{ opening.location }}</template></span></div>
          <a v-if="opening.apply_url" :href="opening.apply_url" target="_blank" rel="noopener noreferrer" @click="$emit('external')">前往投递</a>
        </article>
      </section>

      <section class="description">
        <div class="section-title"><div><span>01</span><h3>职位描述与任职要求</h3></div><div class="description-tools"><small v-if="detail.job.enriched_at" class="verified-label">公开页面信息已补全</small><button v-if="detail.job.requirements_zh" type="button" @click="showOriginalRequirements = !showOriginalRequirements">{{ showOriginalRequirements ? '查看中文翻译' : '查看英文原文' }}</button></div></div>
        <p v-if="detail.job.requirements_zh" class="translation-note">{{ showOriginalRequirements ? '当前显示官网英文原文' : '中文为缓存翻译，岗位要求以官网英文原文为准' }}</p>
        <div v-if="descriptionText" class="description-groups">
          <div v-for="(group, index) in descriptionGroups" :key="`${group.title}-${index}`" class="description-group">
            <h4 v-if="group.title">{{ group.title }}</h4>
            <ul v-if="group.items.length > 1">
              <li v-for="item in group.items" :key="item">{{ item }}</li>
            </ul>
            <p v-else>{{ group.items[0] }}</p>
          </div>
        </div>
        <div v-else class="description-empty">
          <strong>当前记录尚未提取到完整岗位职责</strong>
          <p>系统只展示官网或已核验来源中的真实内容，不会用通用模板补写。</p>
          <a v-if="detail.job.apply_url" :href="detail.job.apply_url" target="_blank" rel="noopener noreferrer" @click="$emit('external')">前往投递页面查看完整信息 →</a>
        </div>
      </section>

      <section class="structured">
        <div class="section-title">
          <div><span>02</span><h3>职位概览</h3></div>
        </div>
        <dl class="overview-list">
          <div><dt>所属规范主体</dt><dd>{{ canonicalCompany }}</dd></div>
          <div><dt>招聘组织</dt><dd>{{ detail.job.recruiting_organization_name || '未标注' }}</dd></div>
          <div><dt>岗位页面展示主体</dt><dd>{{ displaySubject }}</dd></div>
          <div><dt>企业性质</dt><dd>{{ enterpriseNature }}</dd></div>
          <div><dt>来源主体</dt><dd>{{ sourceSubject }}</dd></div>
          <div><dt>工作地点</dt><dd>{{ jobLocation }}</dd></div>
          <div v-if="detail.job.direction || detail.job.position_scope"><dt>岗位方向</dt><dd>{{ detail.job.direction || detail.job.position_scope }}</dd></div>
          <div><dt>所属行业</dt><dd>{{ jobIndustry }}</dd></div>
          <div v-if="detail.job.batch"><dt>招聘批次</dt><dd>{{ detail.job.batch }}</dd></div>
          <div><dt>招聘对象</dt><dd>{{ targetYears }}</dd></div>
          <div><dt>截止时间</dt><dd>{{ dateText(detail.job.deadline_at) || deadline(detail.job.deadline_status) }}</dd></div>
          <div v-if="detail.job.employment_type"><dt>用工类型</dt><dd>{{ detail.job.employment_type }}</dd></div>
          <div v-if="detail.job.education_text"><dt>学历要求</dt><dd>{{ detail.job.education_text }}</dd></div>
          <div v-if="detail.job.experience_text"><dt>经验要求</dt><dd>{{ detail.job.experience_text }}</dd></div>
          <div v-if="detail.job.salary_text"><dt>薪酬信息</dt><dd class="salary-value">{{ detail.job.salary_text }}</dd></div>
          <div v-if="detail.job.date_posted"><dt>发布日期</dt><dd>{{ detail.job.date_posted.slice(0, 10) }}</dd></div>
        </dl>
      </section>

      <section v-if="eligibility" class="eligibility" aria-label="报名资格判定">
        <div class="section-title">
          <div><span>V2</span><h3>报名资格判定</h3></div>
          <small>毕业资格规则 · 以官网要求为准</small>
        </div>
        <div :class="['eligibility-verdict', eligibility.result.toLowerCase()]">
          <strong>{{ eligibility.resultText || '资格待确认' }}</strong>
          <p v-if="eligibility.reasonText">判定依据：{{ eligibility.reasonText }}</p>
          <small v-if="eligibility.confidence != null">判定置信度 {{ eligibility.confidence }}%</small>
        </div>
        <div v-if="eligibility.cohortLabels.length" class="cohort-chips" aria-label="招聘对象届别">
          <span v-for="label in eligibility.cohortLabels" :key="label">{{ label }}</span>
        </div>
        <dl class="overview-list eligibility-list">
          <div v-if="eligibility.graduationStatus"><dt>毕业状态</dt><dd>{{ eligibility.graduationStatus }}</dd></div>
          <div v-if="eligibility.actualDate"><dt>实际毕业日期</dt><dd>{{ eligibility.actualDate }}</dd></div>
          <div v-if="eligibility.expectedDate"><dt>预计毕业日期</dt><dd>{{ eligibility.expectedDate }}</dd></div>
          <div v-if="eligibility.cohortYear != null"><dt>毕业届别年份</dt><dd>{{ eligibility.cohortYear }} 届</dd></div>
          <div v-if="eligibility.monthsSince != null"><dt>毕业后月数</dt><dd>{{ eligibility.monthsSince }} 个月{{ eligibility.monthsSince <= 60 ? '（5 年内）' : '（超过 5 年）' }}</dd></div>
          <div v-if="eligibility.acceptedWindow"><dt>接受毕业窗口</dt><dd>{{ eligibility.acceptedWindow }}</dd></div>
        </dl>
        <p class="eligibility-note">资格判定基于官方公开要求自动分析，结论为 UNKNOWN 时不影响岗位展示；请以官网报名条件为最终依据。</p>
      </section>

      <section class="analysis">
        <div class="section-title">
          <div><span>03</span><h3>岗位决策分析</h3></div>
          <small>基于当前账号已确认画像</small>
        </div>

        <div v-if="!isVip" class="vip-locked">
          <div class="vip-mark">VIP</div>
          <div>
            <strong>个性化匹配为 VIP 功能</strong>
            <p>普通账号仍可查看完整岗位库、筛选岗位、记录想投状态和维护投递备注。</p>
          </div>
          <RouterLink to="/jobs-next/account/membership">查看 VIP 方案</RouterLink>
        </div>
        <div v-if="isVip && detail.match?.decision_summary" class="decision-brief">
          <span>{{ displayAnalysisText(detail.match.action_suggestion) }}</span>
          <strong>{{ displayAnalysisText(detail.match.decision_summary) }}</strong>
          <small>可解释画像分析 · 不使用其他用户数据</small>
        </div>
        <div v-if="isVip && detail.match" class="score-board">
          <div class="score">
            <span>岗位适配估计</span>
            <strong>{{ detail.match.fit_estimate?.point ?? score ?? '—' }}<small v-if="score !== null">%</small></strong>
            <small v-if="detail.match.fit_estimate">{{ detail.match.fit_estimate.low }}–{{ detail.match.fit_estimate.high }} · {{ detail.match.fit_estimate.label }}</small>
          </div>
          <div><span>行动建议</span><strong>{{ displayAnalysisText(detail.match.action_suggestion) }}</strong></div>
          <div><span>方向匹配</span><strong>{{ detail.match.fit_dimensions?.direction?.score ?? detail.match.career_score ?? '—' }}</strong><small v-if="detail.match.fit_dimensions?.direction">{{ detail.match.fit_dimensions.direction.label }}</small></div>
          <div><span>能力证据</span><strong>{{ detail.match.fit_dimensions?.capability?.score ?? detail.match.capability_evidence?.capability_score ?? '—' }}</strong><small v-if="detail.match.fit_dimensions?.capability">{{ detail.match.fit_dimensions.capability.label }}</small></div>
        </div>
        <div v-else-if="isVip" class="not-scored">
          <strong>尚未生成个性化匹配</strong>
          <p>完善求职画像后，系统会给出匹配分、推荐结论、优势和风险。这里不会用虚构数据填充。</p>
          <RouterLink to="/jobs-next/profile">去完善画像 →</RouterLink>
        </div>

        <div v-if="isVip && detail.match" class="evidence">
          <div class="positive">
            <h4>优势与已确认事实</h4>
            <p v-for="item in [...(detail.match.reasons || []), ...providedFacts, ...positiveEvidence].slice(0, 5)" :key="item">{{ item }}</p>
            <p v-if="!detail.match.reasons?.length && !providedFacts.length && !positiveEvidence.length">暂无明确优势证据</p>
          </div>
          <div class="negative">
            <h4>风险与待补信息</h4>
            <p v-for="item in [...(detail.match.gaps || []), ...riskEvidence].slice(0, 4)" :key="item">{{ item }}</p>
            <p v-if="!detail.match.gaps?.length && !riskEvidence.length">暂无明显风险项</p>
          </div>
        </div>
        <div v-if="isVip && detail.match?.next_actions?.length" class="action-plan">
          <h4>建议按这个顺序行动</h4>
          <ol><li v-for="item in detail.match.next_actions" :key="item">{{ item }}</li></ol>
          <p v-if="detail.match.confidence_reasons?.length">判断边界：{{ detail.match.confidence_reasons.join('；') }}</p>
        </div>
        <p v-if="isVip && detail.match?.fit_estimate" class="probability-boundary">{{ detail.match.fit_estimate.disclaimer }}</p>

        <div v-if="isVip && detail.match?.hiring_persona" class="career-playbook">
          <section class="persona-card">
            <span>招聘画像</span>
            <h4>{{ detail.match.hiring_persona.headline }}</h4>
            <ul><li v-for="item in detail.match.hiring_persona.signals" :key="item">{{ item }}</li></ul>
            <small>{{ detail.match.hiring_persona.basis }}</small>
          </section>
          <section class="knowledge-card">
            <span>知识与技能差距</span>
            <div v-for="item in detail.match.knowledge_plan" :key="item.name" :class="['knowledge-row', item.status]">
              <strong>{{ item.name }}</strong><p>{{ item.action }}</p>
            </div>
          </section>
          <section class="experience-card">
            <span>经历补齐路线</span>
            <ol><li v-for="item in detail.match.experience_plan" :key="item">{{ item }}</li></ol>
          </section>
          <section v-if="detail.match.practice_project" class="project-card">
            <span>可独立完成的训练项目</span>
            <h4>{{ detail.match.practice_project.title }}</h4>
            <p>{{ detail.match.practice_project.goal }}</p>
            <div><b v-for="item in detail.match.practice_project.deliverables" :key="item">{{ item }}</b></div>
            <small>{{ detail.match.practice_project.integrityRule }}</small>
          </section>
          <section class="resume-card">
            <span>定向简历策略</span>
            <ol><li v-for="item in detail.match.resume_focus" :key="item">{{ item }}</li></ol>
            <RouterLink :to="`/jobs-next/resumes?jobId=${encodeURIComponent(detail.job.job_id)}`">进入简历中心生成定制版 →</RouterLink>
          </section>
        </div>
      </section>

      <section v-if="detail.job.opening_quality !== 'unpublished'" class="tracking">
        <div class="section-title"><div><span>04</span><h3>投递跟进</h3></div></div>
        <label>当前状态</label>
        <ApplicationStatusMenu
          :model-value="detail.application?.status"
          :label="`更新${displayCompanyName(detail.job)} ${positionTitle}投递状态`"
          @change="$emit('status', $event)"
        />
        <label for="job-note">我的备注</label>
        <textarea id="job-note" v-model="note" class="field" rows="4" />
        <button class="button secondary save" @click="$emit('note', note)">保存备注</button>
      </section>
      <section v-else class="tracking unavailable-tracking">
        <div class="section-title"><div><span>04</span><h3>投递跟进</h3></div></div>
        <strong>等待具体岗位公开后再记录投递</strong>
        <p>这条招聘信息没有被删除；系统会继续核查并在获得可验证的岗位名称后拆分成独立岗位。</p>
      </section>
      </template>

    </article>
  </aside>
</template>

<style scoped>
.panel {
  position: sticky;
  top: 80px;
  height: calc(100vh - 96px);
  overflow: auto;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  box-shadow: 0 6px 24px color-mix(in srgb, var(--text-primary) 7%, transparent);
}
.empty {
  display: grid;
  place-content: center;
  height: 100%;
  padding: 40px;
  color: var(--text-muted);
  text-align: center;
}
.detail-skeleton{display:grid;gap:12px;min-height:282px;padding:24px;background:var(--surface)}
.detail-skeleton div,.detail-skeleton i,.detail-skeleton b,.detail-skeleton span:not(.sr-only){display:block;border-radius:6px;background:linear-gradient(100deg,var(--surface-subtle) 24%,color-mix(in srgb,var(--jr-brand-soft) 55%,var(--surface)) 42%,var(--surface-subtle) 64%);background-size:220% 100%;animation:detail-shimmer 1.35s ease-in-out infinite}
.skeleton-kicker{width:92px;height:12px}.skeleton-title{width:min(72%,440px);height:28px}.skeleton-pills{display:flex!important;gap:8px;background:none!important;animation:none!important}.skeleton-pills i{width:86px;height:28px}.skeleton-section{display:grid!important;gap:9px;padding-top:12px;background:none!important;animation:none!important}.skeleton-section b{width:112px;height:15px}.skeleton-section span{height:11px}.skeleton-section span.short{width:62%}.skeleton-actions{display:flex!important;justify-content:flex-end;gap:8px;background:none!important;animation:none!important}.skeleton-actions i{width:112px;height:38px}
@keyframes detail-shimmer{0%{background-position:100% 0}100%{background-position:-100% 0}}
.empty span { color: var(--primary); font-size: 11px; font-weight: 800; letter-spacing: 0; }
.empty h2 { margin: 10px 0 2px; color: var(--text-primary); font-size: 18px; }
.empty p { max-width: 300px; }
.detail-head,
section,
details { padding: 20px; border-bottom: 1px solid var(--border); }
.detail-head { border-top: 4px solid var(--primary); }
.eyebrow { margin: 0; color: var(--primary); font-weight: 800; }
.company-zh{margin:2px 0 0;color:var(--text-muted);font-size:11px}.position-zh{width:fit-content;margin:-4px 0 10px;padding:3px 7px;border-radius:5px;background:var(--primary-soft);color:var(--primary);font-size:11px;font-weight:780}
.detail-head h2 { display: -webkit-box; overflow: hidden; max-height: 4.05em; margin: 4px 0 9px; font-size: 22px; line-height: 1.35; -webkit-box-orient: vertical; -webkit-line-clamp: 3; }
.detail-title-row { display: flex; align-items: flex-start; gap: 16px; }
.detail-title-row h2 { flex: 1; }
.salary { flex: 0 0 auto; margin-top: 7px; color: var(--jr-salary); font-size: var(--font-salary); white-space: nowrap; }
.verified-note { margin: -3px 0 11px; color: var(--text-muted); font-size: 12px; }
.opening-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 11px; border: 1px solid var(--border); border-radius: 7px; background: var(--surface-subtle); }
.opening-row + .opening-row { margin-top: 7px; }
.opening-row strong, .opening-row span { display: block; }
.opening-row span { margin-top: 2px; color: var(--text-muted); font-size: 11px; }
.opening-row a { min-height: 44px; display: inline-flex; flex: 0 0 auto; align-items: center; color: var(--primary); font-weight: 750; text-decoration: none; }
.headline-meta { display: flex; flex-wrap: wrap; gap: 6px; }
.headline-meta span {
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--surface-subtle);
  color: var(--text-secondary);
  font-size: 12px;
}
.headline-meta .location-meta{display:grid;gap:1px}.headline-meta .location-meta small{color:var(--primary);font-size:10px;font-weight:720}
.headline-meta .violet { border-color: color-mix(in srgb, var(--violet) 25%, var(--border)); background: var(--violet-soft); color: var(--violet); }
.headline-meta .orange { border-color: color-mix(in srgb, var(--orange) 25%, var(--border)); background: var(--orange-soft); color: var(--orange); }
.skill-list { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.basic-summary{margin:12px 0 0;padding:10px 12px;border-left:3px solid var(--jr-radar);background:var(--jr-radar-soft);color:var(--text-secondary);font-size:12px;line-height:1.6}
.skill-list span { padding: 3px 7px; border-radius: 5px; background: var(--primary-soft); color: var(--primary); font-size: 11px; font-weight: 700; }
.collection-scope { margin-top: 12px; padding: 12px; border: 1px solid color-mix(in srgb, var(--warning) 28%, var(--border)); border-radius: 8px; background: var(--warning-soft); }
.collection-scope > strong { display: block; color: var(--warning); font-size: 12px; }
.collection-scope > p { margin: 7px 0 0; color: var(--text-muted); font-size: 10px; }
.collection-chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.collection-chips span { max-width: 100%; overflow: hidden; padding: 3px 7px; border-radius: 5px; background: var(--surface); color: var(--text-secondary); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.collection-chips span.more { color: var(--warning); font-weight: 750; }
.detail-head :deep(.actions) { margin-top: 16px; }
.resume-optimize { min-height: 44px; display: flex; align-items: center; justify-content: center; margin-top: 8px; border: 1px solid color-mix(in srgb, var(--violet) 24%, var(--border)); border-radius: 8px; background: var(--violet-soft); color: var(--violet); font-size: 11px; font-weight: 800; text-decoration: none; }
.section-title,
.section-title > div { display: flex; align-items: center; }
.section-title { justify-content: space-between; gap: 12px; margin-bottom: 13px; }
.section-title > div { gap: 8px; }
.section-title span { color: var(--primary); font-size: 11px; font-weight: 850; }
.section-title h3 { margin: 0; font-size: 15px; }
.section-title small { color: var(--text-muted); }
.overview-list { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 20px; margin: 0; padding: 14px 16px; border-radius: 9px; background: var(--surface-subtle); }
.overview-list div { min-width: 0; }
.overview-list dt { color: var(--text-muted); font-size: 11px; }
.overview-list dd { overflow: hidden; margin: 2px 0 0; color: var(--text-primary); font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
.overview-list .salary-value { color: var(--jr-salary); }
.eligibility-verdict { display: grid; gap: 4px; padding: 12px 14px; border-left: 4px solid var(--text-muted); border-radius: 7px; background: var(--surface-subtle); }
.eligibility-verdict strong { font-size: 14px; }
.eligibility-verdict p { margin: 0; color: var(--text-secondary); font-size: 12px; }
.eligibility-verdict small { color: var(--text-muted); font-size: 10px; }
.eligibility-verdict.eligible { border-left-color: var(--success); background: color-mix(in srgb, var(--success) 8%, var(--surface)); }
.eligibility-verdict.eligible strong { color: var(--success); }
.eligibility-verdict.not_eligible { border-left-color: var(--danger); background: color-mix(in srgb, var(--danger) 7%, var(--surface)); }
.eligibility-verdict.not_eligible strong { color: var(--danger); }
.eligibility-verdict.unknown { border-left-color: var(--warning); background: color-mix(in srgb, var(--warning) 7%, var(--surface)); }
.eligibility-verdict.unknown strong { color: var(--warning); }
.cohort-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.cohort-chips span { padding: 3px 8px; border-radius: 5px; background: var(--primary-soft); color: var(--primary); font-size: 11px; font-weight: 720; }
.eligibility-list { margin-top: 10px; }
.eligibility-note { margin: 10px 0 0; color: var(--text-muted); font-size: 10px; line-height: 1.5; }
.verified-label { color: var(--success) !important; font-weight: 750; }
.description-tools{justify-content:flex-end!important;flex-wrap:wrap}.description-tools button{min-height:36px;padding:0 10px;border:1px solid var(--border);border-radius:7px;background:color-mix(in srgb,var(--surface) 84%,transparent);color:var(--primary);font-size:10px;font-weight:780}.translation-note{margin:-5px 0 12px;padding:7px 9px;border-left:3px solid var(--primary);background:var(--primary-soft);color:var(--text-secondary);font-size:10px}
.decision-brief { display: grid; gap: 5px; margin-bottom: 10px; padding: 12px 14px; border-left: 4px solid var(--violet); border-radius: 7px; background: linear-gradient(90deg, var(--violet-soft), color-mix(in srgb, var(--surface) 88%, var(--primary-soft))); }
.decision-brief > span { width: fit-content; padding: 3px 7px; border-radius: 999px; background: var(--surface); color: var(--violet); font-size: 10px; font-weight: 850; }.decision-brief > strong { color: var(--text-primary); font-size: 13px; line-height: 1.55; }.decision-brief > small { color: var(--text-muted); font-size: 9px; }
.score-board { display: grid; grid-template-columns: 1.15fr 1fr 1fr 1fr; border: 1px solid var(--border); border-radius: 7px; }
.score-board > div { padding: 10px; border-right: 1px solid var(--border); }
.score-board > div:last-child { border-right: 0; }
.score-board span { display: block; color: var(--text-muted); font-size: 11px; }
.score-board strong { display: block; margin-top: 3px; color: var(--success); font-size: 15px; }
.score-board .score strong { font-size: 24px; line-height: 1; }
.score-board small { margin-left: 2px; font-size: 11px; }
.not-scored { padding: 14px; border-left: 4px solid var(--warning); background: color-mix(in srgb, var(--warning) 7%, var(--surface)); }
.not-scored p { margin: 5px 0; color: var(--text-secondary); }
.not-scored a { display: inline-flex; min-height: 44px; align-items: center; color: var(--primary); font-weight: 700; }
.vip-locked { display: grid; grid-template-columns: auto 1fr auto; align-items: center; gap: 12px; padding: 14px; border: 1px solid color-mix(in srgb, var(--violet) 30%, var(--border)); border-radius: 9px; background: linear-gradient(135deg, var(--violet-soft), var(--primary-soft)); }
.vip-locked .vip-mark { padding: 7px 8px; border-radius: 7px; background: var(--violet); color: white; font-size: 11px; font-weight: 900; letter-spacing: 0; }
.vip-locked strong { display: block; }
.vip-locked p { margin: 3px 0 0; color: var(--text-secondary); font-size: 12px; }
.vip-locked a { min-height: 44px; display: inline-flex; align-items: center; color: var(--primary); font-size: 12px; font-weight: 750; text-decoration: none; white-space: nowrap; }
.evidence { display: grid; gap: 8px; margin-top: 10px; }
.evidence > div { padding: 10px 12px; border-radius: 6px; background: var(--surface-subtle); }
.evidence h4 { margin: 0 0 4px; font-size: 13px; }
.evidence p { margin: 2px 0; color: var(--text-secondary); font-size: 12px; }
.positive h4 { color: var(--success); }
.negative h4 { color: var(--danger); }
.action-plan { margin-top: 10px; padding: 12px 14px; border: 1px solid color-mix(in srgb, var(--primary) 20%, var(--border)); border-radius: 7px; background: var(--primary-soft); }.action-plan h4 { margin: 0 0 8px; color: var(--primary); font-size: 12px; }.action-plan ol { display: grid; gap: 7px; margin: 0; padding-left: 20px; color: var(--text-primary); font-size: 12px; line-height: 1.55; }.action-plan p { margin: 10px 0 0; padding-top: 8px; border-top: 1px solid color-mix(in srgb, var(--primary) 18%, transparent); color: var(--text-muted); font-size: 10px; line-height: 1.5; }
.probability-boundary{margin:8px 0 0;color:var(--text-muted);font-size:10px}
.career-playbook{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:14px}.career-playbook>section{padding:14px;border:1px solid var(--border);border-radius:9px;background:color-mix(in srgb,var(--surface-subtle) 72%,var(--surface))}.career-playbook>section>span{display:block;margin-bottom:7px;color:var(--violet);font-size:9px;font-weight:900;letter-spacing:0}.career-playbook h4{margin:0 0 7px;font-size:13px}.career-playbook ul,.career-playbook ol{display:grid;gap:5px;margin:0;padding-left:18px;color:var(--text-secondary);font-size:11px;line-height:1.55}.career-playbook small{display:block;margin-top:8px;color:var(--text-muted);font-size:9px;line-height:1.5}.persona-card{border-top:3px solid var(--violet)!important}.knowledge-card{border-top:3px solid var(--primary)!important}.experience-card{border-top:3px solid var(--warning)!important}.project-card{border-top:3px solid var(--orange)!important}.resume-card{grid-column:1/-1;border-top:3px solid var(--primary)!important}.knowledge-row{display:grid;grid-template-columns:90px minmax(0,1fr);gap:8px;padding:6px 0;border-top:1px solid var(--border)}.knowledge-row:first-of-type{border-top:0}.knowledge-row strong{font-size:10px}.knowledge-row p{margin:0;color:var(--text-secondary);font-size:10px;line-height:1.45}.knowledge-row.covered strong{color:var(--success)}.knowledge-row.gap strong{color:var(--danger)}.knowledge-row.verify strong{color:var(--warning)}.project-card>p{margin:0;color:var(--text-secondary);font-size:11px;line-height:1.55}.project-card>div{display:flex;flex-wrap:wrap;gap:5px;margin-top:8px}.project-card b{padding:3px 6px;border-radius:5px;background:var(--orange-soft);color:var(--orange);font-size:9px}.resume-card a{min-height:40px;display:inline-flex;align-items:center;margin-top:10px;color:var(--primary);font-size:11px;font-weight:800;text-decoration:none}
.description-groups { display: grid; gap: 12px; }
.description-group { padding: 13px 15px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface-subtle); }
.description-group h4 { margin: 0 0 8px; color: var(--primary); font-size: 13px; }
.description-group p, .description-group ul { margin: 0; color: var(--text-secondary); line-height: 1.75; }
.description-group ul { display: grid; gap: 6px; padding-left: 19px; }
.description-empty { padding: 14px 16px; border: 1px dashed color-mix(in srgb, var(--warning) 55%, var(--border)); border-radius: 8px; background: var(--warning-soft); }
.description-empty strong { color: var(--text-primary); }
.description-empty p { margin: 4px 0 0; color: var(--text-secondary); font-size: 12px; }
.description-empty a { min-height: 44px; display: inline-flex; align-items: center; color: var(--primary); font-weight: 750; text-decoration: none; }
.tracking { display: grid; gap: 8px; }
.tracking .section-title { margin-bottom: 4px; }
.tracking label { color: var(--text-muted); font-size: 12px; }
.tracking :deep(.status) { width: 100%; max-width: none; }
.save { justify-self: start; }

@media (max-width: 768px) {
  .panel { position: static; height: auto; border-radius: 0; box-shadow: none; }
  .panel > article { padding-bottom: 74px; }
  .detail-head, section, details { padding: 18px 16px; }
  .detail-head :deep(.actions) {
    position: fixed;
    z-index: 45;
    right: 0;
    bottom: calc(58px + env(safe-area-inset-bottom));
    left: 0;
    min-height: 58px;
    margin: 0;
    padding: 7px 12px;
    border-top: 1px solid var(--border);
    background: color-mix(in srgb, var(--surface) 94%, transparent);
    box-shadow: 0 -8px 24px color-mix(in srgb, var(--text-primary) 9%, transparent);
    backdrop-filter: blur(14px);
  }
  .detail-head :deep(.actions > *) { min-height: 44px; }
  .score-board { grid-template-columns: 1fr 1fr; }
  .career-playbook{grid-template-columns:1fr}.resume-card{grid-column:auto}
  .score-board > div:nth-child(2) { border-right: 0; }
  .score-board > div:nth-child(-n + 2) { border-bottom: 1px solid var(--border); }
  .detail-head h2 { max-height: 5.4em; -webkit-line-clamp: 4; }
  .detail-title-row { gap: 8px; }
  .salary { font-size: 15px; }
  .vip-locked { grid-template-columns: auto 1fr; }
  .vip-locked a { grid-column: 2; }
}

/* Launch readability pass. */
.panel{border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}
.detail-head h2{font-size:var(--font-section-title);line-height:1.35}.company{font-size:var(--font-body)}.meta,.data-note,.section-title small{font-size:var(--font-secondary);line-height:1.5}.section-title h3,section>h3,details summary{font-size:var(--font-section-title)}
.description-group{background:var(--surface);box-shadow:none}.description-group h4{font-size:var(--font-card-title)}.description-group p,.description-group li,.description-empty p,.tracking label{font-size:var(--font-body);line-height:1.6}
.score-board strong{font-size:20px}.score-board span,.score-board small,.career-playbook p,.career-playbook li{font-size:14px;line-height:1.6}.tracking textarea,.tracking :deep(select),.save{font-size:15px}
@media(max-width:768px){.detail-head h2{font-size:var(--font-section-title)}.panel{border-radius:0}.detail-head,section,details{padding:16px}.headline-meta span,.skill-list span{font-size:var(--font-caption)}.description-group{padding:11px 12px}.overview-list{padding:12px;gap:8px 14px}}
</style>
