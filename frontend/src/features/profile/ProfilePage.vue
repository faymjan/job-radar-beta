<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, watch } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { ArrowRight, BriefcaseBusiness, CheckCircle2, CircleAlert, FileText, GraduationCap, Languages, MapPin, MessageCircle, ShieldCheck, Sparkles, Target } from 'lucide-vue-next'
import { getProfile, updateProfile } from '../../api/profile'
import type { UserProfile } from '../../types'
import { useUiStore } from '../../stores/ui'
import { isVipSession } from '../../api/client'
import ErrorState from '../../components/ui/ErrorState.vue'
import VipAccessPanel from '../../components/ui/VipAccessPanel.vue'
import { parseProfileLanguages, splitProfileLines, splitProfileList } from './model'

type ProfileForm = {
  graduation_status: 'studying' | 'graduated' | 'unknown'; actual_graduation_date: string; expected_graduation_date: string
  grad_year: string; degree: string; school_ug: string; major_ug: string; school_grad: string; major_grad: string
  experiences: string; languages: string; intent_positions: string; intent_industries: string; intent_cities: string
  salary_floor: string; tech_tolerance: string; excluded_positions: string; career_direction: string; self_intro: string
  accept_sales: boolean; accept_travel: boolean; accept_onsite: boolean; accept_shift: boolean
  communication_preference: '' | '高频沟通' | '适度沟通' | '偏独立'
  work_style_preference: '' | '独立推进' | '团队协作' | '跨部门协调' | '混合'
  value_priorities: Array<'' | '收入' | '成长' | '自由' | '稳定'>
  risk_appetite: '' | '保守' | '平衡' | '进取'
}

const ui = useUiStore()
const isVip = isVipSession()
const queryClient = useQueryClient()
const form = reactive<ProfileForm>({
  graduation_status: 'unknown', actual_graduation_date: '', expected_graduation_date: '',
  grad_year: '', degree: '', school_ug: '', major_ug: '', school_grad: '', major_grad: '', experiences: '', languages: '',
  intent_positions: '', intent_industries: '', intent_cities: '', salary_floor: '', tech_tolerance: 'mid',
  excluded_positions: '', career_direction: '', self_intro: '', accept_sales: false, accept_travel: false,
  accept_onsite: true, accept_shift: false,
  communication_preference: '', work_style_preference: '',
  value_priorities: ['', '', '', ''], risk_appetite: '',
})
const profileQuery = useQuery({ queryKey: ['profile'], queryFn: getProfile, enabled: computed(() => isVip) })
const listText = (items?: string[]) => (items || []).join('，')
const languageText = (items?: Record<string, string>) => Object.entries(items || {}).map(([name, value]) => `${name}：${value}`).join('\n')
const asBool = (value: unknown) => value === true || value === 1
const uiGraduationStatus = (value?: UserProfile['graduation_status']): ProfileForm['graduation_status'] => (
  value === 'CURRENT_STUDENT' ? 'studying' : value === 'GRADUATED' ? 'graduated' : 'unknown'
)

watch(() => profileQuery.data.value?.profile, profile => {
  if (!profile) return
  Object.assign(form, {
    graduation_status: uiGraduationStatus(profile.graduation_status),
    actual_graduation_date: profile.actual_graduation_date || '',
    expected_graduation_date: profile.expected_graduation_date || '',
    grad_year: profile.grad_year ? String(profile.grad_year) : '', degree: profile.degree || '',
    school_ug: profile.school_ug || '', major_ug: profile.major_ug || '', school_grad: profile.school_grad || '',
    major_grad: profile.major_grad || '', experiences: (profile.experiences || []).join('\n'), languages: languageText(profile.languages),
    intent_positions: listText(profile.intent_positions), intent_industries: listText(profile.intent_industries),
    intent_cities: listText(profile.intent_cities), salary_floor: profile.salary_floor ? String(profile.salary_floor) : '',
    tech_tolerance: profile.tech_tolerance || 'mid', excluded_positions: listText(profile.excluded_positions),
    career_direction: profile.career_direction || '', self_intro: profile.self_intro || '',
    accept_sales: asBool(profile.accept_sales), accept_travel: asBool(profile.accept_travel),
    accept_onsite: asBool(profile.accept_onsite), accept_shift: asBool(profile.accept_shift),
    communication_preference: profile.communication_preference || '',
    work_style_preference: profile.work_style_preference || '',
    value_priorities: profile.value_priorities?.length === 4 ? [...profile.value_priorities] : ['', '', '', ''],
    risk_appetite: profile.risk_appetite || '',
  })
}, { immediate: true })

