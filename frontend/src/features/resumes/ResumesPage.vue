<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { Archive, Check, CopyPlus, Download, FileText, LayoutList, LayoutTemplate, Plus, Printer, Search, ShieldCheck, Sparkles, Star, UploadCloud, X } from 'lucide-vue-next'
import { analyzeResume, cancelResumeProfileExtraction, confirmResumeProfile, createResumeVariant, extractResumeProfile, fileToBase64, getResume, getResumes, getResumeTemplates, updateResume, uploadResume } from '../../api/resumes'
import { getJob, getJobs } from '../../api/jobs'
import { isVipSession } from '../../api/client'
import type { ResumeAsset, ResumeProfileExtraction, ResumeProfileExtractionItem } from '../../types'
import { useUiStore } from '../../stores/ui'
import VipAccessPanel from '../../components/ui/VipAccessPanel.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import { downloadResumeDocument, printResumeDocument } from './export'

const route = useRoute()
const ui = useUiStore()
const queryClient = useQueryClient()
const isVip = isVipSession()
const selectedId = ref('')
const uploadOpen = ref(false)
const file = ref<File | null>(null)
const uploadName = ref('')
const contentText = ref('')
const templateId = ref('classic')
const targetJobId = ref(String(route.query.jobId || ''))
const targetSearch = ref('')
const targetQueryKeyword = ref('')
const targetPickerOpen = ref(false)
const analysisView = ref<'diagnosis' | 'evidence' | 'growth'>('diagnosis')
const extraction = ref<ResumeProfileExtraction | null>(null)
const extractionSelected = ref<Record<string, boolean>>({})
const extractionValues = ref<Record<string, string>>({})
let targetSearchTimer: ReturnType<typeof setTimeout> | undefined

const resumesQuery = useQuery({ queryKey: ['resumes'], queryFn: getResumes, enabled: isVip })
const templatesQuery = useQuery({ queryKey: ['resume-templates'], queryFn: getResumeTemplates, enabled: isVip })
const detailQuery = useQuery({
  queryKey: computed(() => ['resume', selectedId.value]),
  queryFn: () => getResume(selectedId.value),
  enabled: computed(() => isVip && !!selectedId.value),
})
const jobQuery = useQuery({
  queryKey: computed(() => ['job', targetJobId.value]),
  queryFn: ({ signal }) => getJob(targetJobId.value, signal),
  enabled: computed(() => isVip && !!targetJobId.value),
})
watch(targetSearch, value => {
  if (targetSearchTimer) clearTimeout(targetSearchTimer)
  targetSearchTimer = setTimeout(() => { targetQueryKeyword.value = value.trim() }, 350)
})
const targetSearchQuery = useQuery({
  queryKey: computed(() => ['resume-target-jobs', targetQueryKeyword.value]),
  queryFn: ({ signal }) => getJobs({
    keyword: targetQueryKeyword.value,
    sort: 'quality',
    page: 1,
    pageSize: 8,
  }, signal),
  enabled: computed(() => isVip && targetPickerOpen.value && targetQueryKeyword.value.length >= 2),
  placeholderData: previous => previous,
})

watch(() => resumesQuery.data.value?.items, items => {
  if (!items?.length) { selectedId.value = ''; return }
  if (!items.some(item => item.resume_id === selectedId.value)) selectedId.value = items[0].resume_id
}, { immediate: true })
watch(() => detailQuery.data.value?.resume, resume => {
  if (!resume) return
  contentText.value = resume.content_text || ''
  templateId.value = resume.selected_template_id || 'classic'
}, { immediate: true })
watch(selectedId, () => {
  extraction.value = null
  extractionSelected.value = {}
  extractionValues.value = {}
})
watch(() => jobQuery.data.value?.job, job => {
  if (!job) return
  targetSearch.value = `${job.company} · ${job.position}`
  targetPickerOpen.value = false
}, { immediate: true })

