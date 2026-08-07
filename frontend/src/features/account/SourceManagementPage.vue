<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  CloudCog,
  Database,
  Building2,
  BriefcaseBusiness,
  Activity,
  Globe2,
  HeartPulse,
  Layers3,
  KeyRound,
  Link2,
  LoaderCircle,
  QrCode,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
  ShieldOff,
  X,
} from 'lucide-vue-next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getSessionEmail, getSessionRole } from '../../api/client'
import {
  cancelSourceAuthorization,
  capturePublicManagedSource,
  getCompanySourceAssets,
  getManagedSources,
  getDataFusionDashboard,
  getSourceAuthorization,
  importManagedSourceExport,
  revokeSourceAuthorization,
  sourceAuthorizationScreenshot,
  startSourceAuthorization,
  submitSourceAuthorizationInput,
  monitorCompanySources,
  runSourceDiscovery,
  transitionCompanySourceMigration,
  updateManagedSource,
} from '../../api/admin'
import type { CompanySourceMigration, ManagedSource, SourceAuthorization } from '../../types'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import { useUiStore } from '../../stores/ui'

const isSuperadmin = getSessionRole() === 'superadmin' && getSessionEmail().trim().toLowerCase() === 'faymeg@qq.com'
const drafts = reactive<Record<string, {
  sourceUrl: string
  operatorNote: string
  authState: ManagedSource['authState']
  enabled: boolean
}>>({})
const ui = useUiStore()
const queryClient = useQueryClient()
const query = useQuery({
  queryKey: ['managed-sources'],
  queryFn: getManagedSources,
  enabled: isSuperadmin,
  refetchInterval: 20_000,
})
const fusionQuery = useQuery({
  queryKey: ['data-fusion-dashboard'],
  queryFn: getDataFusionDashboard,
  enabled: isSuperadmin,
  refetchInterval: 30_000,
})
const assetFilters = reactive({
  keyword: '',
  status: '',
  page: 1,
  pageSize: 100,
})
const assetQuery = useQuery({
  queryKey: computed(() => [
    'company-source-assets',
    assetFilters.keyword,
    assetFilters.status,
    assetFilters.page,
    assetFilters.pageSize,
  ]),
  queryFn: () => getCompanySourceAssets(assetFilters),
  enabled: isSuperadmin,
  refetchInterval: 30_000,
})
const activeAuthorization = ref<SourceAuthorization | null>(null)
const screenshotVersion = ref(0)
const feishuPhone = ref('')
const feishuCode = ref('')
const importFile = ref<File | null>(null)
const importingSource = ref<ManagedSource | null>(null)
const capturingSourceId = ref('')
let pollTimer: number | undefined

const draft = (source: ManagedSource) => drafts[source.sourceId] || (
  drafts[source.sourceId] = {
    sourceUrl: source.sourceUrl,
    operatorNote: source.operatorNote,
    authState: source.authState,
    enabled: source.enabled,
  }
)

const groups = computed(() => {
  const items = query.data.value?.items.filter((item) => item.requiresLogin) || []
  const grouped = new Map<string, ManagedSource[]>()
  for (const source of items) {
    grouped.set(source.provider, [...(grouped.get(source.provider) || []), source])
  }
  return [...grouped.entries()].map(([provider, sources]) => ({ provider, sources }))
})

const directSources = computed(() =>
  query.data.value?.items.filter((item) => !item.requiresLogin) || [])
const coverage = computed(() => query.data.value?.monitoringCoverage || {
  registered: 0,
  accessVerified: 0,
  snapshotHealthy: 0,
  requiresAction: 0,
  definition: '',
})
const ingestion = computed(() => query.data.value?.ingestionAudit)
const fusion = computed(() => fusionQuery.data.value?.dashboard)
const companySources = computed(() => query.data.value?.companySources || [])
const consistency = computed(() => query.data.value?.consistencyAudit)
const orchestration = computed(() => query.data.value?.orchestrationSummary)
const ownership = computed(() => query.data.value?.ownershipMigration?.metrics)
const migrationBatch = computed(() => query.data.value?.ownershipMigration?.batch)
const migrations = computed(() => migrationBatch.value?.companies || [])
const companyVisibility = computed(() => query.data.value?.companyVisibilityAudit)
const companyAssets = computed(() => assetQuery.data.value?.items || [])
const assetSummary = computed(() => assetQuery.data.value?.summary || {
  total: 0,
  current_assets: 0,
  verified: 0,
  ats_candidates: 0,
  link_candidates: 0,
  document_only: 0,
  historical_preserved: 0,
  active_companies: 0,
  with_link_evidence: 0,
  pending_candidate_evidence: 0,
  pending_candidate_companies: 0,
})
const ingestionTotals = computed(() => ingestion.value?.totals || {
  rawRecords: 0,
  companies: 0,
  recruitmentRecords: 0,
  directJobs: 0,
  splitJobs: 0,
  pendingSplitRows: 0,
  unpublishedRows: 0,
  visibleRows: 0,
  activeVisibleRows: 0,
  sourceRecords: 0,
  sourceOccurrences: 0,
})
const formatNumber = (value?: number) => (value || 0).toLocaleString()
const atsLabel = (value: string) => ({
  greenhouse: 'Greenhouse',
  lever: 'Lever',
  ashby: 'Ashby',
  workday: 'Workday',
  smartrecruiters: 'SmartRecruiters',
  generic_site: '官网通用',
}[value] || value || '待识别')
const healthLabel = (value: string) => ({
  healthy: '健康',
  live_ok: '同步正常',
  live_baseline: '已对齐',
  not_run: '尚未同步',
  error: '采集异常',
  quarantined: '结果隔离',
  adapter_pending: '待适配',
  authorization_required: '待授权',
  retrying: '等待重试',
  unavailable: '不可访问',
}[value] || value || '待确认')
const assetStatusLabel = (value: string) => ({
  verified: '官方来源已核实',
  paused: '来源已暂停',
  ats_candidate: 'ATS 待核实',
  link_candidate: '链接待核实',
  document_only: '仅有表格证据',
  historical_preserved: '历史资产保留',
}[value] || value || '待核实')
const processingLabel = (value?: string) => ({
  queued: '已进入队列',
  syncing: '正在轮询',
  normalizing: '正在拆分',
  ready: '等待下轮',
  waiting_adapter: '等待适配器',
  waiting_authorization: '等待授权',
  retry_scheduled: '已安排重试',
  quarantined: '快照隔离',
  paused: '已暂停',
}[value || 'ready'] || value || '等待下轮')
const migrationStateLabel = (value: string) => ({
  LEGACY_ONLY: '表格主轨',
  SHADOW_SYNC: '官方影子同步',
  READY_TO_SWITCH: '等待人工切换',
  OFFICIAL_PRIMARY: '官方主轨',
  FALLBACK_ACTIVE: '兜底已接管',
  PAUSED: '已暂停',
  ROLLBACK_REQUIRED: '需要回滚',
}[value] || value)
const readinessReasonLabel = (value: string) => ({
  migration_not_enrolled: '未加入迁移',
  state_must_be_shadow_sync: '当前不是影子状态',
  insufficient_consecutive_complete_successes: '连续成功次数不足',
  field_completeness_below_threshold: '字段完整度不足',
  match_rate_below_threshold: '岗位匹配率不足',
  comparison_report_missing: '尚无对比报告',
  last_good_snapshot_missing: '尚无成功快照',
  rollback_not_ready: '回滚基线未就绪',
}[value] || value)
const ingestionState = (state: string, rawRecords = 0) => {
  if (state === 'baseline_loaded' && rawRecords === 0) return '待导入'
  return ({
  baseline_loaded: '已载入基线',
  live_ok: '实时同步',
  live_baseline: '已对齐',
  unavailable: '待授权',
  error: '采集异常',
  empty_suspicious: '空结果隔离',
  quarantine: '骤降隔离',
  not_run: '尚未运行',
  }[state] || state)
}

const providerLabel = (provider: string) => ({
  wps: 'WPS 金山文档',
  tencent_docs: '腾讯文档',
  feishu: '飞书云文档',
}[provider] || provider)

const stateLabel = (source: ManagedSource) => {
  if (source.providerCredentialState === 'healthy') return '云端授权有效'
  if (source.providerCredentialState === 'reauth_required') return '需要重新授权'
  if (source.providerCredentialState === 'revoked') return '授权已撤销'
  if (source.authState === 'reauth_required') return '需要重新授权'
  if (source.state === 'live_ok') return '快照同步正常'
  if (source.state === 'error') return '采集异常'
  if (source.state === 'unavailable') return '等待授权'
  return '尚未运行'
}

const formatTime = (value?: string | null) =>
  value?.slice(0, 16).replace('T', ' ') || '暂无'

const accessLabel = (source: ManagedSource) => ({
  accessible: '访问已验证',
  login_required: '需要登录',
  error: '访问异常',
  not_checked: '尚未逐表验证',
}[source.accessState] || '尚未逐表验证')

const snapshotLabel = (source: ManagedSource) =>
  source.state === 'live_ok' && source.lastSuccessAt ? '快照已同步' : '未有成功快照'

const saveMutation = useMutation({
  mutationFn: (source: ManagedSource) => updateManagedSource(source.sourceId, draft(source)),
  onSuccess: () => {
    queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
    ui.toast('来源设置已保存并写入审计日志')
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '保存失败'),
})

const stopPolling = () => {
  if (pollTimer) window.clearTimeout(pollTimer)
  pollTimer = undefined
}

const pollAuthorization = async () => {
  const current = activeAuthorization.value
  if (!current || !['starting', 'awaiting_scan'].includes(current.status)) return
  try {
    const response = await getSourceAuthorization(current.sessionId)
    activeAuthorization.value = response.authorization
    screenshotVersion.value = Date.now()
    if (response.authorization.status === 'authorized') {
      stopPolling()
      await queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
      ui.toast(`${providerLabel(response.authorization.provider)}授权成功，服务器将继续逐表验证 ${coverage.value.registered} 个来源`)
      return
    }
    if (['failed', 'expired', 'cancelled'].includes(response.authorization.status)) {
      stopPolling()
      await queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
      return
    }
  } catch (error) {
    ui.toast(error instanceof Error ? error.message : '授权状态刷新失败')
  }
  pollTimer = window.setTimeout(pollAuthorization, 1800)
}

const startMutation = useMutation({
  mutationFn: (source: ManagedSource) => startSourceAuthorization(source.sourceId),
  onSuccess: ({ authorization }) => {
    activeAuthorization.value = authorization
    screenshotVersion.value = Date.now()
    stopPolling()
    pollTimer = window.setTimeout(pollAuthorization, 800)
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '无法启动授权'),
})