const selectedValuePriorities = () => form.value_priorities.filter(Boolean) as Array<'收入' | '成长' | '自由' | '稳定'>
const payload = (): UserProfile => ({
  graduation_status: form.graduation_status === 'studying' ? 'CURRENT_STUDENT' : form.graduation_status === 'graduated' ? 'GRADUATED' : 'UNKNOWN',
  actual_graduation_date: form.graduation_status === 'graduated' ? form.actual_graduation_date || null : null,
  expected_graduation_date: form.graduation_status === 'studying' || form.graduation_status === 'graduated' ? form.expected_graduation_date || null : null,
  degree: form.degree.trim(), school_ug: form.school_ug.trim(),
  major_ug: form.major_ug.trim(), school_grad: form.school_grad.trim(), major_grad: form.major_grad.trim(),
  experiences: splitProfileLines(form.experiences), languages: parseProfileLanguages(form.languages), intent_positions: splitProfileList(form.intent_positions),
  intent_industries: splitProfileList(form.intent_industries), intent_cities: splitProfileList(form.intent_cities),
  salary_floor: form.salary_floor ? Number(form.salary_floor) : 0, tech_tolerance: form.tech_tolerance,
  accept_sales: form.accept_sales ? 1 : 0, accept_travel: form.accept_travel ? 1 : 0,
  accept_onsite: form.accept_onsite ? 1 : 0, accept_shift: form.accept_shift ? 1 : 0,
  excluded_positions: splitProfileList(form.excluded_positions), career_direction: form.career_direction.trim(), self_intro: form.self_intro.trim(),
  communication_preference: form.communication_preference || null,
  work_style_preference: form.work_style_preference || null,
  value_priorities: selectedValuePriorities().length ? selectedValuePriorities() : null,
  risk_appetite: form.risk_appetite || null,
})
const validateGraduation = () => {
  if (form.graduation_status === 'graduated' && !form.actual_graduation_date) return '请选择实际毕业日期'
  if (form.graduation_status === 'studying' && !form.expected_graduation_date) return '请选择预计毕业日期'
  return ''
}
const validatePreferences = () => {
  const priorities = selectedValuePriorities()
  if (priorities.length && priorities.length !== 4) return '请完整设置收入、成长、自由、稳定的四项排序'
  if (new Set(priorities).size !== priorities.length) return '价值优先级不能重复'
  return ''
}
const saveMutation = useMutation({
  mutationFn: () => {
    const message = validateGraduation() || validatePreferences()
    if (message) throw new Error(message)
    return updateProfile(payload())
  },
  onSuccess: data => {
    queryClient.setQueryData(['profile'], data)
    queryClient.invalidateQueries({ queryKey: ['recommendations'] })
    queryClient.invalidateQueries({ queryKey: ['jobs'] })
    ui.toast(['queued', 'running'].includes(data.analysisStatus.status) ? '资料已保存，岗位匹配正在后台更新' : '资料已保存')
  },
  onError: error => ui.toast(error instanceof Error && error.message ? error.message : '画像保存失败，请检查后重试'),
})

const cohortYear = computed(() => {
  const effective = form.actual_graduation_date || form.expected_graduation_date
  return effective ? effective.slice(0, 4) : form.grad_year
})
const expectedGraduationMonth = computed({
  get: () => form.expected_graduation_date.slice(0, 7),
  set: value => {
    const preservedDay = form.expected_graduation_date.slice(7) || '-01'
    form.expected_graduation_date = value ? `${value}${preservedDay}` : ''
  },
})
const graduationSummary = computed(() => {
  if (form.graduation_status === 'graduated' && form.actual_graduation_date) return `实际于 ${form.actual_graduation_date} 毕业，当前按 ${cohortYear.value} 届匹配`
  if (form.graduation_status === 'studying' && expectedGraduationMonth.value) return `预计 ${expectedGraduationMonth.value.replace('-', ' 年 ')} 月毕业，当前按 ${cohortYear.value} 届匹配`
  return '暂未填写毕业日期，相关资格匹配保持未知'
})
const requiredFacts = computed(() => [cohortYear.value, form.degree, form.school_ug, form.major_ug, form.school_grad, form.major_grad,
  form.experiences, form.languages, form.intent_positions, form.intent_industries, form.intent_cities, form.career_direction, form.self_intro])