const selected = computed(() => detailQuery.data.value?.resume)
const formatSize = (bytes = 0) => bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`
const errorMessage = (error: unknown) => error instanceof Error ? error.message : '操作失败，请重试'
const editableValue = (value: unknown) => {
  if (Array.isArray(value)) return value.join('\n')
  if (value && typeof value === 'object') return JSON.stringify(value, null, 2)
  return String(value ?? '')
}
const parsedExtractionValue = (item: ResumeProfileExtractionItem) => {
  const value = extractionValues.value[item.field] ?? ''
  if (Array.isArray(item.value)) return value.split(/[\n,，、]+/).map(part => part.trim()).filter(Boolean)
  if (item.value && typeof item.value === 'object') return JSON.parse(value)
  if (typeof item.value === 'number') return Number(value)
  if (typeof item.value === 'boolean') return value === 'true'
  return value.trim()
}

const uploadMutation = useMutation({
  mutationFn: async () => {
    if (!file.value) throw new Error('请选择简历文件')
    if (file.value.size > 5 * 1024 * 1024) throw new Error('文件不能超过 5MB')
    return uploadResume({
      name: uploadName.value.trim() || file.value.name.replace(/\.[^.]+$/, ''),
      fileName: file.value.name,
      fileBase64: await fileToBase64(file.value),
      selectedTemplateId: templateId.value,
    })
  },
  onSuccess: async data => {
    await queryClient.invalidateQueries({ queryKey: ['resumes'] })
    selectedId.value = data.resume.resume_id
    uploadOpen.value = false; file.value = null; uploadName.value = ''
    ui.toast(data.resume.parse_status === 'ready' ? '简历已上传并提取正文' : '简历已安全保存，请补充正文后分析')
  },
  onError: error => ui.toast(errorMessage(error)),
})
const saveMutation = useMutation({
  mutationFn: () => updateResume(selectedId.value, { contentText: contentText.value, selectedTemplateId: templateId.value }),
  onSuccess: async data => {
    queryClient.setQueryData(['resume', selectedId.value], data)
    await queryClient.invalidateQueries({ queryKey: ['resumes'] })
    ui.toast('简历正文和模板已保存')
  },
  onError: error => ui.toast(errorMessage(error)),
})
const extractionMutation = useMutation({
  mutationFn: async () => {
    await updateResume(selectedId.value, { contentText: contentText.value, selectedTemplateId: templateId.value })
    return extractResumeProfile(selectedId.value)
  },
  onSuccess: data => {
    extraction.value = data.proposal
    extractionSelected.value = Object.fromEntries(data.proposal.items.map(item => [item.field, item.defaultSelected]))
    extractionValues.value = Object.fromEntries(data.proposal.items.map(item => [item.field, editableValue(item.value)]))
    ui.toast('已从简历原文提取候选项，请逐项确认')
  },
  onError: error => ui.toast(errorMessage(error)),
})
const confirmExtractionMutation = useMutation({
  mutationFn: () => {
    if (!extraction.value) throw new Error('没有待确认的提取结果')
    const confirmedFields: Record<string, unknown> = {}
    for (const item of extraction.value.items) {
      if (!item.writeField || !extractionSelected.value[item.field]) continue
      confirmedFields[item.writeField] = parsedExtractionValue(item)
    }
    if (!Object.keys(confirmedFields).length) throw new Error('至少选择一个可写入画像的字段')
    return confirmResumeProfile(selectedId.value, extraction.value.draftId, confirmedFields)
  },
  onSuccess: () => {
    extraction.value = null
    queryClient.invalidateQueries({ queryKey: ['profile'] })
    queryClient.invalidateQueries({ queryKey: ['recommendations'] })
    ui.toast('已写入确认字段，画像匹配正在后台更新')
  },
  onError: error => ui.toast(errorMessage(error)),
})
const cancelExtractionMutation = useMutation({
  mutationFn: () => extraction.value ? cancelResumeProfileExtraction(extraction.value.draftId) : Promise.resolve({ ok: true }),
  onSuccess: () => {
    extraction.value = null
    extractionSelected.value = {}
    extractionValues.value = {}
    ui.toast('已取消，本次提取未写入画像')
  },
  onError: error => ui.toast(errorMessage(error)),
})
const primaryMutation = useMutation({
  mutationFn: (id: string) => updateResume(id, { isPrimary: true }),
  onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['resumes'] }); ui.toast('已设为主简历') },
})
const archiveMutation = useMutation({
  mutationFn: (id: string) => updateResume(id, { archived: true }),
  onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['resumes'] }); ui.toast('简历已归档') },
})
const analysisMutation = useMutation({
  mutationFn: async () => {
    await updateResume(selectedId.value, { contentText: contentText.value, selectedTemplateId: templateId.value })
    return analyzeResume(selectedId.value, targetJobId.value)
  },
  onError: error => ui.toast(errorMessage(error)),
})
const editTargetSearch = (event: Event) => {
  targetSearch.value = (event.target as HTMLInputElement).value
  targetJobId.value = ''
  targetPickerOpen.value = true
  analysisMutation.reset()
}
const chooseTargetJob = (jobId: string, company: string, position: string) => {
  targetJobId.value = jobId
  targetSearch.value = `${company} · ${position}`
  targetPickerOpen.value = false
  analysisMutation.reset()
}
const closeTargetPicker = () => window.setTimeout(() => { targetPickerOpen.value = false }, 140)
const analysis = computed(() => analysisMutation.data.value?.analysis)
const variantMutation = useMutation({
  mutationFn: async () => {
    await updateResume(selectedId.value, { contentText: contentText.value, selectedTemplateId: templateId.value })
    return createResumeVariant(selectedId.value, { jobId: targetJobId.value, selectedTemplateId: analysis.value?.recommendedTemplate.id || templateId.value })
  },
  onSuccess: async data => {
    await queryClient.invalidateQueries({ queryKey: ['resumes'] })
    selectedId.value = data.resume.resume_id
    ui.toast('已创建独立的公司·岗位定制版，原简历未改动')
  },
  onError: error => ui.toast(errorMessage(error)),
})

const chooseFile = (event: Event) => {
  file.value = (event.target as HTMLInputElement).files?.[0] || null
  if (file.value && !uploadName.value) uploadName.value = file.value.name.replace(/\.[^.]+$/, '')
}
const currentTemplate = computed(() => templatesQuery.data.value?.items.find(item => item.id === templateId.value))
const currentExport = computed<ResumeAsset | null>(() => selected.value ? {
  ...selected.value, content_text: contentText.value, selected_template_id: templateId.value,
} : null)
const downloadCurrent = () => { if (currentExport.value) downloadResumeDocument(currentExport.value) }
const printCurrent = () => { if (currentExport.value) printResumeDocument(currentExport.value) }
</script>

<template>
  <div class="resume-page">
    <h1 class="sr-only">VIP 简历中心</h1>
    <VipAccessPanel v-if="!isVip" />
    <ErrorState v-else-if="resumesQuery.isError.value" :error="resumesQuery.error.value" @retry="resumesQuery.refetch()" />
    <template v-else>
      <header class="resume-toolbar">
        <div>
          <span>VIP 求职资产</span>
          <strong>{{ resumesQuery.data.value?.items.length || 0 }} 份在用简历</strong>
          <p>为不同岗位保留不同版本，分析时只使用当前账号选中的简历。</p>
        </div>
        <nav class="resume-flow" aria-label="简历定制流程">
          <span class="active"><b>1</b>管理底稿</span><i />
          <span><b>2</b>岗位诊断</span><i />
          <span><b>3</b>定制导出</span>
        </nav>
        <button class="button" type="button" @click="uploadOpen = !uploadOpen"><Plus :size="17" />上传新版本</button>
      </header>

      <section v-if="uploadOpen" class="upload-panel" aria-label="上传简历">
        <div class="upload-icon"><UploadCloud :size="24" /></div>
        <label class="file-picker"><strong>{{ file?.name || '选择 PDF、DOCX、TXT 或 Markdown' }}</strong><small>不超过 5MB，原文件仅当前账号可管理</small><input type="file" accept=".pdf,.docx,.txt,.md" @change="chooseFile"></label>
        <label>版本名称<input v-model="uploadName" class="field" placeholder="例如：产品经理版"></label>
        <button class="button" type="button" :disabled="!file || uploadMutation.isPending.value" @click="uploadMutation.mutate()">{{ uploadMutation.isPending.value ? '安全上传中…' : '完成上传' }}</button>
      </section>

      <div v-if="resumesQuery.data.value?.items.length" class="resume-layout">
        <aside class="resume-list" aria-label="我的简历版本">
          <button v-for="item in resumesQuery.data.value.items" :key="item.resume_id" type="button" :class="{ active: item.resume_id === selectedId }" @click="selectedId = item.resume_id">
            <span class="file-mark"><FileText :size="18" /></span>
            <span class="file-copy"><strong>{{ item.name }}</strong><small>{{ item.file_name }} · {{ formatSize(item.file_size) }}</small></span>
            <em v-if="item.is_primary"><Star :size="12" />主简历</em>
            <em v-else-if="item.variant_kind === 'targeted'" class="targeted">岗位定制</em>
            <em v-else-if="item.parse_status === 'needs_text'" class="attention">需补正文</em>
          </button>
          <div class="privacy-note"><ShieldCheck :size="17" /><span><strong>账号内隔离</strong><small>其他用户不能读取文件和分析</small></span></div>
        </aside>

        <section v-if="selected" class="resume-workspace">
          <header class="editor-head">
            <div><span>{{ selected.variant_kind === 'targeted' ? '公司·岗位定制版' : selected.is_primary ? '当前主简历' : '简历版本' }}</span><h2>{{ selected.name }}</h2><p v-if="selected.target_company">{{ selected.target_company }} · {{ selected.target_position }}</p><p>{{ selected.file_name }} · 更新于 {{ selected.updated_at.replace('T', ' ').slice(0, 16) }}</p></div>
            <div class="editor-actions">
              <button type="button" :disabled="!contentText.trim()" @click="downloadCurrent"><Download :size="15" />导出 Word</button>
              <button type="button" :disabled="!contentText.trim()" @click="printCurrent"><Printer :size="15" />打印 / PDF</button>
              <button v-if="!selected.is_primary" type="button" @click="primaryMutation.mutate(selected.resume_id)"><Star :size="15" />设为主简历</button>
              <button type="button" @click="archiveMutation.mutate(selected.resume_id)"><Archive :size="15" />归档</button>
            </div>
          </header>

          <div class="workspace-grid">
            <section class="text-editor">
              <div class="section-head"><div><FileText :size="17" /><strong>可分析正文</strong></div><span>{{ contentText.length.toLocaleString() }} 字</span></div>
              <p v-if="selected.parse_status === 'needs_text'" class="parse-note">PDF 已安全保存，但当前环境不能保证可靠提取。请粘贴简历正文，再进行岗位分析。</p>
              <textarea v-model="contentText" class="field" rows="18" placeholder="粘贴简历正文。建议保留教育、实习、项目、技能等标题与分行。" />
            </section>
            <section class="template-picker">
              <div class="section-head"><div><LayoutTemplate :size="17" /><strong>适配模板</strong></div><span>不改动事实</span></div>
              <button v-for="item in templatesQuery.data.value?.items" :key="item.id" type="button" :class="['template-card', item.accent, { active: templateId === item.id }]" @click="templateId = item.id">
                <i aria-hidden="true"><b /><b /><b /><b /></i>
                <span><strong>{{ item.name }}</strong><small>{{ item.description }}</small><em>{{ item.recommendedFor.slice(0, 3).join(' · ') }}</em></span>
                <Check v-if="templateId === item.id" :size="16" />
              </button>
            </section>
          </div>
          <footer class="editor-save"><span>{{ currentTemplate?.name || '经典单栏' }} · {{ selected.has_text ? '已有可分析正文' : '待补充正文' }}</span><div><button type="button" :disabled="!contentText.trim() || extractionMutation.isPending.value" @click="extractionMutation.mutate()"><LayoutList :size="15" />{{ extractionMutation.isPending.value ? '提取中…' : '提取画像候选' }}</button><button class="button" type="button" :disabled="saveMutation.isPending.value" @click="saveMutation.mutate()">{{ saveMutation.isPending.value ? '保存中…' : '保存简历版本' }}</button></div></footer>

          <section v-if="extraction" class="extraction-review" aria-label="简历画像提取确认">
            <header>
              <div><span><Sparkles :size="17" /></span><div><h2>确认写入画像的内容</h2><p>每项都来自当前简历原文；冲突项默认不选，不会自动覆盖已有画像。</p></div></div>
              <button type="button" aria-label="取消本次提取" :disabled="cancelExtractionMutation.isPending.value" @click="cancelExtractionMutation.mutate()"><X :size="18" /></button>
            </header>
            <div class="extraction-items">
              <article v-for="item in extraction.items" :key="item.field" :class="{ reference: !item.writeField, conflict: item.conflictsWithExisting }">
                <label v-if="item.writeField" class="item-select">
                  <input v-model="extractionSelected[item.field]" type="checkbox">
                  <span><strong>{{ item.label }}</strong><small>{{ item.conflictsWithExisting ? '与已有画像冲突，需主动选择' : '可写入画像' }}</small></span>
                </label>
                <div v-else class="item-select"><LayoutList :size="16" /><span><strong>{{ item.label }}</strong><small>仅供参考，当前画像没有对应写入字段</small></span></div>
                <textarea v-if="Array.isArray(item.value) || (item.value && typeof item.value === 'object')" v-model="extractionValues[item.field]" class="field" rows="3" :disabled="!item.writeField || !extractionSelected[item.field]" />
                <input v-else v-model="extractionValues[item.field]" class="field" :type="item.field.includes('date') ? 'date' : 'text'" :disabled="!item.writeField || !extractionSelected[item.field]">
                <p><b>原文依据</b>{{ item.evidence }}</p>
                <small>简历提取 · 置信度 {{ Math.round(item.confidence * 100) }}%</small>
              </article>
            </div>
            <footer><p>{{ extraction.disclaimer }}</p><button class="button" type="button" :disabled="confirmExtractionMutation.isPending.value" @click="confirmExtractionMutation.mutate()"><Check :size="16" />{{ confirmExtractionMutation.isPending.value ? '写入中…' : '确认所选字段并更新推荐' }}</button></footer>
          </section>

          <section class="target-analysis">
            <div class="analysis-title"><span><Sparkles :size="18" /></span><div><h2>按目标岗位优化</h2><p>只比较这份简历与这一个具体岗位，不给空泛的通用建议。</p></div></div>
            <div class="target-row">
              <div class="target-picker" @focusout="closeTargetPicker">
                <label for="resume-target-job">搜索目标岗位</label>
                <div class="target-search-field">
                  <Search :size="16" />
                  <input
                    id="resume-target-job"
                    :value="targetSearch"
                    class="field"
                    autocomplete="off"
                    placeholder="输入公司、中文或英文岗位名"
                    @focus="targetPickerOpen = true"
                    @input="editTargetSearch"
                  >
                </div>
                <div v-if="targetPickerOpen && targetSearch.trim().length >= 2" class="target-options" role="listbox" aria-label="可选择的目标岗位">
                  <p v-if="targetSearchQuery.isFetching.value && !targetSearchQuery.data.value">正在匹配岗位库…</p>
                  <button
                    v-for="job in targetSearchQuery.data.value?.items"
                    :key="job.job_id"
                    type="button"
                    role="option"
                    @mousedown.prevent
                    @click="chooseTargetJob(job.job_id, job.company, job.position)"
                  >
                    <strong>{{ job.position_zh || job.position }}</strong>
                    <span>{{ [job.company_zh || job.company, job.location].filter(Boolean).join(' · ') }}</span>
                    <small v-if="job.position_zh && job.position_zh !== job.position">{{ job.position }}</small>
                  </button>
                  <p v-if="!targetSearchQuery.isFetching.value && !targetSearchQuery.data.value?.items.length">没有匹配结果，换一个公司或岗位关键词试试。</p>
                </div>
              </div>
              <div v-if="jobQuery.data.value" class="target-job">
                <span>已选择具体岗位</span>
                <strong>{{ jobQuery.data.value.job.position_zh || jobQuery.data.value.job.position }}</strong>
                <small>{{ jobQuery.data.value.job.company_zh || jobQuery.data.value.job.company }} · {{ jobQuery.data.value.job.location || '地点未注明' }}</small>
              </div>
              <div v-else class="target-job empty"><span>先从岗位库选择一个岗位</span><small>分析会绑定公司、岗位和当前已收录的真实要求。</small></div>
              <button class="button" type="button" :disabled="!targetJobId || !contentText.trim() || analysisMutation.isPending.value" @click="analysisMutation.mutate()">{{ analysisMutation.isPending.value ? '逐项比较中…' : '生成定制建议' }}</button>
            </div>

            <div v-if="analysis" class="analysis-result">
              <div class="coverage"><span>岗位定制准备度</span><strong>{{ analysis.readinessScore }}<small>分</small></strong><p>{{ analysis.job.company }} · {{ analysis.job.position }}</p><em>{{ analysis.requirementConfidence.label }}</em></div>
              <section class="dimension-board" aria-label="简历分析维度">
                <article v-for="item in analysis.dimensions" :key="item.label"><span>{{ item.label }}</span><strong>{{ item.score }}<small>分</small></strong><p>{{ item.detail }}</p></article>
              </section>
              <nav class="analysis-tabs" aria-label="定制分析分区">
                <button type="button" :class="{ active: analysisView === 'diagnosis' }" @click="analysisView = 'diagnosis'">岗位诊断</button>
                <button type="button" :class="{ active: analysisView === 'evidence' }" @click="analysisView = 'evidence'">简历证据</button>
                <button type="button" :class="{ active: analysisView === 'growth' }" @click="analysisView = 'growth'">补齐路线</button>
              </nav>
              <section v-show="analysisView === 'diagnosis'" class="persona-answer">
                <span>目标招聘画像</span><strong>{{ analysis.rolePersona.headline }}</strong>
                <ul><li v-for="item in analysis.rolePersona.signals" :key="item">{{ item }}</li></ul>
                <small>{{ analysis.rolePersona.basis }}</small>
              </section>
              <div v-show="analysisView === 'diagnosis'" class="keyword-groups">
                <section><strong>简历已覆盖</strong><div><span v-for="item in analysis.coveredKeywords" :key="item">{{ item }}</span><small v-if="!analysis.coveredKeywords.length">未找到明确命中词</small></div></section>
                <section class="missing"><strong>需核对的关键词</strong><div><span v-for="item in analysis.missingKeywords" :key="item">{{ item }}</span><small v-if="!analysis.missingKeywords.length">未发现明显缺失</small></div></section>
              </div>
              <section v-show="analysisView === 'diagnosis'" class="rewrite-plan"><header><strong>优先修改路线</strong><span>按顺序完成，避免一次改乱整份简历</span></header><ol><li v-for="item in analysis.rewritePlan" :key="item.step"><b>{{ item.step }}</b><div><strong>{{ item.title }}</strong><span>{{ item.targetSection }} · {{ item.reason }}</span><small>需要证据：{{ item.evidenceRequired }}</small></div></li></ol></section>
              <section v-show="analysisView === 'evidence'" class="evidence-matrix">
                <header><strong>岗位要求 → 当前证据 → 下一步</strong><span>逐项对齐，不做空泛润色</span></header>
                <div class="matrix-head"><span>岗位要求</span><span>当前简历证据</span><span>处理动作</span></div>
                <article v-for="item in analysis.evidenceMatrix" :key="item.requirement">
                  <strong :class="item.status">{{ item.requirement }}</strong><p>{{ item.resumeEvidence }}</p><small>{{ item.nextAction }}</small>
                </article>
              </section>
              <section v-show="analysisView === 'evidence'" class="advice-list"><article v-for="item in analysis.suggestions" :key="`${item.section}-${item.issue}`"><span :class="item.priority">{{ item.priority === 'high' ? '优先修改' : '建议优化' }}</span><div><strong>{{ item.section }}：{{ item.issue }}</strong><p>{{ item.suggestion }}</p></div></article></section>
              <section v-show="analysisView === 'growth'" class="growth-board">
                <article><span>知识技能</span><div v-for="item in analysis.knowledgePlan" :key="item.name" :class="['skill-gap', item.status]"><strong>{{ item.name }}</strong><p>{{ item.action }}</p></div></article>
                <article><span>经历补齐</span><ol><li v-for="item in analysis.experiencePlan" :key="item">{{ item }}</li></ol></article>
                <article class="practice-project"><span>独立训练项目</span><strong>{{ analysis.practiceProject.title }}</strong><p>{{ analysis.practiceProject.goal }}</p><ul><li v-for="item in analysis.practiceProject.deliverables" :key="item">{{ item }}</li></ul><small>{{ analysis.practiceProject.integrityRule }}</small></article>
              </section>
              <div class="template-answer"><LayoutTemplate :size="19" /><div><span>本岗位建议模板</span><strong>{{ analysis.recommendedTemplate.name }}</strong><p>{{ analysis.recommendedTemplate.description }} 建议顺序：{{ analysis.recommendedTemplate.sections.join(' → ') }}</p></div><button type="button" @click="templateId = analysis.recommendedTemplate.id">选用此模板</button></div>
              <div class="variant-action"><div><strong>生成独立的定制简历</strong><p>复制当前真实内容后单独编辑，不覆盖主简历，也不自动虚构经历。</p></div><button class="button" type="button" :disabled="variantMutation.isPending.value" @click="variantMutation.mutate()"><CopyPlus :size="16" />{{ variantMutation.isPending.value ? '创建中…' : `创建 ${analysis.job.company}·${analysis.job.position} 定制版` }}</button></div>
              <small class="boundary">{{ analysis.disclaimer }}</small>
            </div>
          </section>
        </section>
      </div>

      <section v-else class="resume-empty">
        <span><FileText :size="27" /></span><h2>建立你的第一份简历资产</h2><p>上传后可管理多个定向版本，并在具体岗位下获取可追溯的修改建议。</p><button class="button" type="button" @click="uploadOpen = true"><UploadCloud :size="17" />上传简历</button>
      </section>
    </template>
  </div>
</template>

<style scoped>
.resume-page{width:min(1380px,100%);margin:auto;padding:18px 24px 70px}.resume-toolbar{display:flex;align-items:center;justify-content:space-between;gap:24px;margin-bottom:14px;padding:18px 22px;border:1px solid var(--border);border-radius:var(--radius);background:var(--surface)}.resume-toolbar>div{display:grid;grid-template-columns:auto auto;align-items:baseline;gap:3px 9px}.resume-toolbar span{color:var(--violet);font-size:10px;font-weight:850;letter-spacing:.08em}.resume-toolbar strong{font-size:20px}.resume-toolbar p{grid-column:1/-1;margin:0;color:var(--text-muted);font-size:11px}.upload-panel{display:grid;grid-template-columns:46px minmax(240px,1fr) minmax(220px,.5fr) auto;gap:14px;align-items:end;margin-bottom:14px;padding:18px;border:1px solid color-mix(in srgb,var(--teal) 24%,var(--border));border-radius:var(--radius);background:var(--teal-soft)}.upload-icon{width:46px;height:46px;display:grid;place-items:center;border-radius:10px;background:var(--surface);color:var(--teal)}.upload-panel label,.file-picker{display:grid;gap:5px;color:var(--text-secondary);font-size:11px;font-weight:750}.file-picker{position:relative;min-height:48px;justify-content:center;padding:6px 12px;border:1px dashed color-mix(in srgb,var(--teal) 48%,var(--border));border-radius:8px;background:var(--surface);cursor:pointer}.file-picker strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.file-picker small{color:var(--text-muted);font-size:9px}.file-picker input{position:absolute;width:1px;height:1px;opacity:0}.resume-layout{display:grid;grid-template-columns:270px minmax(0,1fr);gap:14px;align-items:start}.resume-list{position:sticky;top:80px;display:grid;gap:7px}.resume-list>button{position:relative;min-height:78px;display:grid;grid-template-columns:38px minmax(0,1fr);gap:9px;align-items:center;padding:10px;border:1px solid var(--border);border-radius:9px;background:var(--surface);color:inherit;text-align:left}.resume-list>button:hover,.resume-list>button.active{border-color:color-mix(in srgb,var(--primary) 45%,var(--border));background:var(--primary-soft)}.file-mark{width:38px;height:38px;display:grid;place-items:center;border-radius:8px;background:var(--surface-subtle);color:var(--primary)}.file-copy{min-width:0;display:grid}.file-copy strong,.file-copy small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.file-copy small{color:var(--text-muted);font-size:9px}.resume-list em{position:absolute;right:8px;bottom:6px;display:flex;align-items:center;gap:3px;color:var(--violet);font-size:8px;font-style:normal;font-weight:800}.resume-list em.attention{color:var(--warning)}.privacy-note{display:flex;gap:8px;margin-top:5px;padding:12px;color:var(--text-muted)}.privacy-note span{display:grid}.privacy-note strong{color:var(--text-secondary);font-size:10px}.privacy-note small{font-size:9px}.resume-workspace{overflow:hidden;border:1px solid var(--border);border-radius:var(--radius);background:var(--surface);box-shadow:var(--shadow-sm)}.editor-head{display:flex;align-items:center;justify-content:space-between;gap:18px;padding:20px 22px;border-bottom:1px solid var(--border)}.editor-head span{color:var(--teal);font-size:9px;font-weight:850;letter-spacing:.08em}.editor-head h2{margin:2px 0 0;font-size:21px}.editor-head p{margin:2px 0 0;color:var(--text-muted);font-size:10px}.editor-actions{display:flex;gap:7px}.editor-actions button{min-height:40px;display:flex;align-items:center;gap:5px;padding:0 10px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--text-secondary);font-size:10px;font-weight:750}.workspace-grid{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(260px,.8fr)}.text-editor,.template-picker{padding:20px 22px}.template-picker{border-left:1px solid var(--border);background:var(--surface-subtle)}.section-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:11px}.section-head>div{display:flex;align-items:center;gap:7px}.section-head svg{color:var(--primary)}.section-head span{color:var(--text-muted);font-size:9px}.text-editor textarea{min-height:360px;resize:vertical;background:var(--surface-subtle);line-height:1.7}.parse-note{margin:0 0 9px;padding:9px 11px;border-left:3px solid var(--warning);background:var(--warning-soft);color:var(--text-secondary);font-size:10px}.template-card{width:100%;min-height:88px;display:grid;grid-template-columns:52px minmax(0,1fr) 18px;gap:10px;align-items:center;padding:10px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:inherit;text-align:left}.template-card+.template-card{margin-top:8px}.template-card:hover,.template-card.active{border-color:color-mix(in srgb,var(--template-color,var(--primary)) 55%,var(--border));box-shadow:0 3px 12px color-mix(in srgb,var(--template-color,var(--primary)) 10%,transparent)}.template-card.teal{--template-color:var(--teal)}.template-card.violet{--template-color:var(--violet)}.template-card.amber{--template-color:var(--warning)}.template-card>i{height:64px;display:grid;align-content:start;gap:5px;padding:9px 7px;border:1px solid var(--border);border-top:4px solid var(--template-color,var(--text-primary));border-radius:3px;background:var(--surface-raised)}.template-card>i b{height:3px;border-radius:9px;background:var(--border)}.template-card>i b:nth-child(2){width:72%}.template-card>i b:nth-child(4){width:84%}.template-card>span{min-width:0;display:grid}.template-card>span small{margin-top:2px;color:var(--text-muted);font-size:9px;line-height:1.4}.template-card>span em{margin-top:4px;color:var(--template-color,var(--primary));font-size:8px;font-style:normal;font-weight:750}.template-card>svg{color:var(--template-color,var(--primary))}.editor-save{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:12px 22px;border-top:1px solid var(--border);background:var(--surface-subtle)}.editor-save span{color:var(--text-muted);font-size:10px}.editor-save>div{display:flex;gap:7px}.editor-save>div>button{min-height:40px;display:inline-flex;align-items:center;gap:5px;padding:0 11px;border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--primary);font-weight:750}.target-analysis{padding:24px 22px;border-top:1px solid var(--border)}.analysis-title{display:flex;gap:10px;align-items:flex-start}.analysis-title>span{width:36px;height:36px;display:grid;place-items:center;border-radius:9px;background:var(--violet-soft);color:var(--violet)}.analysis-title h2{margin:0;font-size:18px}.analysis-title p{margin:2px 0 0;color:var(--text-muted);font-size:10px}.target-row{display:grid;grid-template-columns:minmax(260px,.9fr) minmax(250px,1fr) auto;gap:10px;align-items:end;margin-top:16px;padding:14px;border:1px solid var(--border);border-radius:9px;background:var(--surface-subtle)}.target-picker{position:relative;display:grid;gap:5px}.target-picker>label{color:var(--text-secondary);font-size:10px;font-weight:750}.target-search-field{position:relative}.target-search-field svg{position:absolute;left:12px;top:50%;z-index:1;transform:translateY(-50%);color:var(--text-muted);pointer-events:none}.target-search-field input{padding-left:36px}.target-options{position:absolute;top:calc(100% + 6px);left:0;z-index:12;width:min(520px,calc(100vw - 48px));max-height:310px;overflow:auto;padding:6px;border:1px solid var(--border-strong);border-radius:10px;background:var(--surface-raised);box-shadow:var(--shadow-lg)}.target-options button{width:100%;display:grid;gap:2px;padding:10px;border:0;border-radius:7px;background:transparent;color:inherit;text-align:left}.target-options button:hover,.target-options button:focus-visible{background:var(--primary-soft)}.target-options button strong{font-size:11px}.target-options button span,.target-options button small,.target-options>p{color:var(--text-muted);font-size:9px}.target-options>p{margin:0;padding:12px}.target-job{min-height:44px;display:grid;align-content:center;padding:0 4px}.target-job>span{color:var(--success);font-size:8px;font-weight:850;letter-spacing:.06em}.target-job strong{font-size:12px}.target-job small{color:var(--text-muted);font-size:9px}.target-job.empty>span{color:var(--text-secondary)}.analysis-result{display:grid;grid-template-columns:160px minmax(0,1fr);gap:14px;margin-top:14px}.coverage{grid-row:span 2;display:grid;align-content:center;padding:18px;border-radius:9px;background:var(--primary-soft)}.coverage>span{color:var(--primary);font-size:10px;font-weight:800}.coverage>strong{margin-top:5px;color:var(--primary);font-size:42px;line-height:1}.coverage>strong small{font-size:14px}.coverage p{margin:9px 0 0;color:var(--text-secondary);font-size:10px}.keyword-groups{display:grid;grid-template-columns:1fr 1fr;gap:10px}.keyword-groups section{padding:12px;border:1px solid var(--border);border-radius:8px}.keyword-groups section>strong{color:var(--success);font-size:10px}.keyword-groups section.missing>strong{color:var(--warning)}.keyword-groups section>div{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}.keyword-groups span{padding:3px 6px;border-radius:4px;background:var(--success-soft);color:var(--success);font-size:9px;font-weight:700}.keyword-groups .missing span{background:var(--warning-soft);color:var(--warning)}.keyword-groups small{color:var(--text-muted);font-size:9px}.advice-list{display:grid;gap:7px}.advice-list article{display:grid;grid-template-columns:66px minmax(0,1fr);gap:9px;padding:11px;border:1px solid var(--border);border-radius:8px}.advice-list article>span{height:fit-content;padding:3px 5px;border-radius:4px;background:var(--warning-soft);color:var(--warning);font-size:8px;font-weight:850;text-align:center}.advice-list article>span.high{background:var(--danger-soft);color:var(--danger)}.advice-list strong{font-size:11px}.advice-list p{margin:3px 0 0;color:var(--text-secondary);font-size:10px;line-height:1.55}.template-answer{grid-column:1/-1;display:grid;grid-template-columns:24px minmax(0,1fr) auto;gap:10px;align-items:center;padding:14px;border-left:4px solid var(--violet);background:var(--violet-soft)}.template-answer>svg{color:var(--violet)}.template-answer>div{display:grid}.template-answer span{color:var(--violet);font-size:9px;font-weight:800}.template-answer strong{font-size:13px}.template-answer p{margin:2px 0 0;color:var(--text-secondary);font-size:9px}.template-answer button{min-height:40px;padding:0 11px;border:1px solid color-mix(in srgb,var(--violet) 28%,var(--border));border-radius:7px;background:var(--surface);color:var(--violet);font-size:10px;font-weight:800}.boundary{grid-column:1/-1;color:var(--text-muted);font-size:9px}.resume-empty{display:grid;place-items:center;max-width:700px;margin:70px auto;padding:55px 30px;border:1px dashed var(--border-strong);border-radius:var(--radius-lg);background:var(--surface);text-align:center}.resume-empty>span{width:58px;height:58px;display:grid;place-items:center;border-radius:15px;background:var(--primary-soft);color:var(--primary)}.resume-empty h2{margin:15px 0 4px}.resume-empty p{max-width:480px;margin:0 0 18px;color:var(--text-secondary)}
.extraction-review{padding:20px 22px;border-top:1px solid var(--border);background:var(--surface)}.extraction-review>header,.extraction-review>header>div,.extraction-review>footer{display:flex;align-items:center;justify-content:space-between;gap:12px}.extraction-review>header>div>span{width:36px;height:36px;display:grid;place-items:center;border-radius:8px;background:var(--teal-soft);color:var(--teal)}.extraction-review h2{margin:0;font-size:17px}.extraction-review header p,.extraction-review footer p{margin:2px 0 0;color:var(--text-muted);font-size:10px}.extraction-review>header>button{width:40px;height:40px;display:grid;place-items:center;border:0;border-radius:7px;background:var(--surface-subtle);color:var(--text-secondary)}.extraction-items{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:14px}.extraction-items article{min-width:0;display:grid;gap:8px;padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle)}.extraction-items article.conflict{border-left:3px solid var(--warning)}.extraction-items article.reference{opacity:.82}.item-select{display:flex;align-items:center;gap:8px}.item-select input{width:18px;height:18px;accent-color:var(--primary)}.item-select span{display:grid}.item-select strong{font-size:11px}.item-select small,.extraction-items article>small{color:var(--text-muted);font-size:9px}.extraction-items textarea{resize:vertical}.extraction-items article>p{margin:0;color:var(--text-secondary);font-size:9px;line-height:1.5;overflow-wrap:anywhere}.extraction-items article>p b{margin-right:5px;color:var(--teal)}.extraction-review>footer{align-items:flex-end;margin-top:12px}.extraction-review>footer p{max-width:680px}.extraction-review>footer .button{flex:0 0 auto}.extraction-review>footer .button svg{margin-right:5px}
@media(max-width:980px){.resume-layout{grid-template-columns:1fr}.resume-list{position:static;grid-template-columns:repeat(2,minmax(0,1fr))}.privacy-note{grid-column:1/-1}.workspace-grid{grid-template-columns:1fr}.template-picker{border-top:1px solid var(--border);border-left:0}.target-row{grid-template-columns:1fr 1fr}.target-row .button{grid-column:1/-1}.upload-panel{grid-template-columns:46px 1fr}.upload-panel>.button{grid-column:2}.analysis-result{grid-template-columns:130px minmax(0,1fr)}}
@media(max-width:640px){.resume-page{padding:10px 12px 96px}.resume-toolbar{align-items:stretch;flex-direction:column}.upload-panel{grid-template-columns:1fr}.upload-icon{display:none}.upload-panel>.button{grid-column:auto}.resume-list{grid-template-columns:1fr}.editor-head{align-items:flex-start;flex-direction:column}.editor-actions{width:100%}.editor-actions button{flex:1;justify-content:center}.workspace-grid{display:block}.text-editor,.template-picker,.target-analysis,.extraction-review{padding:18px 15px}.editor-save{align-items:stretch;flex-direction:column}.editor-save>div{display:grid;grid-template-columns:1fr 1fr}.editor-save>div>button{justify-content:center}.extraction-items{grid-template-columns:1fr}.extraction-review>header,.extraction-review>footer{align-items:stretch;flex-direction:column}.extraction-review>header>button{position:absolute;right:16px}.extraction-review>footer .button{width:100%}.target-row{grid-template-columns:1fr}.target-row .button{grid-column:auto}.analysis-result{grid-template-columns:1fr}.coverage{grid-row:auto}.keyword-groups{grid-template-columns:1fr}.template-answer{grid-template-columns:22px minmax(0,1fr)}.template-answer button{grid-column:1/-1}.boundary{grid-column:auto}.text-editor textarea{min-height:300px}}
.coverage em{width:fit-content;margin-top:8px;padding:3px 6px;border-radius:5px;background:var(--surface);color:var(--text-muted);font-size:8px;font-style:normal;font-weight:750}
.resume-flow{display:flex;align-items:center;gap:7px;margin-left:auto}.resume-flow span{display:flex;align-items:center;gap:5px;color:var(--text-muted);font-size:9px;font-weight:760;letter-spacing:0}.resume-flow span b{width:22px;height:22px;display:grid;place-items:center;border-radius:50%;background:var(--surface-subtle);color:var(--text-muted);font-size:9px}.resume-flow span.active{color:var(--primary)}.resume-flow span.active b{background:var(--primary);color:var(--on-primary)}.resume-flow i{width:24px;height:1px;background:var(--border)}
.resume-toolbar{border-color:var(--glass-border);border-radius:var(--radius-lg);background:var(--glass-bg);-webkit-backdrop-filter:saturate(145%) blur(var(--glass-blur));backdrop-filter:saturate(145%) blur(var(--glass-blur));box-shadow:var(--glass-shadow)}.resume-workspace{border-color:var(--glass-border);border-radius:var(--radius-lg);background:var(--glass-bg-strong);box-shadow:var(--glass-shadow)}.editor-head{background:var(--glass-bg);-webkit-backdrop-filter:saturate(140%) blur(12px);backdrop-filter:saturate(140%) blur(12px)}
.dimension-board{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.dimension-board article{padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle)}.dimension-board span{display:block;color:var(--text-muted);font-size:9px;font-weight:750}.dimension-board strong{color:var(--text-primary);font-size:21px}.dimension-board strong small{font-size:9px}.dimension-board p{margin:2px 0 0;color:var(--text-secondary);font-size:8px;line-height:1.4}
.analysis-tabs{grid-column:1/-1;display:flex;gap:4px;padding:4px;border:1px solid var(--border);border-radius:10px;background:var(--surface-subtle)}.analysis-tabs button{min-height:40px;flex:1;border:0;border-radius:7px;background:transparent;color:var(--text-muted);font-size:11px;font-weight:800}.analysis-tabs button.active{background:var(--surface);color:var(--primary);box-shadow:var(--shadow-sm)}
.persona-answer{grid-column:1/-1;display:grid;gap:5px;padding:16px 18px;border:1px solid color-mix(in srgb,var(--violet) 25%,var(--border));border-radius:10px;background:linear-gradient(125deg,var(--violet-soft),color-mix(in srgb,var(--surface) 86%,transparent))}.persona-answer>span,.growth-board article>span{color:var(--violet);font-size:9px;font-weight:900;letter-spacing:.09em}.persona-answer>strong{font-size:14px}.persona-answer ul{display:grid;gap:4px;margin:3px 0;padding-left:18px;color:var(--text-secondary);font-size:10px}.persona-answer small{color:var(--text-muted);font-size:9px}.keyword-groups{grid-column:1/-1}
.evidence-matrix{grid-column:1/-1;overflow:hidden;border:1px solid var(--border);border-radius:10px}.evidence-matrix>header{display:flex;align-items:center;justify-content:space-between;padding:13px 15px;background:var(--surface-subtle)}.evidence-matrix>header span{color:var(--text-muted);font-size:9px}.matrix-head,.evidence-matrix>article{display:grid;grid-template-columns:minmax(100px,.5fr) minmax(180px,1fr) minmax(180px,1fr);gap:12px;padding:10px 14px;border-top:1px solid var(--border)}.matrix-head{color:var(--text-muted);font-size:9px;font-weight:800}.evidence-matrix>article strong{font-size:10px}.evidence-matrix>article strong.covered{color:var(--success)}.evidence-matrix>article strong.missing{color:var(--danger)}.evidence-matrix>article p,.evidence-matrix>article small{margin:0;color:var(--text-secondary);font-size:9px;line-height:1.5}.evidence-matrix>article small{color:var(--text-muted)}
.growth-board{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:10px}.growth-board>article{padding:15px;border:1px solid var(--border);border-radius:10px;background:var(--surface-subtle)}.growth-board>article>span{display:block;margin-bottom:10px}.growth-board ol,.growth-board ul{display:grid;gap:6px;margin:0;padding-left:18px;color:var(--text-secondary);font-size:10px;line-height:1.55}.skill-gap{display:grid;grid-template-columns:88px minmax(0,1fr);gap:8px;padding:7px 0;border-top:1px solid var(--border)}.skill-gap:first-of-type{border-top:0}.skill-gap strong{font-size:10px}.skill-gap.covered strong{color:var(--success)}.skill-gap.gap strong{color:var(--danger)}.skill-gap p{margin:0;color:var(--text-secondary);font-size:9px;line-height:1.5}.growth-board .practice-project{grid-column:1/-1;border-top:3px solid var(--orange);background:linear-gradient(120deg,var(--orange-soft),var(--surface))}.practice-project>strong{display:block;margin-bottom:4px}.practice-project>p{margin:0 0 9px;color:var(--text-secondary);font-size:10px}.practice-project>small{display:block;margin-top:10px;padding-top:8px;border-top:1px solid color-mix(in srgb,var(--orange) 18%,transparent);color:var(--text-muted);font-size:9px;line-height:1.5}
.rewrite-plan{grid-column:1/-1;padding:15px;border:1px solid color-mix(in srgb,var(--teal) 24%,var(--border));border-radius:9px;background:var(--teal-soft)}.rewrite-plan header{display:flex;justify-content:space-between;gap:10px}.rewrite-plan header span{color:var(--text-muted);font-size:9px}.rewrite-plan ol{display:grid;gap:8px;margin:12px 0 0;padding:0;list-style:none}.rewrite-plan li{display:grid;grid-template-columns:28px minmax(0,1fr);gap:9px}.rewrite-plan li>b{width:28px;height:28px;display:grid;place-items:center;border-radius:50%;background:var(--teal);color:var(--on-primary);font-size:10px}.rewrite-plan li div{display:grid}.rewrite-plan li span,.rewrite-plan li small{color:var(--text-secondary);font-size:9px}.rewrite-plan li small{color:var(--text-muted)}
.resume-list em.targeted{color:var(--teal)}.editor-actions button:disabled{opacity:.45;cursor:not-allowed}.variant-action{grid-column:1/-1;display:flex;align-items:center;justify-content:space-between;gap:18px;padding:16px;border:1px solid color-mix(in srgb,var(--violet) 26%,var(--border));border-radius:9px;background:linear-gradient(120deg,var(--violet-soft),var(--surface))}.variant-action p{margin:3px 0 0;color:var(--text-secondary);font-size:9px}.variant-action .button{flex:0 0 auto;max-width:390px;white-space:normal;text-align:center}
@media(max-width:900px){.resume-flow{display:none}}
@media(max-width:760px){.dimension-board{grid-template-columns:1fr}.rewrite-plan header{display:grid}.matrix-head{display:none}.evidence-matrix>article{grid-template-columns:1fr;gap:4px}.growth-board{grid-template-columns:1fr}.growth-board .practice-project{grid-column:auto}}
@media(max-width:760px){.variant-action{align-items:stretch;flex-direction:column}.variant-action .button{max-width:none}.editor-actions{flex-wrap:wrap}}
</style>