const cancelMutation = useMutation({
  mutationFn: (sessionId: string) => cancelSourceAuthorization(sessionId),
  onSuccess: ({ authorization }) => {
    activeAuthorization.value = authorization
    stopPolling()
    queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '取消失败'),
})

const inputMutation = useMutation({
  mutationFn: ({ kind, value }: { kind: 'phone' | 'sms_code'; value: string }) => {
    if (!activeAuthorization.value) throw new Error('授权会话不存在')
    return submitSourceAuthorizationInput(activeAuthorization.value.sessionId, kind, value)
  },
  onSuccess: ({ authorization }, variables) => {
    activeAuthorization.value = authorization
    screenshotVersion.value = Date.now()
    if (variables.kind === 'sms_code') feishuCode.value = ''
    ui.toast(variables.kind === 'phone' ? '手机号已安全转发，请查看短信' : '验证码已转发，正在确认登录')
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '验证信息提交失败'),
})

const revokeMutation = useMutation({
  mutationFn: (sourceId: string) => revokeSourceAuthorization(sourceId),
  onSuccess: () => {
    queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
    ui.toast('该平台的云端授权已撤销')
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '撤销失败'),
})

const fileToBase64 = (file: File) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader()
  reader.onload = () => {
    const value = String(reader.result || '')
    resolve(value.includes(',') ? value.split(',', 2)[1] : value)
  }
  reader.onerror = () => reject(new Error('读取导出文件失败'))
  reader.readAsDataURL(file)
})

const importMutation = useMutation({
  mutationFn: async () => {
    if (!importingSource.value || !importFile.value) throw new Error('请选择真实表格导出文件')
    const file = importFile.value
    return importManagedSourceExport(importingSource.value.sourceId, file.name, await fileToBase64(file))
  },
  onSuccess: ({ result }) => {
    queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
    importingSource.value = null
    importFile.value = null
    ui.toast(`已入库 ${result.rows.toLocaleString()} 行，新增 ${result.new.toLocaleString()}，变更 ${result.changed.toLocaleString()}`)
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '导入失败'),
})

const monitorMutation = useMutation({
  mutationFn: () => monitorCompanySources({
    dueOnly: false,
    workers: 4,
    attempts: 2,
    normalize: true,
  }),
  onSuccess: async ({ result }) => {
    await queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
    ui.toast(`轮询 ${result.checked} 个来源：发现 ${result.found.toLocaleString()} 个岗位，新增 ${result.new.toLocaleString()}，变更 ${result.changed.toLocaleString()}`)
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '来源轮询失败'),
})

const discoveryMutation = useMutation({
  mutationFn: runSourceDiscovery,
  onSuccess: async (result) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['managed-sources'] }),
      queryClient.invalidateQueries({ queryKey: ['company-source-assets'] }),
    ])
    ui.toast(`已核对 ${result.coveredCompanies.toLocaleString()} 家公司的链接证据，资产池保持全量`)
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '来源证据刷新失败'),
})

const publicCaptureMutation = useMutation({
  mutationFn: (sourceId: string) => capturePublicManagedSource(sourceId),
  onMutate: (sourceId) => { capturingSourceId.value = sourceId },
  onSuccess: async ({ result }) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['managed-sources'] }),
      queryClient.invalidateQueries({ queryKey: ['company-source-assets'] }),
    ])
    const imported = result.imported[0]
    if (imported) {
      ui.toast(`公开表已采集 ${imported.rows.toLocaleString()} 行，新增 ${imported.new.toLocaleString()}，变更 ${imported.changed.toLocaleString()}`)
    } else {
      ui.toast(result.failed[0]?.error || '公开表没有返回可结构化岗位')
    }
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '公开表采集失败'),
  onSettled: () => { capturingSourceId.value = '' },
})

const migrationMutation = useMutation({
  mutationFn: ({
    company,
    action,
    targetState,
    confirmation,
  }: {
    company: CompanySourceMigration
    action: 'shadow' | 'ready' | 'switch' | 'pause' | 'legacy' | 'rollback'
    targetState?: 'LEGACY_ONLY' | 'FALLBACK_ACTIVE'
    confirmation?: string
  }) => transitionCompanySourceMigration(company, action, {
    targetState,
    confirmation,
    reason: action === 'switch' ? '超级管理员人工确认首批切换' : '来源中心单公司操作',
  }),
  onSuccess: async ({ migration }) => {
    await queryClient.invalidateQueries({ queryKey: ['managed-sources'] })
    ui.toast(`${migration.company_name} 已更新为${migrationStateLabel(migration.migration_state)}`)
  },
  onError: (error) => ui.toast(error instanceof Error ? error.message : '迁移状态更新失败'),
})

const runMigrationAction = (
  company: CompanySourceMigration,
  action: 'shadow' | 'ready' | 'switch' | 'pause' | 'legacy' | 'rollback',
  targetState?: 'LEGACY_ONLY' | 'FALLBACK_ACTIVE',
) => {
  let confirmation = ''
  if (action === 'switch') {
    confirmation = window.prompt(
      `首次切换必须人工确认。请输入完整公司名称：${company.company_name}`,
    ) || ''
    if (confirmation !== company.company_name) {
      if (confirmation) ui.toast('公司名称不一致，未执行切换')
      return
    }
  }
  migrationMutation.mutate({ company, action, targetState, confirmation })
}

const chooseImport = (source: ManagedSource) => {
  importingSource.value = source
  importFile.value = null
}

const closeImport = () => {
  if (importMutation.isPending.value) return
  importingSource.value = null
  importFile.value = null
}

const onImportFile = (event: Event) => {
  const file = (event.target as HTMLInputElement).files?.[0] || null
  if (!file) return
  const allowed = ['.json', '.csv', '.xlsx']
  if (!allowed.some((extension) => file.name.toLowerCase().endsWith(extension))) {
    ui.toast('只支持 JSON、CSV 或 XLSX 导出文件')
    return
  }
  if (file.size > 20 * 1024 * 1024) {
    ui.toast('导出文件不能超过 20MB')
    return
  }
  importFile.value = file
}

const closeAuthorization = () => {
  stopPolling()
  activeAuthorization.value = null
}

const toggleDraft = (source: ManagedSource) => {
  if (drafts[source.sourceId]) {
    delete drafts[source.sourceId]
  } else {
    draft(source)
  }
}

watch(
  () => [assetFilters.keyword, assetFilters.status, assetFilters.pageSize],
  () => { assetFilters.page = 1 },
)

onBeforeUnmount(stopPolling)
</script>