const completed = computed(() => requiredFacts.value.filter(Boolean).length)
const completion = computed(() => Math.round(completed.value / requiredFacts.value.length * 100))
const profile = computed(() => profileQuery.data.value?.profile)
const insights = computed(() => profileQuery.data.value?.insights)
const displayedCompletion = computed(() => insights.value?.completion ?? completion.value)
const readinessLabel = computed(() => ({ ready: '已可开始推荐', improvable: '已可开始推荐，补充届别或目标可提升精度', exploring: '可先进行低置信度探索', insufficient: '补充学校和专业后可开始推荐' }[insights.value?.readiness || 'insufficient']))
const updatedAt = computed(() => profile.value?.updated_at ? profile.value.updated_at.replace('T', ' ').slice(0, 16) : '尚未保存')
const analysisStatus = computed(() => profileQuery.data.value?.analysisStatus)
let analysisTimer: number | undefined
watch(() => analysisStatus.value?.status, status => {
  if (analysisTimer) window.clearTimeout(analysisTimer)
  if (status === 'queued' || status === 'running') {
    analysisTimer = window.setTimeout(() => profileQuery.refetch(), 1000)
  } else if (status === 'completed') {
    queryClient.invalidateQueries({ queryKey: ['recommendations'] })
    queryClient.invalidateQueries({ queryKey: ['jobs'] })
  }
}, { immediate: true })
onBeforeUnmount(() => { if (analysisTimer) window.clearTimeout(analysisTimer) })
const focusField = (field: string) => {
  const element = document.querySelector<HTMLElement>(`[data-profile-field="${field}"]`)
  element?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  window.setTimeout(() => element?.focus(), 260)
}
const valueOptions = ['收入', '成长', '自由', '稳定'] as const
const valueOptionDisabled = (value: string, index: number) => !!value && form.value_priorities.some((item, itemIndex) => itemIndex !== index && item === value)
</script>