<template>
  <main class="sources-page">
    <section v-if="!isSuperadmin" class="forbidden">
      <ShieldCheck />
      <h1>仅指定治理管理员可访问</h1>
      <p>来源链接、授权会话和更新状态不会向普通管理员或用户公开。</p>
    </section>

    <template v-else>
      <header class="source-head">
        <div>
          <span>SUPERADMIN · SOURCE OPERATIONS</span>
          <h1>来源与授权中心</h1>
          <p>平台授权可以复用，但每张表必须分别通过访问验证和结构化快照验收。</p>
        </div>
        <aside>
          <CircleAlert />
          <strong>{{ coverage.snapshotHealthy }}/{{ coverage.registered }}</strong>
          <small>实时同步通过</small>
        </aside>
      </header>

      <section class="coverage-grid" aria-label="登录型来源监控覆盖情况">
        <article><strong>{{ coverage.registered }}/{{ coverage.registered }}</strong><span>来源已登记</span></article>
        <article><strong>{{ coverage.accessVerified }}/{{ coverage.registered }}</strong><span>逐表访问通过</span></article>
        <article><strong>{{ coverage.snapshotHealthy }}/{{ coverage.registered }}</strong><span>实时快照通过</span></article>
        <p>{{ coverage.definition }}</p>
      </section>

      <section class="ingestion-audit" aria-labelledby="ingestion-title">
        <header class="ingestion-head">
          <div>
            <span>INGESTION AUDIT · {{ ingestion?.registeredSources || 0 }} SOURCES</span>
            <h2 id="ingestion-title">数据到底去了哪里</h2>
            <p>来源原始行、去重招聘信息、已拆分岗位和用户可见岗位分开统计；来源失败不会删除历史记录。</p>
          </div>
          <small v-if="ingestion">刷新于 {{ formatTime(ingestion.generatedAt) }}</small>
        </header>
        <div class="ingestion-metrics">
          <article><Database /><strong>{{ formatNumber(ingestionTotals.rawRecords) }}</strong><span>来源结构化行</span></article>
          <article><Building2 /><strong>{{ formatNumber(ingestionTotals.companies) }}</strong><span>规范化去重公司</span></article>
          <article><BriefcaseBusiness /><strong>{{ formatNumber(ingestionTotals.recruitmentRecords) }}</strong><span>招聘信息</span></article>
          <article class="accent"><Layers3 /><strong>{{ formatNumber(ingestionTotals.activeVisibleRows) }}</strong><span>当前在招可见岗位</span></article>
        </div>
        <div class="ingestion-breakdown">
          <span>岗位库显示 {{ formatNumber(ingestionTotals.visibleRows) }} 条</span>
          <span>直接单岗位 {{ formatNumber(ingestionTotals.directJobs) }}</span>
          <span>已拆分岗位 {{ formatNumber(ingestionTotals.splitJobs) }}</span>
          <span>待细分合集 {{ formatNumber(ingestionTotals.pendingSplitRows) }}</span>
          <span>治理层未公开 {{ formatNumber(ingestionTotals.unpublishedRows) }}</span>
        </div>
        <div class="audit-table" role="table" aria-label="文档来源的结构化入库统计">
          <div class="audit-row audit-row-head" role="row">
            <span>来源</span><span>原始行 / 公司</span><span>单岗 · 合集 · 待整理</span><span>拆分 / 可见</span><span>状态</span>
          </div>
          <div v-for="source in ingestion?.sources || []" :key="source.sourceId" class="audit-row" role="row">
            <div>
              <strong>{{ source.name }}</strong>
              <small>{{ source.sourceId }}</small>
              <small v-if="source.companyLeadRecords" class="audit-observed">
                {{ formatNumber(source.companyLeadRecords) }} 条公司级招聘线索
              </small>
              <small v-if="source.observedRecordCount" class="audit-observed">
                Chrome 可见 {{ formatNumber(source.observedRecordCount) }} 条，待结构化
              </small>
              <small v-if="source.upstreamClaimedRecords" class="audit-claimed">
                上游声明 {{ formatNumber(source.upstreamClaimedRecords) }} 条，未计入库存
              </small>
            </div>
            <span>{{ formatNumber(source.rawRecords) }} / {{ formatNumber(source.companies) }}</span>
            <span>{{ formatNumber(source.atomicRecords) }} · {{ formatNumber(source.collectionRecords) }} · {{ formatNumber(source.unresolvedRecords) }}</span>
            <span>{{ formatNumber(source.splitOpenings) }} / {{ formatNumber(source.activeVisibleRows) }}</span>
            <b :class="source.state">{{ ingestionState(source.state, source.rawRecords) }}</b>
          </div>
        </div>
      </section>

      <section class="company-assets" aria-labelledby="company-assets-title">
        <header class="asset-head">
          <div>
            <span>COMPANY SOURCE MONITORING LIBRARY · {{ formatNumber(assetSummary.total) }}</span>
            <h2 id="company-assets-title">全部公司来源监控库</h2>
            <p>
              {{ formatNumber(assetSummary.current_assets) }} 家规范化公司已全部收录，按页加载仅为避免页面信息过载，不影响总量。
              每家公司保留表格来源与投递链接证据，官网或 ATS 验证成功后才自动轮询；上游表格清空不会删除历史资产。
            </p>
          </div>
          <button
            type="button"
            :disabled="discoveryMutation.isPending.value"
            @click="discoveryMutation.mutate()"
          >
            <LoaderCircle v-if="discoveryMutation.isPending.value" class="spin" />
            <RefreshCw v-else />
            {{ discoveryMutation.isPending.value ? '正在重建证据索引' : '刷新全部公司证据' }}
          </button>
        </header>
        <div class="asset-metrics">
          <article><Building2 /><strong>{{ formatNumber(assetSummary.current_assets) }}</strong><span>已收录公司</span></article>
          <article class="candidates"><Layers3 /><strong>{{ formatNumber(assetSummary.pending_candidate_evidence) }}</strong><span>待核实来源证据</span></article>
          <article class="verified"><ShieldCheck /><strong>{{ formatNumber(assetSummary.verified) }}</strong><span>已核实自动轮询</span></article>
          <article class="ats"><Activity /><strong>{{ formatNumber(assetSummary.ats_candidates) }}</strong><span>ATS 候选公司</span></article>
          <article class="evidence"><Link2 /><strong>{{ formatNumber(assetSummary.with_link_evidence) }}</strong><span>有链接证据公司</span></article>
          <article class="documents"><Database /><strong>{{ formatNumber(assetSummary.document_only) }}</strong><span>仅表格证据</span></article>
        </div>
        <div class="asset-toolbar">
          <label>
            <Search />
            <input
              v-model.trim="assetFilters.keyword"
              type="search"
              placeholder="搜索公司、域名或 ATS"
            />
          </label>
          <select v-model="assetFilters.status" aria-label="按核实状态筛选">
            <option value="">全部核实状态</option>
            <option value="verified">官方来源已核实</option>
            <option value="ats_candidate">ATS 待核实</option>
            <option value="link_candidate">链接待核实</option>
            <option value="document_only">仅有表格证据</option>
            <option value="historical_preserved">历史资产保留</option>
          </select>
          <select v-model.number="assetFilters.pageSize" aria-label="每页显示数量">
            <option :value="100">每页 100 家</option>
            <option :value="200">每页 200 家</option>
          </select>
          <small>
            本页 {{ formatNumber(companyAssets.length) }} 家 /
            筛选结果 {{ formatNumber(assetQuery.data.value?.total) }} 家 /
            共 {{ formatNumber(assetQuery.data.value?.totalPages) }} 页
          </small>
        </div>
        <div class="asset-table" role="table" aria-label="全部公司来源资产">
          <div class="asset-row asset-row-head" role="row">
            <span>公司与来源证据</span><span>核实状态</span><span>招聘记录</span><span>当前记录</span><span>独立岗位</span>
          </div>
          <div v-for="asset in companyAssets" :key="asset.company_id" class="asset-row" role="row">
            <div class="asset-company">
              <strong>{{ asset.company_name }}</strong>
              <small>
                {{ asset.best_evidence_domain || '尚无独立域名' }}
                · {{ asset.evidence_sources.join(' / ') || '历史来源' }}
              </small>
              <a
                v-if="asset.best_evidence_url"
                :href="asset.best_evidence_url"
                target="_blank"
                rel="noopener noreferrer"
              >
                <Link2 />核对证据页
              </a>
            </div>
            <div class="asset-state">
              <b :class="asset.official_source_status">
                {{ assetStatusLabel(asset.identity_status === 'historical_preserved' ? 'historical_preserved' : asset.official_source_status) }}
              </b>
              <small>{{ atsLabel(asset.detected_ats_type) }} · {{ formatNumber(asset.candidate_count) }} 个候选</small>
            </div>
            <span>{{ formatNumber(asset.recruitment_record_count) }}</span>
            <span>{{ formatNumber(asset.active_recruitment_count) }}</span>
            <span class="asset-open">{{ formatNumber(asset.current_open_job_count) }}</span>
          </div>
          <div v-if="assetQuery.isPending.value" class="registry-empty">正在读取全部公司来源资产…</div>
          <div v-else-if="!companyAssets.length" class="registry-empty">当前筛选条件下没有公司资产。</div>
        </div>
        <footer class="asset-pagination">
          <button
            type="button"
            aria-label="上一页"
            :disabled="assetFilters.page <= 1"
            @click="assetFilters.page -= 1"
          >
            <ChevronLeft />
          </button>
          <span>
            第 {{ assetQuery.data.value?.page || 1 }} /
            {{ assetQuery.data.value?.totalPages || 1 }} 页
          </span>
          <button
            type="button"
            aria-label="下一页"
            :disabled="assetFilters.page >= (assetQuery.data.value?.totalPages || 1)"
            @click="assetFilters.page += 1"
          >
            <ChevronRight />
          </button>
        </footer>
        <p class="registry-definition">{{ assetQuery.data.value?.definition }}</p>
      </section>

      <section class="fusion-audit" aria-labelledby="fusion-title">
        <header class="ingestion-head">
          <div>
            <span>JOB ASSET FUSION · SHADOW LAYER</span>
            <h2 id="fusion-title">岗位资产融合分析</h2>
            <p>{{ fusionQuery.data.value?.scope.message || '融合结果旁路保存，生产岗位读取保持不变。' }}</p>
          </div>
          <small v-if="fusionQuery.isFetching.value">正在刷新…</small>
        </header>
        <div class="ingestion-metrics">
          <article><Database /><strong>{{ formatNumber(fusion?.rawSourceRecords) }}</strong><span>原始来源记录</span></article>
          <article class="accent"><Layers3 /><strong>{{ formatNumber(fusion?.canonicalJobs) }}</strong><span>融合岗位资产</span></article>
          <article><Building2 /><strong>{{ formatNumber(fusion?.employerEntities) }}</strong><span>用人单位实体</span></article>
          <article><BriefcaseBusiness /><strong>{{ formatNumber(fusion?.qualityAB) }}</strong><span>A/B 可展示资产</span></article>
        </div>
        <div class="ingestion-breakdown">
          <span>来源批次 {{ formatNumber(fusion?.sourceImportBatches) }}</span>
          <span>字段补全 {{ formatNumber(fusion?.fieldEnrichmentCount) }}</span>
          <span>官方验证 {{ formatNumber(fusion?.officialVerificationCount) }}</span>
          <span>可能匹配待审 {{ formatNumber(fusion?.possibleJobMatches) }}</span>
          <span>待处理任务 {{ formatNumber(fusion?.pendingTasks) }}</span>
          <span>来源重叠率 {{ (fusion?.sourceOverlapRate || 0).toFixed(1) }}%</span>
        </div>
      </section>

      <section class="ownership-migration" aria-labelledby="ownership-migration-title">
        <header class="ownership-head">
          <div>
            <span>ZERO-DOWNTIME SOURCE OWNERSHIP · FIRST 20</span>
            <h2 id="ownership-migration-title">公司级双轨迁移</h2>
            <p>表格主轨持续服务，官方 ATS 只在后台影子同步。切换和回滚均以单家公司为单位，失败、空结果或骤降不会关闭岗位。</p>
          </div>
          <aside>
            <ShieldCheck />
            <strong>{{ formatNumber(migrationBatch?.companyCount) }} 家</strong>
            <small>首批影子名单</small>
          </aside>
        </header>
        <div class="ownership-metrics">
          <article class="legacy"><Database /><strong>{{ formatNumber(ownership?.legacyOnlyActiveJobs) }}</strong><span>表格维持岗位</span></article>
          <article class="shadow"><Layers3 /><strong>{{ formatNumber(ownership?.shadowSyncCompanies) }}</strong><span>影子同步公司</span></article>
          <article class="official"><Globe2 /><strong>{{ formatNumber(ownership?.officialControlledActiveJobs) }}</strong><span>官方可控岗位</span></article>
          <article class="fallback"><ShieldCheck /><strong>{{ ((ownership?.fallbackCoverageRate || 0) * 100).toFixed(1) }}%</strong><span>兜底覆盖率</span></article>
          <article class="dependency"><Link2 /><strong>{{ ((ownership?.externalDependencyRate || 0) * 100).toFixed(1) }}%</strong><span>外部表格依赖率</span></article>
          <article class="delta"><Activity /><strong>{{ migrationBatch?.effectiveJobDelta || 0 }}</strong><span>预计有效岗位变化</span></article>
        </div>
        <div class="ownership-guardrails">
          <span>骤降复核 {{ ((ownership?.thresholds.dropReviewRatio || 0) * 100).toFixed(0) }}%</span>
          <span>转待切换需连续成功 {{ ownership?.thresholds.completeSuccessesForReady || 0 }} 次</span>
          <span>连续缺失 {{ ownership?.thresholds.completeAbsencesForClose || 0 }} 次才可关岗</span>
          <span>最近有效快照保留 {{ ownership?.thresholds.lastGoodMaxAgeHours || 0 }} 小时</span>
        </div>
        <div class="migration-table" role="table" aria-label="首批公司双轨迁移状态">
          <div class="migration-row migration-row-head" role="row">
            <span>公司 / 官方来源</span><span>迁移状态</span><span>表格 / 官方 / 匹配</span><span>质量门槛</span><span>异常保护</span><span>单公司操作</span>
          </div>
          <div v-for="company in migrations" :key="company.company_id" class="migration-row" role="row">
            <div class="migration-company">
              <strong>{{ company.company_name }}</strong>
              <small>{{ atsLabel(company.ats_type || '') }} · {{ company.company_domain || company.official_source_id }}</small>
            </div>
            <div class="migration-state">
              <b :class="company.migration_state.toLowerCase()">{{ migrationStateLabel(company.migration_state) }}</b>
              <small>连续完整成功 {{ company.consecutive_complete_successes || 0 }} 次</small>
            </div>
            <div class="migration-counts">
              <strong>{{ formatNumber(company.legacy_job_count) }} / {{ formatNumber(company.official_job_count) }} / {{ formatNumber(company.matched_count) }}</strong>
              <small>仅表格 {{ formatNumber(company.legacy_only_count) }} · 仅官方 {{ formatNumber(company.official_only_count) }} · 重复 {{ formatNumber(company.duplicate_count) }}</small>
            </div>
            <div class="migration-quality">
              <strong>字段 {{ ((company.field_completeness || 0) * 100).toFixed(0) }}% · 匹配 {{ ((company.match_rate || 0) * 100).toFixed(0) }}%</strong>
              <small :class="{ ready: company.readiness.eligible }">
                {{ company.readiness.eligible ? '全部门槛已通过' : readinessReasonLabel(company.readiness.reasons[0] || '') }}
              </small>
            </div>
            <div class="migration-health">
              <strong>{{ healthLabel(company.health_status || 'not_run') }}</strong>
              <small>{{ formatTime(company.last_complete_success_at) }}</small>
            </div>
            <div class="migration-actions">
              <button
                v-if="company.migration_state === 'LEGACY_ONLY'"
                type="button"
                :disabled="migrationMutation.isPending.value"
                @click="runMigrationAction(company, 'shadow')"
              >进入影子</button>
              <button
                v-if="company.migration_state === 'SHADOW_SYNC'"
                type="button"
                :disabled="!company.readiness.eligible || migrationMutation.isPending.value"
                @click="runMigrationAction(company, 'ready')"
              >标记待切换</button>
              <button
                v-if="company.migration_state === 'READY_TO_SWITCH'"
                class="switch"
                type="button"
                :disabled="migrationMutation.isPending.value"
                @click="runMigrationAction(company, 'switch')"
              >人工切换</button>
              <button
                v-if="['OFFICIAL_PRIMARY', 'FALLBACK_ACTIVE', 'ROLLBACK_REQUIRED'].includes(company.migration_state)"
                class="rollback"
                type="button"
                :disabled="migrationMutation.isPending.value"
                @click="runMigrationAction(company, 'rollback', 'LEGACY_ONLY')"
              >回滚表格主轨</button>
              <button
                v-if="company.migration_state === 'OFFICIAL_PRIMARY'"
                type="button"
                :disabled="migrationMutation.isPending.value"
                @click="runMigrationAction(company, 'rollback', 'FALLBACK_ACTIVE')"
              >启用兜底</button>
            </div>
          </div>
          <div v-if="!migrations.length" class="migration-empty">正式库尚未应用首批迁移；旧表格和岗位展示保持不变。</div>
        </div>
      </section>

      <section class="registry-audit" aria-labelledby="registry-title">
        <header class="registry-head">
          <div>
            <span>VERIFIED POLLING SOURCES · {{ companySources.length }}</span>
            <h2 id="registry-title">已核实自动轮询来源</h2>
            <p>这是全部公司来源监控库中已经通过官网或 ATS 验证的可执行子集；待核实公司仍在上方完整保留，不会被误算为已接通。</p>
          </div>
          <div class="registry-tools">
            <div class="registry-summary">
              <Activity />
              <strong>{{ consistency?.ok ? '口径一致' : '需要检查' }}</strong>
              <small>{{ formatNumber(consistency?.companyCatalog.activeCompanies) }} 家活跃公司</small>
            </div>
            <button type="button" :disabled="monitorMutation.isPending.value" @click="monitorMutation.mutate()">
              <LoaderCircle v-if="monitorMutation.isPending.value" class="spin" />
              <RefreshCw v-else />
              {{ monitorMutation.isPending.value ? '正在轮询全部来源' : '轮询全部来源' }}
            </button>
          </div>
        </header>
        <div class="registry-metrics">
          <article><Globe2 /><strong>{{ formatNumber(consistency?.sourceRegistry.registeredSources) }}</strong><span>已登记来源</span></article>
          <article><HeartPulse /><strong>{{ formatNumber(consistency?.sourceRegistry.activeRowsAcrossSources) }}</strong><span>来源当前在招</span></article>
          <article><BriefcaseBusiness /><strong>{{ formatNumber(consistency?.companyCatalog.activeJobRows) }}</strong><span>公司库当前在招</span></article>
          <article class="registry-check"><strong>{{ consistency?.checks.jobCompanyActiveRows?.difference || 0 }}</strong><span>岗位库与公司库差异</span></article>
        </div>
        <div class="company-visibility-flow" aria-label="公司从来源记录到岗位库的分层">
          <div><small>来源中的公司实体</small><strong>{{ formatNumber(companyVisibility?.sourceCompanyEntities) }}</strong></div>
          <i aria-hidden="true">→</i>
          <div><small>仍有招聘记录</small><strong>{{ formatNumber(companyVisibility?.activeRecruitmentCompanies) }}</strong></div>
          <i aria-hidden="true">→</i>
          <div class="published"><small>已有明确独立岗位</small><strong>{{ formatNumber(companyVisibility?.visibleCompanies) }}</strong></div>
          <p><b>{{ formatNumber(companyVisibility?.governanceOnlyActiveCompanies) }}</b> 家仍在治理层：上游尚未给出可核验岗位名或安全拆分证据，记录保留但不向用户展示虚构岗位。</p>
        </div>
        <div class="orchestration-strip" aria-label="来源调度状态">
          <span><strong>{{ formatNumber(orchestration?.enabled) }}</strong> 已启用</span>
          <span><strong>{{ formatNumber(orchestration?.runnable) }}</strong> 可直接轮询</span>
          <span><strong>{{ formatNumber(orchestration?.due) }}</strong> 已到计划时间</span>
          <span><strong>{{ formatNumber(orchestration?.retryScheduled) }}</strong> 等待重试</span>
          <span><strong>{{ formatNumber(orchestration?.adapterPending) }}</strong> 等待适配器</span>
        </div>
        <div class="registry-table" role="table" aria-label="公司来源注册表">
          <div class="registry-row registry-row-head" role="row">
            <span>公司 / ATS</span><span>接入与健康</span><span>招聘信息</span><span>独立岗位</span><span>当前在招</span><span>最近成功</span>
          </div>
          <div v-for="source in companySources" :key="source.source_id" class="registry-row" role="row">
            <div class="registry-company">
              <strong>{{ source.company_name }}</strong>
              <small>{{ atsLabel(source.ats_type) }} · {{ source.tenant_key || source.company_domain }}</small>
            </div>
            <div class="registry-state">
              <b :class="source.state">{{ healthLabel(source.state) }}</b>
              <small>{{ processingLabel(source.processing_status) }} · {{ source.review_status === 'verified' ? '已审核' : '待审核' }}</small>
            </div>
            <span>{{ formatNumber(source.recruitmentRecords || source.last_recruitment_count) }}</span>
            <span>{{ formatNumber(source.independentJobCount || source.last_independent_job_count) }}</span>
            <span class="registry-active">{{ formatNumber(source.activeVisibleRows) }}</span>
            <span class="registry-time">{{ formatTime(source.lastSuccessAt || source.last_success_at) }}<small v-if="source.retry_after_at">重试 {{ formatTime(source.retry_after_at) }}</small></span>
          </div>
          <div v-if="!companySources.length" class="registry-empty">尚未登记企业来源。先运行来源发现或审核候选来源。</div>
        </div>
        <p class="registry-definition">{{ orchestration?.definition || consistency?.definition }}</p>
      </section>

      <section class="security-note">
        <KeyRound />
        <div>
          <strong>扫码优先；飞书可使用一次性短信验证</strong>
          <p>{{ query.data.value?.security.message }}</p>
        </div>
      </section>

      <section class="monitoring-path" aria-label="来源监控方式">
        <article>
          <span>01</span>
          <strong>发起平台授权</strong>
          <p>点击 WPS、腾讯文档或飞书的授权按钮，服务器生成 10 分钟临时登录页。</p>
        </article>
        <article>
          <span>02</span>
          <strong>扫码或短信确认</strong>
          <p>飞书验证码仅加密转发给当前浏览器，不写数据库和日志，用后立即销毁。</p>
        </article>
        <article>
          <span>03</span>
          <strong>定时验证与增量同步</strong>
          <p>授权失效会明确告警；失败时保留历史岗位，不把空结果误判成岗位下线。</p>
        </article>
      </section>

      <section
        v-if="query.data.value && !query.data.value.authorizationRuntime.available"
        class="runtime-warning"
      >
        <ShieldOff />
        <div>
          <strong>当前预览服务尚未启用云端授权运行时</strong>
          <p>生产环境配置独立加密密钥并安装 Chromium 后，下面的“扫码重新授权”按钮才会启用。本机授权桥仍可继续上传快照。</p>
        </div>
      </section>

      <SkeletonList v-if="query.isPending.value" />
      <ErrorState
        v-else-if="query.isError.value"
        :error="query.error.value"
        @retry="query.refetch()"
      />

      <div v-else class="source-sections">
        <section class="authorization-section" aria-labelledby="authorization-management-title">
          <header class="section-heading">
            <div>
              <span>AUTHORIZATION</span>
              <h2 id="authorization-management-title">需要授权</h2>
            </div>
            <em>{{ groups.length }} 个平台 · {{ groups.reduce((total, group) => total + group.sources.length, 0) }} 张表</em>
          </header>
          <div class="provider-list">
            <article v-for="group in groups" :key="group.provider" class="provider-card">
          <header class="provider-head">
            <span class="source-icon"><CloudCog /></span>
            <div>
              <small>授权范围 · {{ group.sources.length }} 个表格</small>
              <h2>{{ providerLabel(group.provider) }}</h2>
              <p>
                最近验证 {{ formatTime(group.sources[0]?.providerLastVerifiedAt) }}
                · 最近成功快照 {{ formatTime(group.sources[0]?.lastSuccessAt) }}
              </p>
            </div>
            <em :class="group.sources[0]?.providerCredentialState">
              {{ stateLabel(group.sources[0]) }}
            </em>
            <div class="provider-actions">
              <button
                class="authorize"
                type="button"
                :disabled="!query.data.value?.authorizationRuntime.available || startMutation.isPending.value"
                @click="startMutation.mutate(group.sources[0])"
              >
                <LoaderCircle v-if="startMutation.isPending.value" class="spin" />
                <QrCode v-else />
                {{ group.sources[0]?.providerCredentialState === 'healthy' ? '重新授权' : '扫码授权' }}
              </button>
              <button
                v-if="group.sources[0]?.providerCredentialState === 'healthy'"
                class="revoke"
                type="button"
                :disabled="revokeMutation.isPending.value"
                @click="revokeMutation.mutate(group.sources[0].sourceId)"
              >
                撤销
              </button>
            </div>
          </header>

          <div class="source-table" role="table" :aria-label="`${providerLabel(group.provider)}来源`">
            <div class="source-row source-row-head" role="row">
              <span role="columnheader">来源</span>
              <span role="columnheader">岗位 · 公司</span>
              <span role="columnheader">最近同步</span>
              <span role="columnheader">访问与快照</span>
              <span role="columnheader">操作</span>
            </div>
            <div v-for="source in group.sources" :key="source.sourceId" class="source-row" role="row">
              <div role="cell">
                <strong>{{ source.name }}</strong>
                <small>{{ source.sourceUrl }}</small>
              </div>
              <div role="cell" class="source-counts">
                <strong>{{ formatNumber(source.jobCount) }} 岗位</strong>
                <small>{{ formatNumber(source.companyCount) }} 家公司 · {{ formatNumber(source.recordCount) }} 条历史记录</small>
                <small v-if="source.companyLeadCount">
                  {{ formatNumber(source.companyLeadCount) }} 条公司级招聘线索，等待明确岗位
                </small>
                <small v-if="source.observedRecordCount">
                  Chrome 已见 {{ formatNumber(source.observedRecordCount) }} 条上游记录，待结构化入库
                </small>
                <small v-if="source.upstreamClaimedRecords">
                  上游声明 {{ formatNumber(source.upstreamClaimedRecords) }} 条 · {{ source.accessibleScope }}
                </small>
              </div>
              <span role="cell">{{ formatTime(source.lastSuccessAt) }}</span>
              <span role="cell" class="row-state">
                <b :class="source.accessState">{{ accessLabel(source) }}</b>
                <small>{{ snapshotLabel(source) }}</small>
              </span>
              <div class="source-row-actions">
                <button type="button" @click="chooseImport(source)">导入</button>
                <button type="button" @click="toggleDraft(source)">
                  {{ drafts[source.sourceId] ? '收起' : '设置' }}
                </button>
              </div>
              <div v-if="drafts[source.sourceId]" class="source-settings">
                <label>
                  来源地址
                  <input v-model="draft(source).sourceUrl" type="url" />
                </label>
                <label>
                  授权状态
                  <select v-model="draft(source).authState">
                    <option value="healthy">正常</option>
                    <option value="reauth_required">需要重新授权</option>
                    <option value="invalid">链接失效</option>
                    <option value="unknown">待确认</option>
                  </select>
                </label>
                <label>
                  处理备注
                  <input v-model="draft(source).operatorNote" placeholder="记录链接更换或异常原因" />
                </label>
                <button
                  class="save"
                  type="button"
                  :disabled="saveMutation.isPending.value"
                  @click="saveMutation.mutate(source)"
                >
                  <Save />保存
                </button>
              </div>
            </div>
              </div>
            </article>
          </div>
        </section>

        <section class="public-monitoring-section" aria-labelledby="public-monitoring-title">
          <header class="section-heading public-heading">
            <div>
              <span>PUBLIC MONITORING</span>
              <h2 id="public-monitoring-title">免授权公开监控</h2>
            </div>
            <em>{{ directSources.length }} 个来源</em>
          </header>
          <article class="provider-card direct-card">
            <header class="provider-head">
              <span class="source-icon"><RefreshCw /></span>
              <div>
                <small>无需登录 · {{ directSources.length }} 个来源</small>
                <h2>公开官网、ATS 与文档</h2>
                <p>服务器按计划直接读取，来源失败时不影响登录型表格和历史岗位；公司级线索与明确岗位分开统计。</p>
              </div>
              <em class="healthy">公开监控</em>
            </header>
            <div class="source-table direct-source-table" role="table" aria-label="公开官网、ATS 与文档来源">
              <div class="source-row source-row-head" role="row">
                <span role="columnheader">来源</span>
                <span role="columnheader">岗位 · 公司</span>
                <span role="columnheader">最近同步</span>
                <span role="columnheader">监控状态</span>
                <span role="columnheader">权限</span>
              </div>
              <div v-for="source in directSources" :key="source.sourceId" class="source-row" role="row">
                <div role="cell">
                  <strong>{{ source.name }}</strong>
                  <small>{{ source.sourceUrl }}</small>
                </div>
                <div role="cell" class="source-counts">
                  <strong>{{ formatNumber(source.jobCount) }} 岗位</strong>
                  <small>{{ formatNumber(source.companyCount) }} 家公司 · {{ formatNumber(source.recordCount) }} 条历史记录</small>
                  <small v-if="source.companyLeadCount">
                    {{ formatNumber(source.companyLeadCount) }} 条公司级招聘线索，未冒充岗位
                  </small>
                </div>
                <span role="cell">{{ formatTime(source.lastSuccessAt) }}</span>
                <span role="cell" class="row-state">
                  <b :class="source.state">{{ source.state === 'live_ok' ? '实时同步' : ingestionState(source.state, source.recordCount) }}</b>
                  <small>{{ source.state === 'live_ok' ? '匿名访问已验证' : '连接待验证' }} · {{ snapshotLabel(source) }}</small>
                </span>
                <button
                  v-if="source.publicBrowserCapture"
                  class="direct-capture"
                  type="button"
                  :disabled="publicCaptureMutation.isPending.value"
                  @click="publicCaptureMutation.mutate(source.sourceId)"
                >
                  <LoaderCircle v-if="capturingSourceId === source.sourceId" class="spin" />
                  <RefreshCw v-else />
                  {{ capturingSourceId === source.sourceId ? '采集中' : '立即采集' }}
                </button>
                <span v-else role="cell" class="direct-permission">公开读取</span>
              </div>
            </div>
          </article>
        </section>
      </div>
    </template>

    <div
      v-if="activeAuthorization"
      class="authorization-layer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="authorization-title"
    >
      <section class="authorization-dialog">
        <button class="dialog-close" type="button" aria-label="关闭授权窗口" @click="closeAuthorization">
          <X />
        </button>
        <span class="dialog-kicker">SECURE AUTHORIZATION</span>
        <h2 id="authorization-title">
          {{ providerLabel(activeAuthorization.provider) }}
          {{ activeAuthorization.interactionMode === 'feishu_sms' ? '手机验证' : '扫码授权' }}
        </h2>
        <p v-if="activeAuthorization.interactionMode === 'feishu_sms'">
          飞书当前要求手机号验证码。信息只加密转发给本次隔离浏览器，不会写入数据库或日志。
        </p>
        <p v-else>请只在下方平台官方页面扫码或确认登录。二维码约 10 分钟后失效。</p>

        <div v-if="activeAuthorization.status === 'authorized'" class="authorization-success">
          <CheckCircle2 />
          <strong>授权完成</strong>
          <span>加密会话已保存，服务器会在下一轮验证全部同平台表格。</span>
        </div>
        <div v-else-if="['failed', 'expired', 'cancelled'].includes(activeAuthorization.status)" class="authorization-failed">
          <CircleAlert />
          <strong>{{ activeAuthorization.status === 'expired' ? '授权已过期' : '授权未完成' }}</strong>
          <span>{{ activeAuthorization.lastError || '请关闭后重新发起授权' }}</span>
        </div>
        <div v-else class="qr-stage">
          <img
            v-if="activeAuthorization.screenshotAvailable"
            :src="sourceAuthorizationScreenshot(activeAuthorization.sessionId, screenshotVersion)"
            alt="第三方文档平台登录二维码"
          />
          <div v-else class="qr-loading">
            <LoaderCircle class="spin" />
            <span>正在打开平台官方登录页…</span>
          </div>
          <small>状态：{{ activeAuthorization.status === 'starting' ? '正在启动' : '等待扫码确认' }}</small>
        </div>

        <section
          v-if="activeAuthorization.interactionMode === 'feishu_sms'
            && ['starting', 'awaiting_scan'].includes(activeAuthorization.status)"
          class="sms-panel"
        >
          <label>
            飞书绑定手机号
            <span>
              <input
                v-model="feishuPhone"
                inputmode="tel"
                autocomplete="tel"
                placeholder="请输入手机号"
              />
              <button
                type="button"
                :disabled="inputMutation.isPending.value || !/^\+?\d{6,20}$/.test(feishuPhone.replace(/[\s-]/g, ''))"
                @click="inputMutation.mutate({ kind: 'phone', value: feishuPhone })"
              >
                获取验证码
              </button>
            </span>
          </label>
          <label>
            短信验证码
            <span>
              <input
                v-model="feishuCode"
                inputmode="numeric"
                autocomplete="one-time-code"
                maxlength="8"
                placeholder="4–8 位验证码"
              />
              <button
                type="button"
                :disabled="inputMutation.isPending.value || !/^\d{4,8}$/.test(feishuCode)"
                @click="inputMutation.mutate({ kind: 'sms_code', value: feishuCode })"
              >
                确认登录
              </button>
            </span>
          </label>
          <small>验证码最多保留 90 秒，浏览器读取后立即删除。</small>
        </section>

        <footer>
          <span>不会保存密码 · 会话独立加密 · 全程写入审计日志</span>
          <button
            v-if="['starting', 'awaiting_scan'].includes(activeAuthorization.status)"
            type="button"
            :disabled="cancelMutation.isPending.value"
            @click="cancelMutation.mutate(activeAuthorization.sessionId)"
          >
            取消授权
          </button>
          <button v-else type="button" @click="closeAuthorization">完成</button>
        </footer>
      </section>
    </div>

    <div
      v-if="importingSource"
      class="authorization-layer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="source-import-title"
      @click.self="closeImport"
    >
      <section class="authorization-dialog import-dialog">
        <button class="dialog-close" type="button" aria-label="关闭导入窗口" @click="closeImport"><X /></button>
        <span class="dialog-kicker">AUTHORIZED EXPORT IMPORT</span>
        <h2 id="source-import-title">导入 {{ importingSource.name }}</h2>
        <p>上传已登录后导出的真实 JSON、CSV 或 XLSX。系统只保留结构化岗位与审计结果，不保存原始导出文件或第三方登录凭据。</p>
        <label class="export-picker">
          <input type="file" accept=".json,.csv,.xlsx,application/json,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" @change="onImportFile" />
          <Database />
          <strong>{{ importFile?.name || '选择真实表格导出文件' }}</strong>
          <small>{{ importFile ? `${(importFile.size / 1024 / 1024).toFixed(2)} MB` : '支持 JSON、CSV、XLSX，最大 20MB' }}</small>
        </label>
        <footer>
          <span>导入后更新来源轨迹、变化审计和岗位库；空结果及大幅骤降会自动隔离。</span>
          <button type="button" :disabled="!importFile || importMutation.isPending.value" @click="importMutation.mutate()">
            {{ importMutation.isPending.value ? '正在结构化入库' : '开始入库' }}
          </button>
        </footer>
      </section>
    </div>
  </main>
</template>

<style scoped>
.sources-page{width:min(1320px,100%);margin:auto;padding:20px 24px 90px}.source-head{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:25px 27px;border:1px solid var(--border);border-radius:17px;background:linear-gradient(125deg,var(--primary-soft),var(--surface) 52%,var(--orange-soft));box-shadow:var(--shadow)}.source-head span,.dialog-kicker{color:var(--primary);font-size:10px;font-weight:900;letter-spacing:.14em}.source-head h1{margin:4px 0;font-size:27px}.source-head p{margin:0;color:var(--text-secondary)}.source-head aside{min-width:145px;display:grid;grid-template-columns:auto 1fr;align-items:center;gap:2px 9px;padding:14px;border-radius:13px;background:var(--glass-bg-strong);color:var(--warning);box-shadow:var(--glass-shadow)}.source-head aside svg{grid-row:1/3}.source-head aside strong{font-size:25px}.source-head aside small{color:var(--text-muted)}.security-note,.runtime-warning{display:flex;gap:10px;margin:12px 0;padding:14px 16px;border:1px solid color-mix(in srgb,var(--teal) 25%,var(--border));border-radius:12px;background:var(--teal-soft);color:var(--teal)}.security-note p,.runtime-warning p{margin:2px 0 0;color:var(--text-secondary);font-size:11px}.runtime-warning{border-color:color-mix(in srgb,var(--warning) 30%,var(--border));background:var(--warning-soft);color:var(--warning)}.monitoring-path{display:grid;grid-template-columns:repeat(3,1fr);gap:9px;margin:0 0 12px}.monitoring-path article{padding:14px 15px;border:1px solid var(--border);border-radius:12px;background:var(--surface);box-shadow:var(--shadow-sm)}.monitoring-path span{display:block;color:var(--orange);font-size:10px;font-weight:850;letter-spacing:.08em}.monitoring-path strong{display:block;margin-top:3px;color:var(--text-primary);font-size:13px}.monitoring-path p{margin:4px 0 0;color:var(--text-muted);font-size:11px;line-height:1.55}.source-sections{display:grid;gap:18px}.section-heading{display:flex;align-items:end;justify-content:space-between;gap:14px;margin:0 2px 9px}.section-heading span{color:var(--primary);font-size:9px;font-weight:900;letter-spacing:.12em}.section-heading h2{margin:2px 0 0;font-size:18px}.section-heading em{padding:5px 8px;border-radius:6px;background:var(--primary-soft);color:var(--primary);font-size:9px;font-style:normal;font-weight:850}.public-heading span,.public-heading em{color:var(--teal)}.public-heading em{background:var(--teal-soft)}.provider-list{display:grid;gap:12px}.provider-card{overflow:hidden;border:1px solid var(--border);border-radius:14px;background:var(--surface);box-shadow:var(--shadow-sm)}.provider-head{display:grid;grid-template-columns:44px minmax(0,1fr) auto auto;align-items:center;gap:12px;padding:17px 18px;border-bottom:1px solid var(--border);background:linear-gradient(110deg,var(--surface),var(--surface-subtle))}.source-icon{width:44px;height:44px;display:grid;place-items:center;border-radius:11px;background:var(--primary-soft);color:var(--primary)}.provider-head h2{margin:1px 0;font-size:17px}.provider-head small{color:var(--orange);font-size:9px;font-weight:800;letter-spacing:.06em}.provider-head p{margin:0;color:var(--text-muted);font-size:10px}.provider-head>em{padding:6px 9px;border-radius:7px;background:var(--surface-subtle);color:var(--text-secondary);font-size:10px;font-style:normal;font-weight:800}.provider-head>em.healthy{background:var(--success-soft);color:var(--success)}.provider-head>em.reauth_required{background:var(--warning-soft);color:var(--warning)}.provider-actions,.source-row-actions{display:flex;gap:6px}.provider-actions button,.source-row-actions button,.authorization-dialog footer button{min-height:42px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text-secondary);font-size:10px;font-weight:800}.provider-actions .authorize{display:flex;align-items:center;gap:6px;padding:0 13px;border-color:color-mix(in srgb,var(--primary) 30%,var(--border));background:var(--primary);color:var(--on-primary)}.provider-actions .authorize svg{width:16px}.provider-actions button:disabled,.source-row-actions button:disabled{cursor:not-allowed;opacity:.45}.provider-actions .revoke{padding:0 10px;color:var(--danger)}.source-table{display:grid}.source-row{display:grid;grid-template-columns:minmax(260px,2fr) 100px 150px 120px auto;align-items:center;gap:10px;min-height:58px;padding:8px 18px;border-top:1px solid var(--border)}.source-row-head{min-height:34px;border-top:0;background:var(--surface-subtle);color:var(--text-muted);font-size:9px;font-weight:800}.source-row>div:first-child{min-width:0;display:grid}.source-row strong{font-size:11px}.source-row small{overflow:hidden;color:var(--text-muted);font-size:9px;text-overflow:ellipsis;white-space:nowrap}.source-row>span{color:var(--text-secondary);font-size:10px}.source-row .row-state{color:var(--primary);font-weight:750}.source-row-actions{justify-content:flex-end}.source-row-actions button{min-width:48px;padding:0 8px}.source-settings{grid-column:1/-1;display:grid!important;grid-template-columns:minmax(240px,1.5fr) 170px minmax(220px,1fr) auto;gap:9px;padding:12px 0 5px;border-top:1px dashed var(--border)}label{display:grid;gap:5px;color:var(--text-muted);font-size:9px}input,select{min-height:42px;padding:0 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle);color:var(--text-primary)}.source-settings .save{min-height:42px;align-self:end;display:flex;align-items:center;gap:5px;padding:0 13px;border:0;border-radius:8px;background:var(--primary);color:var(--on-primary);font-weight:800}.source-settings .save svg{width:15px}.direct-card .provider-head{border-bottom:0}.authorization-layer{position:fixed;z-index:120;inset:0;display:grid;place-items:center;padding:18px;background:rgba(18,22,32,.55);backdrop-filter:blur(8px)}.authorization-dialog{position:relative;width:min(620px,100%);padding:28px;border:1px solid var(--border);border-radius:18px;background:var(--surface);box-shadow:var(--shadow-lg)}.dialog-close{position:absolute;top:12px;right:12px;width:44px;height:44px;display:grid;place-items:center;border:0;border-radius:9px;background:var(--surface-subtle);color:var(--text-muted)}.authorization-dialog h2{margin:5px 0 3px;font-size:24px}.authorization-dialog>p{margin:0 0 16px;color:var(--text-secondary);font-size:11px}.qr-stage{display:grid;justify-items:center;gap:8px;min-height:390px;padding:14px;border:1px solid var(--border);border-radius:13px;background:var(--surface-subtle)}.qr-stage img{width:100%;height:340px;object-fit:contain;border-radius:9px;background:white}.qr-stage small{color:var(--text-muted)}.qr-loading{display:grid;place-content:center;justify-items:center;gap:12px;min-height:330px;color:var(--primary)}.qr-loading svg{width:34px;height:34px}.authorization-success,.authorization-failed{min-height:260px;display:grid;place-content:center;justify-items:center;gap:7px;border-radius:13px;background:var(--success-soft);color:var(--success);text-align:center}.authorization-success svg,.authorization-failed svg{width:52px;height:52px}.authorization-success span,.authorization-failed span{max-width:360px;color:var(--text-secondary);font-size:11px}.authorization-failed{background:var(--warning-soft);color:var(--warning)}.authorization-dialog footer{display:flex;align-items:center;justify-content:space-between;gap:15px;margin-top:15px}.authorization-dialog footer span{color:var(--text-muted);font-size:9px}.authorization-dialog footer button{padding:0 14px;background:var(--primary);color:var(--on-primary)}.export-picker{min-height:168px;display:grid;place-content:center;justify-items:center;gap:7px;padding:20px;border:1px dashed color-mix(in srgb,var(--primary) 42%,var(--border));border-radius:12px;background:var(--surface-subtle);cursor:pointer;text-align:center}.export-picker input{position:absolute;width:1px;height:1px;opacity:0}.export-picker svg{color:var(--primary)}.export-picker strong{font-size:12px}.export-picker small{color:var(--text-muted);font-size:9px}.spin{animation:spin 1s linear infinite}.forbidden{min-height:55vh;display:grid;place-content:center;justify-items:center;text-align:center}.forbidden svg{color:var(--primary)}.forbidden h1{margin:10px 0 0}.forbidden p{color:var(--text-muted)}@keyframes spin{to{transform:rotate(360deg)}}@media(prefers-reduced-motion:reduce){.spin{animation:none}}
.coverage-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:12px 0}.coverage-grid article{display:flex;align-items:baseline;gap:8px;padding:12px 14px;border:1px solid var(--border);border-radius:11px;background:var(--surface)}.coverage-grid strong{font-size:20px;color:var(--primary)}.coverage-grid span,.coverage-grid p{color:var(--text-muted);font-size:10px}.coverage-grid p{grid-column:1/-1;margin:0;padding:0 3px}.row-state{display:grid;gap:3px}.row-state b{font-size:10px;color:var(--warning)}.row-state b.accessible{color:var(--success)}.row-state b.error{color:var(--danger)}.row-state small{font-size:9px!important}.sms-panel{display:grid;gap:10px;margin-top:12px;padding:14px;border:1px solid color-mix(in srgb,var(--primary) 25%,var(--border));border-radius:12px;background:var(--primary-soft)}.sms-panel label{font-size:10px;font-weight:750;color:var(--text-secondary)}.sms-panel label>span{display:grid;grid-template-columns:1fr auto;gap:7px}.sms-panel button{min-width:104px;min-height:42px;border:0;border-radius:8px;background:var(--primary);color:var(--on-primary);font-weight:800}.sms-panel button:disabled{opacity:.45}.sms-panel>small{color:var(--text-muted);font-size:9px}
.ingestion-audit{margin:12px 0;padding:18px;border:1px solid color-mix(in srgb,var(--violet) 20%,var(--border));border-radius:14px;background:linear-gradient(120deg,color-mix(in srgb,var(--violet-soft) 66%,var(--surface)),var(--surface) 55%);box-shadow:var(--shadow-sm)}.ingestion-head{display:flex;align-items:flex-start;justify-content:space-between;gap:18px}.ingestion-head span{color:var(--violet);font-size:9px;font-weight:900;letter-spacing:.12em}.ingestion-head h2{margin:3px 0 4px;font-size:19px}.ingestion-head p{margin:0;color:var(--text-secondary);font-size:10px;line-height:1.5}.ingestion-head>small{color:var(--text-muted);font-size:9px;white-space:nowrap}.ingestion-metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:14px 0 9px}.ingestion-metrics article{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:0 8px;padding:11px 12px;border:1px solid var(--border);border-radius:10px;background:var(--surface)}.ingestion-metrics article svg{grid-row:1/3;color:var(--teal)}.ingestion-metrics article strong{font-size:20px;line-height:1;color:var(--text-primary)}.ingestion-metrics article span{color:var(--text-muted);font-size:9px}.ingestion-metrics article.accent{border-color:color-mix(in srgb,var(--orange) 30%,var(--border));background:var(--orange-soft)}.ingestion-metrics article.accent svg,.ingestion-metrics article.accent strong{color:var(--orange)}.ingestion-breakdown{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}.ingestion-breakdown span{padding:4px 7px;border-radius:5px;background:var(--surface-subtle);color:var(--text-secondary);font-size:9px}.audit-table{overflow:hidden;border:1px solid var(--border);border-radius:10px;background:var(--surface)}.audit-row{display:grid;grid-template-columns:minmax(220px,1.5fr) minmax(110px,.7fr) minmax(150px,1fr) minmax(100px,.7fr) 84px;align-items:center;gap:9px;min-height:47px;padding:7px 11px;border-top:1px solid var(--border);font-size:10px}.audit-row:first-child{border-top:0}.audit-row-head{min-height:32px;background:var(--surface-subtle);color:var(--text-muted);font-size:9px;font-weight:800}.audit-row>div{display:grid;min-width:0}.audit-row strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.audit-row small{color:var(--text-muted);font-size:8px}.audit-row small.audit-observed{color:var(--teal)}.audit-row small.audit-claimed{color:var(--orange)}.audit-row>b{padding:4px 5px;border-radius:5px;background:var(--surface-subtle);color:var(--text-secondary);font-size:9px;font-weight:750;text-align:center}.audit-row>b.baseline_loaded,.audit-row>b.live_ok,.audit-row>b.live_baseline{background:var(--success-soft);color:var(--success)}.audit-row>b.unavailable,.audit-row>b.empty_suspicious,.audit-row>b.quarantine{background:var(--warning-soft);color:var(--warning)}.audit-row>b.error{background:var(--danger-soft);color:var(--danger)}
.source-counts{display:grid;gap:2px;min-width:0}.source-counts strong{color:var(--text-primary);font-size:10px}.source-counts small{font-size:8px}.direct-permission{padding:4px 7px;border-radius:5px;background:var(--teal-soft);color:var(--teal)!important;font-size:9px!important;font-weight:800!important;text-align:center}
.company-assets{margin:12px 0;padding:18px;border:1px solid color-mix(in srgb,var(--orange) 24%,var(--border));border-radius:14px;background:linear-gradient(118deg,color-mix(in srgb,var(--orange-soft) 58%,var(--surface)),var(--surface) 48%,color-mix(in srgb,var(--violet-soft) 34%,var(--surface)));box-shadow:var(--shadow-sm)}.asset-head{display:flex;align-items:flex-start;justify-content:space-between;gap:18px}.asset-head>div>span{color:var(--orange);font-size:9px;font-weight:900;letter-spacing:.12em}.asset-head h2{margin:3px 0 4px;font-size:19px}.asset-head p{max-width:820px;margin:0;color:var(--text-secondary);font-size:10px;line-height:1.55}.asset-head>button{min-height:44px;display:flex;align-items:center;gap:7px;padding:0 13px;border:0;border-radius:8px;background:var(--orange);color:white;font-size:10px;font-weight:850;white-space:nowrap}.asset-head>button:disabled{cursor:wait;opacity:.65}.asset-head>button svg{width:16px}.asset-metrics{display:grid;grid-template-columns:repeat(6,1fr);gap:8px;margin:14px 0 10px}.asset-metrics article{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:0 8px;padding:10px 11px;border:1px solid var(--border);border-radius:8px;background:var(--glass-bg-strong)}.asset-metrics svg{grid-row:1/3;width:17px;color:var(--orange)}.asset-metrics strong{font-size:18px;line-height:1}.asset-metrics span{color:var(--text-muted);font-size:8px}.asset-metrics .candidates svg,.asset-metrics .candidates strong{color:var(--orange)}.asset-metrics .verified svg,.asset-metrics .verified strong{color:var(--success)}.asset-metrics .ats svg,.asset-metrics .ats strong{color:var(--violet)}.asset-metrics .evidence svg,.asset-metrics .evidence strong{color:var(--teal)}.asset-metrics .documents svg,.asset-metrics .documents strong{color:var(--warning)}.asset-toolbar{display:grid;grid-template-columns:minmax(240px,1fr) 190px 140px auto;align-items:center;gap:8px;margin-bottom:9px}.asset-toolbar label{min-height:42px;display:flex;align-items:center;gap:8px;padding:0 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface)}.asset-toolbar label svg{width:16px;color:var(--text-muted)}.asset-toolbar input{width:100%;min-height:auto;padding:0;border:0;background:transparent}.asset-toolbar select{background:var(--surface)}.asset-toolbar>small{color:var(--text-muted);font-size:9px;text-align:right}.asset-table{overflow:hidden;border:1px solid var(--border);border-radius:8px;background:var(--surface)}.asset-row{display:grid;grid-template-columns:minmax(260px,2fr) minmax(140px,1fr) 90px 90px 90px;align-items:center;gap:10px;min-height:58px;padding:8px 12px;border-top:1px solid var(--border);font-size:10px}.asset-row:first-child{border-top:0}.asset-row-head{min-height:32px;background:var(--surface-subtle);color:var(--text-muted);font-size:9px;font-weight:800}.asset-company,.asset-state{display:grid;gap:2px;min-width:0}.asset-company strong,.asset-company small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.asset-company small,.asset-state small{color:var(--text-muted);font-size:8px}.asset-company a{width:max-content;display:flex;align-items:center;gap:3px;color:var(--teal);font-size:8px;font-weight:750;text-decoration:none}.asset-company a svg{width:10px;height:10px}.asset-state b{width:max-content;padding:3px 5px;border-radius:5px;background:var(--surface-subtle);color:var(--text-secondary);font-size:8px}.asset-state b.verified{background:var(--success-soft);color:var(--success)}.asset-state b.ats_candidate{background:var(--violet-soft);color:var(--violet)}.asset-state b.link_candidate{background:var(--teal-soft);color:var(--teal)}.asset-state b.document_only{background:var(--warning-soft);color:var(--warning)}.asset-open{color:var(--orange);font-weight:850}.asset-pagination{display:flex;align-items:center;justify-content:flex-end;gap:9px;margin-top:9px}.asset-pagination button{width:40px;height:40px;display:grid;place-items:center;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text-primary)}.asset-pagination button:disabled{opacity:.35}.asset-pagination svg{width:16px}.asset-pagination span{color:var(--text-muted);font-size:9px}
.registry-audit{padding:18px;border:1px solid color-mix(in srgb,var(--teal) 24%,var(--border));border-radius:14px;background:linear-gradient(120deg,color-mix(in srgb,var(--teal-soft) 70%,var(--surface)),var(--surface) 58%);box-shadow:var(--shadow-sm)}.registry-head{display:flex;align-items:flex-start;justify-content:space-between;gap:18px}.registry-head>div:first-child>span{color:var(--teal);font-size:9px;font-weight:900;letter-spacing:.12em}.registry-head h2{margin:3px 0 4px;font-size:19px}.registry-head p{margin:0;color:var(--text-secondary);font-size:10px}.registry-tools{display:flex;align-items:stretch;gap:8px}.registry-tools>button{min-height:48px;display:flex;align-items:center;gap:7px;padding:0 13px;border:0;border-radius:9px;background:var(--teal);color:white;font-size:10px;font-weight:850;white-space:nowrap}.registry-tools>button:disabled{cursor:wait;opacity:.65}.registry-tools>button svg{width:16px}.registry-summary{min-width:145px;display:grid;grid-template-columns:auto 1fr;align-items:center;gap:2px 8px;padding:11px 12px;border-radius:10px;background:var(--glass-bg-strong);box-shadow:var(--glass-shadow);color:var(--teal)}.registry-summary svg{grid-row:1/3}.registry-summary strong{font-size:15px}.registry-summary small{color:var(--text-muted);font-size:9px}.registry-metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:14px 0 8px}.registry-metrics article{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:0 8px;padding:10px 12px;border:1px solid var(--border);border-radius:10px;background:var(--surface)}.registry-metrics svg{grid-row:1/3;width:17px;color:var(--teal)}.registry-metrics strong{font-size:18px;line-height:1}.registry-metrics span{color:var(--text-muted);font-size:9px}.registry-metrics .registry-check{background:var(--violet-soft);border-color:color-mix(in srgb,var(--violet) 25%,var(--border))}.registry-metrics .registry-check strong{color:var(--violet)}.company-visibility-flow{display:grid;grid-template-columns:1fr auto 1fr auto 1fr minmax(280px,1.4fr);align-items:center;gap:8px;margin:0 0 8px;padding:9px;border:1px solid color-mix(in srgb,var(--orange) 22%,var(--border));border-radius:9px;background:var(--glass-bg-strong)}.company-visibility-flow>div{display:grid;gap:2px;padding:7px 9px;border-radius:7px;background:var(--surface-subtle)}.company-visibility-flow small{color:var(--text-muted);font-size:8px}.company-visibility-flow strong{font-size:16px}.company-visibility-flow i{color:var(--orange);font-style:normal}.company-visibility-flow .published{background:var(--success-soft)}.company-visibility-flow .published strong{color:var(--success)}.company-visibility-flow p{margin:0;padding-left:8px;border-left:2px solid var(--orange);color:var(--text-secondary);font-size:9px;line-height:1.5}.company-visibility-flow p b{color:var(--orange)}.orchestration-strip{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px}.orchestration-strip span{padding:5px 8px;border-radius:6px;background:var(--surface-subtle);color:var(--text-muted);font-size:9px}.orchestration-strip strong{color:var(--text-primary);font-size:10px}.registry-table{overflow:hidden;border:1px solid var(--border);border-radius:10px;background:var(--surface)}.registry-row{display:grid;grid-template-columns:minmax(190px,1.7fr) minmax(130px,1fr) 85px 85px 85px 135px;align-items:center;gap:10px;min-height:49px;padding:7px 11px;border-top:1px solid var(--border);font-size:10px}.registry-row:first-child{border-top:0}.registry-row-head{min-height:32px;background:var(--surface-subtle);color:var(--text-muted);font-size:9px;font-weight:800}.registry-company,.registry-state{display:grid;gap:2px;min-width:0}.registry-company strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.registry-company small,.registry-state small,.registry-time{overflow:hidden;color:var(--text-muted);font-size:8px;text-overflow:ellipsis;white-space:nowrap}.registry-time{display:grid;gap:2px}.registry-time small{color:var(--warning);font-size:7px}.registry-state b{width:max-content;padding:3px 5px;border-radius:5px;background:var(--surface-subtle);color:var(--text-secondary);font-size:8px}.registry-state b.healthy,.registry-state b.live_ok,.registry-state b.live_baseline{background:var(--success-soft);color:var(--success)}.registry-state b.error,.registry-state b.unavailable{background:var(--danger-soft);color:var(--danger)}.registry-state b.quarantined,.registry-state b.retrying{background:var(--warning-soft);color:var(--warning)}.registry-state b.adapter_pending,.registry-state b.authorization_required{background:var(--violet-soft);color:var(--violet)}.registry-active{color:var(--teal);font-weight:850}.registry-empty{padding:24px;color:var(--text-muted);text-align:center;font-size:11px}.registry-definition{margin:9px 2px 0;color:var(--text-muted);font-size:9px}
.ownership-migration{margin:12px 0;padding:18px;border:1px solid color-mix(in srgb,var(--primary) 22%,var(--border));border-radius:14px;background:linear-gradient(120deg,color-mix(in srgb,var(--primary-soft) 60%,var(--surface)),var(--surface) 45%,color-mix(in srgb,var(--success-soft) 35%,var(--surface)));box-shadow:var(--shadow-sm)}.ownership-head{display:flex;align-items:flex-start;justify-content:space-between;gap:18px}.ownership-head>div>span{color:var(--primary);font-size:9px;font-weight:900}.ownership-head h2{margin:3px 0 4px;font-size:19px}.ownership-head p{max-width:820px;margin:0;color:var(--text-secondary);font-size:10px;line-height:1.55}.ownership-head aside{min-width:130px;display:grid;grid-template-columns:auto 1fr;align-items:center;gap:1px 8px;padding:10px 12px;border-radius:10px;background:var(--glass-bg-strong);box-shadow:var(--glass-shadow)}.ownership-head aside svg{grid-row:1/3;color:var(--success)}.ownership-head aside strong{font-size:16px}.ownership-head aside small{color:var(--text-muted);font-size:8px}.ownership-metrics{display:grid;grid-template-columns:repeat(6,1fr);gap:8px;margin:14px 0 9px}.ownership-metrics article{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:0 7px;padding:10px;border:1px solid var(--border);border-radius:9px;background:var(--surface)}.ownership-metrics svg{grid-row:1/3;width:16px}.ownership-metrics strong{font-size:17px}.ownership-metrics span{color:var(--text-muted);font-size:8px}.ownership-metrics .legacy svg,.ownership-metrics .legacy strong{color:var(--orange)}.ownership-metrics .shadow svg,.ownership-metrics .shadow strong{color:var(--violet)}.ownership-metrics .official svg,.ownership-metrics .official strong{color:var(--success)}.ownership-metrics .fallback svg,.ownership-metrics .fallback strong{color:var(--teal)}.ownership-metrics .dependency svg,.ownership-metrics .dependency strong{color:var(--warning)}.ownership-metrics .delta svg,.ownership-metrics .delta strong{color:var(--primary)}.ownership-guardrails{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}.ownership-guardrails span{padding:5px 8px;border-radius:6px;background:var(--glass-bg-strong);color:var(--text-secondary);font-size:8px}.migration-table{overflow:hidden;border:1px solid var(--border);border-radius:10px;background:var(--surface)}.migration-row{display:grid;grid-template-columns:minmax(170px,1.4fr) minmax(120px,.8fr) minmax(150px,1fr) minmax(145px,1fr) 100px minmax(130px,.9fr);align-items:center;gap:9px;min-height:58px;padding:8px 10px;border-top:1px solid var(--border);font-size:9px}.migration-row:first-child{border-top:0}.migration-row-head{min-height:32px;background:var(--surface-subtle);color:var(--text-muted);font-weight:800}.migration-company,.migration-state,.migration-counts,.migration-quality,.migration-health{display:grid;gap:2px;min-width:0}.migration-company strong,.migration-company small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.migration-company small,.migration-state small,.migration-counts small,.migration-quality small,.migration-health small{color:var(--text-muted);font-size:8px}.migration-state b{width:max-content;padding:3px 6px;border-radius:5px;background:var(--surface-subtle)}.migration-state b.shadow_sync{background:var(--violet-soft);color:var(--violet)}.migration-state b.ready_to_switch{background:var(--warning-soft);color:var(--warning)}.migration-state b.official_primary{background:var(--success-soft);color:var(--success)}.migration-state b.fallback_active,.migration-state b.rollback_required{background:var(--danger-soft);color:var(--danger)}.migration-quality small.ready{color:var(--success);font-weight:750}.migration-health strong{color:var(--text-secondary)}.migration-actions{display:flex;flex-wrap:wrap;gap:4px}.migration-actions button{min-height:30px;padding:0 7px;border:1px solid var(--border);border-radius:6px;background:var(--surface-subtle);color:var(--text-primary);font-size:8px;font-weight:750}.migration-actions button:disabled{opacity:.35}.migration-actions .switch{border-color:color-mix(in srgb,var(--success) 35%,var(--border));background:var(--success-soft);color:var(--success)}.migration-actions .rollback{border-color:color-mix(in srgb,var(--danger) 30%,var(--border));background:var(--danger-soft);color:var(--danger)}.migration-empty{padding:24px;color:var(--text-muted);text-align:center}
.direct-capture{min-height:34px;display:flex;align-items:center;justify-content:center;gap:5px;padding:0 9px;border:0;border-radius:7px;background:var(--teal);color:white;font-size:9px;font-weight:800}.direct-capture:disabled{cursor:wait;opacity:.65}.direct-capture svg{width:13px;height:13px}
@media(max-width:850px){.provider-head{grid-template-columns:44px minmax(0,1fr) auto}.provider-actions{grid-column:1/-1}.source-row-head,.asset-row-head,.migration-row-head{display:none}.source-row{grid-template-columns:minmax(0,1fr) auto}.source-row>span{display:none}.source-row-actions{grid-column:2}.source-settings{grid-template-columns:1fr}.monitoring-path{grid-template-columns:1fr}.company-visibility-flow{grid-template-columns:1fr auto 1fr auto 1fr}.company-visibility-flow p{grid-column:1/-1;border-left:0;border-top:2px solid var(--orange);padding:7px 0 0}.asset-metrics{grid-template-columns:repeat(3,1fr)}.ownership-metrics{grid-template-columns:repeat(3,1fr)}.migration-row{grid-template-columns:1fr 1fr}.migration-counts,.migration-quality{grid-column:auto}.migration-health,.migration-actions{grid-column:1/-1}.asset-row{grid-template-columns:minmax(0,1fr) minmax(120px,auto) 70px}.asset-row>span:not(.asset-open){display:none}.asset-open{grid-column:3;grid-row:1}.asset-toolbar{grid-template-columns:1fr 180px}.asset-toolbar>small{grid-column:1/-1;text-align:left}}
@media(max-width:700px){.sources-page{padding:12px 12px 84px}.source-head{align-items:flex-start;flex-direction:column;padding:19px}.source-head aside{width:100%}.coverage-grid{grid-template-columns:1fr}.coverage-grid p{grid-column:1}.ingestion-head,.registry-head,.asset-head,.ownership-head{flex-direction:column}.ownership-head aside{width:100%}.asset-head>button{width:100%;justify-content:center}.registry-tools{width:100%;flex-direction:column}.registry-tools>button{justify-content:center}.ingestion-head>small{white-space:normal}.ingestion-metrics,.registry-metrics,.asset-metrics,.ownership-metrics{grid-template-columns:1fr 1fr}.migration-row{grid-template-columns:1fr}.migration-counts,.migration-quality,.migration-health,.migration-actions{grid-column:1}.asset-toolbar{grid-template-columns:1fr}.asset-row{grid-template-columns:minmax(0,1fr) auto}.asset-row .asset-state{grid-column:1/-1}.asset-row .asset-open{grid-column:2;grid-row:1}.audit-row-head,.registry-row-head{display:none}.audit-row{grid-template-columns:minmax(0,1fr) auto;gap:5px}.audit-row>span{display:none}.audit-row>b{grid-column:2;grid-row:1}.registry-row{grid-template-columns:minmax(0,1fr) auto;gap:5px}.registry-row>span{display:none}.registry-row .registry-active{display:block;grid-column:2;grid-row:1}.registry-row .registry-state{grid-column:1/-1}.registry-row .registry-time{display:grid;grid-column:1/-1}.provider-head{grid-template-columns:42px minmax(0,1fr)}.provider-head>em{grid-column:1/-1;width:max-content}.provider-actions{width:100%}.provider-actions .authorize{flex:1;justify-content:center}.authorization-dialog{max-height:94vh;overflow:auto;padding:23px 17px}.authorization-dialog footer{align-items:stretch;flex-direction:column}.authorization-dialog footer button{width:100%}.qr-stage{min-height:300px}.qr-stage img{height:250px}.sms-panel label>span{grid-template-columns:1fr}.sms-panel button{width:100%}}
</style>