<template>
  <div class="profile-page">
    <h1 class="sr-only">我的求职画像</h1>

    <VipAccessPanel v-if="!isVip" class="profile-vip-gate" />
    <ErrorState v-else-if="profileQuery.isError.value" :error="profileQuery.error.value" @retry="profileQuery.refetch()" />
    <div v-else class="profile-layout">
      <aside class="profile-summary">
        <div class="completion-head"><span>AI 对你的了解程度</span><strong>{{ displayedCompletion }}%</strong></div>
        <div class="progress" aria-label="AI 对你的了解程度"><i :style="{ width: `${displayedCompletion}%` }" /></div>
        <div :class="['readiness', insights?.readiness || 'insufficient']"><i />{{ readinessLabel }}</div>
        <p>{{ insights?.headline || '继续补充经历与目标，系统会形成你的求职决策画像。' }}</p>
        <RouterLink class="summary-recommend" to="/jobs-next/recommendations"><MessageCircle :size="16" />{{ isVip ? '用 AI 对话调整画像' : '了解 VIP 智能分析' }}</RouterLink>
        <RouterLink v-if="isVip" class="summary-resume" to="/jobs-next/resumes"><FileText :size="16" />管理简历与岗位定制</RouterLink>
        <dl>
          <div><dt><GraduationCap :size="16" />当前身份</dt><dd>{{ form.degree || '学历待补充' }}<template v-if="cohortYear"> · {{ cohortYear }}届</template></dd></div>
          <div><dt><Target :size="16" />核心方向</dt><dd>{{ form.career_direction || '职业方向待补充' }}</dd></div>
          <div><dt><MapPin :size="16" />意向地点</dt><dd>{{ form.intent_cities || '地点待补充' }}</dd></div>
          <div><dt><Languages :size="16" />语言能力</dt><dd>{{ form.languages || '语言能力待补充' }}</dd></div>
        </dl>
        <div class="privacy"><ShieldCheck :size="18" /><span><strong>仅当前账号可见</strong><small>{{ isVip ? '保存后只重评你自己的推荐' : '画像数据不会跨账号共享' }}</small></span></div>
        <small class="updated">最近保存：{{ updatedAt }}</small>
      </aside>

      <section class="profile-main" aria-label="求职画像编辑与分析">
        <section v-if="analysisStatus && analysisStatus.status !== 'idle'" class="analysis-status" :class="analysisStatus.status" aria-live="polite">
          <div><Sparkles :size="18" /><span><strong>{{ analysisStatus.status === 'failed' ? '后台分析未完成' : analysisStatus.status === 'completed' ? '岗位匹配已更新' : '资料已保存，正在后台更新岗位匹配' }}</strong><small>基础资料已经保存，分析不会阻塞页面操作</small></span></div>
          <ol><li v-for="step in analysisStatus.steps" :key="step.key" :class="step.status"><CheckCircle2 :size="15" />{{ step.label }}</li></ol>
        </section>
        <section v-if="insights && isVip" class="intelligence-card" aria-labelledby="profile-diagnosis-title">
          <header class="intelligence-head">
            <div><span><Sparkles :size="17" /></span><div><h2 id="profile-diagnosis-title">系统如何理解你</h2><p>基于当前账号已确认的信息生成，可追溯、可修改</p></div></div>
            <small>可解释画像分析</small>
          </header>
          <div class="persona-line"><strong>{{ insights.headline }}</strong><span>{{ insights.targetSummary }}</span></div>
          <div class="dimension-grid" aria-label="画像各维度完整度">
            <div><span>身份资格</span><strong>{{ insights.sections.identity }}</strong><i><b :style="{ width: `${insights.sections.identity}%` }" /></i></div>
            <div><span>目标清晰度</span><strong>{{ insights.sections.target }}</strong><i><b :style="{ width: `${insights.sections.target}%` }" /></i></div>
            <div><span>能力证据</span><strong>{{ insights.sections.evidence }}</strong><i><b :style="{ width: `${insights.sections.evidence}%` }" /></i></div>
            <div><span>偏好边界</span><strong>{{ insights.sections.boundaries }}</strong><i><b :style="{ width: `${insights.sections.boundaries}%` }" /></i></div>
          </div>
          <div class="diagnosis-grid">
            <section class="strength-panel">
              <h3>系统已确认的优势</h3>
              <article v-for="item in insights.strengths" :key="item.title"><CheckCircle2 :size="16" /><div><strong>{{ item.title }}</strong><p>{{ item.evidence }}</p></div></article>
            </section>
            <section class="gap-panel">
              <h3>最值得补充的信息</h3>
              <button v-for="item in insights.blindSpots.slice(0, 4)" :key="`${item.field}-${item.title}`" type="button" @click="focusField(item.field)">
                <CircleAlert :size="16" /><span><strong>{{ item.title }}</strong><small>{{ item.impact }}</small></span><ArrowRight :size="15" />
              </button>
              <p v-if="!insights.blindSpots.length" class="no-gaps"><CheckCircle2 :size="16" />没有阻断推荐的关键缺口，可通过投递反馈继续校准。</p>
            </section>
          </div>
          <div v-if="!insights.recommendationPreview.locked" class="vip-preview">
            <span>当前画像产出</span><strong>{{ insights.recommendationPreview.shortlistCount }} 个具体岗位</strong><em>{{ insights.recommendationPreview.priorityCount }} 个优先投递 · {{ insights.recommendationPreview.worthCount }} 个值得尝试</em>
            <RouterLink to="/jobs-next/recommendations">查看决策清单 <ArrowRight :size="15" /></RouterLink>
          </div>
        </section>

        <section v-else-if="insights" class="profile-upgrade" aria-labelledby="profile-upgrade-title">
          <div class="upgrade-icon"><Sparkles :size="21" /></div>
          <div>
            <span>VIP 智能画像</span>
            <h2 id="profile-upgrade-title">从“填过什么”升级到“你最适合投什么”</h2>
            <p>普通版可完整保存求职信息。VIP 会把学历、经历证据、求职目标和边界条件拆成四个维度，找出优势、风险和最值得补充的信息。</p>
          </div>
          <RouterLink class="button secondary" to="/jobs-next/recommendations">查看版本差异 <ArrowRight :size="16" /></RouterLink>
        </section>

        <form class="profile-form" @submit.prevent="saveMutation.mutate()">
        <section>
          <header><span>01</span><div><h2>教育背景</h2><p>用于判断届别、学历和专业门槛</p></div><CheckCircle2 :size="20" /></header>
          <div class="form-grid">
            <label>当前毕业状态<select v-model="form.graduation_status" data-profile-field="graduation_status" class="field"><option value="unknown">暂未填写</option><option value="studying">目前在读</option><option value="graduated">已经毕业</option></select></label>
            <label v-if="form.graduation_status === 'graduated'">实际毕业日期<input v-model="form.actual_graduation_date" data-profile-field="actual_graduation_date" class="field" type="date"></label>
            <label v-if="form.graduation_status === 'studying'">预计毕业月份<input v-model="expectedGraduationMonth" data-profile-field="expected_graduation_date" class="field" type="month"></label>
            <label v-if="form.graduation_status === 'graduated'">原预计毕业日期（可选）<input v-model="form.expected_graduation_date" class="field" type="date"></label>
            <div class="cohort-result"><GraduationCap :size="18" /><span><strong>{{ cohortYear ? `${cohortYear} 届` : '届别未知' }}</strong><small>{{ graduationSummary }}</small></span></div>
            <label>最高学历<select v-model="form.degree" class="field"><option value="">请选择</option><option>本科</option><option>硕士</option><option>博士</option></select></label>
            <label>本科院校<input v-model="form.school_ug" class="field" placeholder="学校名称"></label>
            <label>本科专业<input v-model="form.major_ug" class="field" placeholder="专业名称"></label>
            <label>研究生院校<input v-model="form.school_grad" class="field" placeholder="学校名称"></label>
            <label>研究生专业<input v-model="form.major_grad" class="field" placeholder="专业名称"></label>
          </div>
        </section>

        <section>
          <header><span>02</span><div><h2>能力与经历</h2><p>一条一行，系统会与职位要求逐项对照</p></div><BriefcaseBusiness :size="20" /></header>
          <div class="form-grid single">
            <label>项目 / 实习经历<textarea v-model="form.experiences" data-profile-field="experiences" class="field" rows="5" placeholder="每行一条：做了什么、你的贡献、产生什么结果" /></label>
            <label>语言能力<textarea v-model="form.languages" data-profile-field="languages" class="field" rows="3" placeholder="英语：雅思6.0" /></label>
          </div>
        </section>

        <section>
          <header><span>03</span><div><h2>求职目标</h2><p>这些条件直接影响推荐排序</p></div><Target :size="20" /></header>
          <div class="form-grid">
            <label class="span-2">意向岗位<input v-model="form.intent_positions" data-profile-field="intent_positions" class="field" placeholder="建议聚焦 1–3 个：AI产品经理，海外产品经理"></label>
            <label class="span-2">职业方向<input v-model="form.career_direction" data-profile-field="career_direction" class="field" placeholder="用一句话概括长期方向"></label>
            <label>意向行业<input v-model="form.intent_industries" class="field" placeholder="人工智能，互联网"></label>
            <label>意向城市<input v-model="form.intent_cities" data-profile-field="intent_cities" class="field" placeholder="上海，深圳，海外"></label>
            <label>月薪底线（元）<input v-model="form.salary_floor" class="field" type="number" placeholder="未设置"></label>
            <label>技术岗接受度<select v-model="form.tech_tolerance" class="field"><option value="low">偏低</option><option value="mid">中等</option><option value="high">较高</option></select></label>
            <label class="span-2">排除岗位<input v-model="form.excluded_positions" data-profile-field="excluded_positions" class="field" placeholder="纯销售，电话客服"></label>
          </div>
        </section>

        <section>
          <header><span>04</span><div><h2>工作偏好与自我介绍</h2><p>边界条件会进入风险判断，不会向其他用户展示</p></div><ShieldCheck :size="20" /></header>
          <div class="structured-preferences">
            <label>沟通偏好<select v-model="form.communication_preference" data-profile-field="communication_preference" class="field"><option value="">暂不设置</option><option>高频沟通</option><option>适度沟通</option><option>偏独立</option></select></label>
            <label>工作方式<select v-model="form.work_style_preference" data-profile-field="work_style_preference" class="field"><option value="">暂不设置</option><option>独立推进</option><option>团队协作</option><option>跨部门协调</option><option>混合</option></select></label>
            <label>风险偏好<select v-model="form.risk_appetite" data-profile-field="risk_appetite" class="field"><option value="">暂不设置</option><option>保守</option><option>平衡</option><option>进取</option></select></label>
            <fieldset class="value-priorities" data-profile-field="value_priorities">
              <legend>价值优先级</legend>
              <label v-for="index in 4" :key="index"><span>{{ index }}</span><select v-model="form.value_priorities[index - 1]" class="field"><option value="">请选择</option><option v-for="value in valueOptions" :key="value" :disabled="valueOptionDisabled(value, index - 1)">{{ value }}</option></select></label>
            </fieldset>
          </div>
          <div class="preference-grid">
            <label><input v-model="form.accept_travel" type="checkbox"><span>接受出差</span></label>
            <label><input v-model="form.accept_onsite" type="checkbox"><span>接受现场办公</span></label>
            <label><input v-model="form.accept_sales" type="checkbox"><span>接受销售类岗位</span></label>
            <label><input v-model="form.accept_shift" type="checkbox"><span>接受轮班</span></label>
          </div>
          <label class="intro-label">自我介绍<textarea v-model="form.self_intro" data-profile-field="self_intro" class="field" rows="6" placeholder="用 3–5 句串联学业背景、核心经历、优势证据和求职方向" /></label>
        </section>

        <footer class="save-bar"><div><strong>先保存资料，再后台更新匹配</strong><span>分析失败不会丢失基础资料</span></div><button class="button" type="submit" :disabled="saveMutation.isPending.value">{{ saveMutation.isPending.value ? '保存中…' : '保存画像' }}</button></footer>
        </form>
      </section>
    </div>
  </div>
</template>

<style scoped>
.profile-page{width:min(1280px,100%);margin:auto;padding:12px 24px 54px}.profile-layout{display:grid;grid-template-columns:280px minmax(0,1fr);gap:18px;align-items:start}.profile-main{min-width:0;display:grid;gap:16px}.profile-summary{position:sticky;top:84px;padding:20px;background:var(--surface);border:1px solid var(--border);border-radius:12px;box-shadow:0 6px 22px color-mix(in srgb,var(--text-primary) 5%,transparent)}.completion-head{display:flex;align-items:end;justify-content:space-between}.completion-head span{color:var(--text-secondary);font-weight:750}.completion-head strong{color:var(--primary);font-size:27px}.progress{height:8px;margin:10px 0 8px;overflow:hidden;border-radius:99px;background:var(--surface-subtle)}.progress i{height:100%;display:block;border-radius:inherit;background:linear-gradient(90deg,var(--teal),var(--primary))}.readiness{width:fit-content;display:flex;align-items:center;gap:5px;margin-bottom:10px;padding:3px 7px;border-radius:999px;background:var(--warning-soft);color:var(--warning);font-size:10px;font-weight:800}.readiness i{width:6px;height:6px;border-radius:50%;background:currentColor}.readiness.ready{background:var(--success-soft);color:var(--success)}.readiness.insufficient{background:var(--danger-soft);color:var(--danger)}.profile-summary>p{margin:0 0 12px;color:var(--text-secondary);font-size:12px;font-weight:650;line-height:1.55}.summary-recommend{min-height:44px;display:flex;align-items:center;justify-content:center;gap:7px;margin-bottom:10px;border-radius:8px;background:var(--primary-soft);color:var(--primary);font-size:12px;font-weight:800}.summary-resume{min-height:44px;display:flex;align-items:center;justify-content:center;gap:7px;margin:-3px 0 10px;border:1px solid color-mix(in srgb,var(--violet) 24%,var(--border));border-radius:8px;background:var(--violet-soft);color:var(--violet);font-size:11px;font-weight:800;text-decoration:none}.profile-summary dl{display:grid;gap:0;margin:0}.profile-summary dl div{padding:13px 0;border-top:1px solid var(--border)}.profile-summary dt{display:flex;align-items:center;gap:7px;color:var(--text-muted);font-size:11px}.profile-summary dd{margin:5px 0 0;color:var(--text-primary);font-size:13px;font-weight:650;line-height:1.5}.privacy{display:flex;gap:9px;margin-top:14px;padding:12px;border-radius:8px;background:var(--primary-soft);color:var(--primary)}.privacy span{display:grid}.privacy small{color:var(--text-secondary);font-size:10px}.updated{display:block;margin-top:12px;color:var(--text-muted)}
.intelligence-card{overflow:hidden;padding:20px 22px;background:linear-gradient(135deg,color-mix(in srgb,var(--primary-soft) 48%,var(--surface)),var(--surface) 52%);border:1px solid color-mix(in srgb,var(--primary) 18%,var(--border));border-radius:12px;box-shadow:0 6px 22px color-mix(in srgb,var(--text-primary) 5%,transparent)}.intelligence-card>.intelligence-head{display:flex;align-items:center;justify-content:space-between;gap:16px;margin:0 0 16px}.intelligence-head>div{display:flex;align-items:center;gap:10px}.intelligence-head>div>span{width:34px;height:34px;display:grid;place-items:center;border-radius:9px;background:var(--primary);color:white}.intelligence-head h2{margin:0;font-size:17px}.intelligence-head p{margin:2px 0 0;color:var(--text-muted);font-size:11px}.intelligence-head>small{padding:4px 8px;border-radius:999px;background:var(--surface);color:var(--primary);font-size:10px;font-weight:800}.persona-line{display:flex;align-items:baseline;gap:10px;margin-bottom:14px}.persona-line strong{font-size:18px}.persona-line span{overflow:hidden;color:var(--text-muted);font-size:11px;text-overflow:ellipsis;white-space:nowrap}.dimension-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:16px}.dimension-grid>div{display:grid;grid-template-columns:1fr auto;gap:3px 8px;padding:10px;border:1px solid color-mix(in srgb,var(--border) 75%,transparent);border-radius:8px;background:color-mix(in srgb,var(--surface) 85%,transparent)}.dimension-grid span{color:var(--text-muted);font-size:10px}.dimension-grid strong{color:var(--primary);font-size:13px}.dimension-grid i{grid-column:1/-1;height:4px;overflow:hidden;border-radius:9px;background:var(--surface-subtle)}.dimension-grid b{height:100%;display:block;border-radius:inherit;background:var(--primary)}.diagnosis-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.diagnosis-grid>section{padding:14px;border:1px solid var(--border);border-radius:9px;background:var(--surface)}.diagnosis-grid h3{margin:0 0 10px;font-size:12px}.strength-panel article{display:flex;gap:8px}.strength-panel article+article{margin-top:10px}.strength-panel svg{flex:0 0 auto;margin-top:2px;color:var(--success)}.strength-panel strong{display:block;font-size:11px}.strength-panel p{margin:2px 0 0;color:var(--text-muted);font-size:10px;line-height:1.45}.gap-panel button{width:100%;min-height:44px;display:grid;grid-template-columns:18px minmax(0,1fr) 16px;gap:7px;align-items:center;padding:7px 4px;border:0;border-top:1px solid var(--border);background:transparent;color:var(--text-secondary);text-align:left}.gap-panel button:first-of-type{border-top:0}.gap-panel button>svg:first-child{color:var(--warning)}.gap-panel button span{display:grid}.gap-panel button strong{font-size:11px}.gap-panel button small{margin-top:2px;color:var(--text-muted);font-size:9px;line-height:1.4}.no-gaps{display:flex;gap:7px;margin:0;color:var(--success);font-size:11px}.vip-preview{display:grid;grid-template-columns:auto auto 1fr auto;gap:9px;align-items:center;margin-top:12px;padding:10px 12px;border-radius:8px;background:var(--violet-soft)}.vip-preview span{color:var(--violet);font-size:10px;font-weight:850}.vip-preview strong{font-size:13px}.vip-preview em{color:var(--text-muted);font-size:10px;font-style:normal}.vip-preview a{min-height:44px;display:flex;align-items:center;gap:4px;color:var(--primary);font-size:11px;font-weight:800}
.profile-form{overflow:hidden;background:var(--surface);border:1px solid var(--border);border-radius:12px;box-shadow:0 6px 22px color-mix(in srgb,var(--text-primary) 5%,transparent)}.profile-form>section{padding:24px 26px}.profile-form>section+section{border-top:1px solid var(--border)}.profile-form section>header{display:grid;grid-template-columns:34px minmax(0,1fr) 22px;gap:10px;align-items:start;margin-bottom:20px}.profile-form section>header>span{width:30px;height:30px;display:grid;place-items:center;border-radius:8px;background:var(--primary-soft);color:var(--primary);font-size:11px;font-weight:850}.profile-form section>header h2{margin:0;font-size:19px}.profile-form section>header p{margin:2px 0 0;color:var(--text-muted);font-size:12px}.profile-form section>header>svg{color:var(--primary)}.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.form-grid.single{grid-template-columns:1fr}.span-2{grid-column:1/-1}label{display:grid;gap:6px;color:var(--text-secondary);font-size:12px;font-weight:700}.field{background:var(--surface-subtle);border-color:color-mix(in srgb,var(--border) 80%,var(--surface))}.field:focus{background:var(--surface)}textarea.field{resize:vertical;line-height:1.65}.preference-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:18px}.preference-grid label{min-height:48px;display:flex;align-items:center;gap:8px;padding:8px 11px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle)}.preference-grid input{width:18px;height:18px;accent-color:var(--primary)}.intro-label{margin-top:4px}.save-bar{position:sticky;z-index:4;bottom:0;display:flex;align-items:center;justify-content:space-between;gap:20px;padding:14px 26px;border-top:1px solid var(--border);background:color-mix(in srgb,var(--surface) 94%,transparent);backdrop-filter:blur(8px)}.save-bar>div{display:grid}.save-bar span{color:var(--text-muted);font-size:11px}.save-bar .button{min-width:220px}
.structured-preferences{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin-bottom:16px}.value-priorities{grid-column:1/-1;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin:0;padding:12px;border:1px solid var(--border);border-radius:8px}.value-priorities legend{padding:0 5px;color:var(--text-secondary);font-size:12px;font-weight:750}.value-priorities label{display:grid;grid-template-columns:22px minmax(0,1fr);align-items:center;gap:6px}.value-priorities label>span{width:22px;height:22px;display:grid;place-items:center;border-radius:50%;background:var(--primary-soft);color:var(--primary);font-size:10px}.value-priorities .field{min-width:0}
.cohort-result{min-height:64px;display:flex;align-items:center;gap:9px;padding:10px 12px;border:1px solid color-mix(in srgb,var(--primary) 22%,var(--border));border-radius:8px;background:var(--primary-soft);color:var(--primary)}.cohort-result span{display:grid}.cohort-result small{margin-top:2px;color:var(--text-secondary);font-size:10px;line-height:1.4}.analysis-status{display:flex;align-items:center;justify-content:space-between;gap:18px;padding:13px 16px;border:1px solid color-mix(in srgb,var(--primary) 22%,var(--border));border-radius:8px;background:var(--primary-soft)}.analysis-status>div{display:flex;align-items:center;gap:9px}.analysis-status span{display:grid}.analysis-status small{color:var(--text-secondary);font-size:10px}.analysis-status ol{display:flex;gap:8px;margin:0;padding:0;list-style:none}.analysis-status li{display:flex;align-items:center;gap:4px;color:var(--text-muted);font-size:10px}.analysis-status li.completed{color:var(--success)}.analysis-status li.running{color:var(--primary)}.analysis-status.failed{border-color:color-mix(in srgb,var(--danger) 24%,var(--border));background:var(--danger-soft)}
.profile-form>section:nth-of-type(2) header>span{background:var(--violet-soft);color:var(--violet)}.profile-form>section:nth-of-type(2) header>svg{color:var(--violet)}.profile-form>section:nth-of-type(3) header>span{background:var(--orange-soft);color:var(--orange)}.profile-form>section:nth-of-type(3) header>svg{color:var(--orange)}.profile-form>section:nth-of-type(4) header>span{background:var(--teal-soft);color:var(--teal)}.profile-form>section:nth-of-type(4) header>svg{color:var(--teal)}
@media(max-width:900px){.profile-layout{grid-template-columns:1fr}.profile-summary{position:static}.preference-grid{grid-template-columns:repeat(2,1fr)}.structured-preferences{grid-template-columns:1fr 1fr}.value-priorities{grid-template-columns:1fr 1fr}.dimension-grid{grid-template-columns:repeat(2,1fr)}}
@media(max-width:600px){.profile-page{padding:10px 12px 98px}.intelligence-card{padding:16px}.intelligence-card>.intelligence-head{align-items:flex-start}.intelligence-head>small{display:none}.persona-line{display:grid;gap:3px}.persona-line span{white-space:normal}.dimension-grid{grid-template-columns:1fr 1fr}.diagnosis-grid{grid-template-columns:1fr}.vip-preview{grid-template-columns:1fr auto}.vip-preview em{grid-column:1/-1;grid-row:2}.vip-preview a{grid-column:2;grid-row:1}.analysis-status{align-items:flex-start;flex-direction:column}.analysis-status ol{width:100%;flex-direction:column}.profile-form>section{padding:20px 16px}.form-grid,.structured-preferences{grid-template-columns:1fr}.value-priorities{grid-template-columns:1fr 1fr}.span-2{grid-column:auto}.save-bar{padding:12px 16px;align-items:stretch;flex-direction:column}.save-bar .button{width:100%;min-width:0}.preference-grid{grid-template-columns:1fr 1fr}}
.profile-upgrade{display:grid;grid-template-columns:44px minmax(0,1fr) auto;gap:15px;align-items:center;padding:22px 24px;border:1px solid color-mix(in srgb,var(--violet) 24%,var(--border));border-radius:var(--radius-lg);background:linear-gradient(120deg,var(--violet-soft),color-mix(in srgb,var(--surface) 92%,var(--primary-soft)));box-shadow:var(--shadow-sm)}
.upgrade-icon{width:44px;height:44px;display:grid;place-items:center;border-radius:12px;background:var(--violet);color:#fff}
.profile-upgrade span{color:var(--violet);font-size:10px;font-weight:850;letter-spacing:.08em}.profile-upgrade h2{margin:2px 0 4px;font-size:17px}.profile-upgrade p{max-width:760px;margin:0;color:var(--text-secondary);font-size:11px;line-height:1.6}.profile-upgrade .button{white-space:nowrap}
@media(max-width:900px){.profile-upgrade{grid-template-columns:44px minmax(0,1fr)}.profile-upgrade .button{grid-column:1/-1}}

/* Launch readability pass. */
.profile-summary,.intelligence-card,.profile-form,.profile-upgrade{border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}
.intelligence-card,.profile-upgrade{background:var(--surface)}
.completion-head span,.profile-summary>p,.profile-summary dt,.profile-summary dd,.summary-recommend,.summary-resume,label{font-size:15px}.privacy small,.updated{font-size:13px}
.readiness,.intelligence-head>small{font-size:13px}.intelligence-head h2,.profile-form section>header h2,.profile-upgrade h2{font-size:20px}.intelligence-head p,.profile-form section>header p,.profile-upgrade p{font-size:14px;line-height:1.6}.persona-line strong{font-size:18px}.persona-line span{font-size:14px}
.dimension-grid span,.dimension-grid strong{font-size:14px}.dimension-grid>div{padding:13px;background:var(--surface-subtle)}.diagnosis-grid h3,.strength-panel strong,.gap-panel button strong{font-size:16px}.strength-panel p,.gap-panel button small,.no-gaps,.vip-preview span,.vip-preview em,.vip-preview a{font-size:13px;line-height:1.55}
.value-priorities legend,.analysis-status small,.analysis-status li,.cohort-result small,.save-bar span{font-size:13px}.preference-grid label{font-size:15px}.save-bar{background:var(--surface)}
@media(max-width:600px){.profile-page{padding-inline:12px}.profile-summary,.intelligence-card,.profile-form{border-radius:8px}.profile-form section>header h2{font-size:19px}}
</style>
