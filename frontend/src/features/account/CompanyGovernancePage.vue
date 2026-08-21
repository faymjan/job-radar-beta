<script setup lang="ts">
import { computed, ref } from 'vue'
import { AlertTriangle, Building2, CheckCircle2, Database, ExternalLink, MapPin, Search, ShieldCheck } from 'lucide-vue-next'
import { useQuery } from '@tanstack/vue-query'
import { getCompanyPublicQuality, getEnterpriseNaturePending, getEnterpriseNaturePendingDetail } from '../../api/admin'
import { getSessionEmail, getSessionRole } from '../../api/client'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'

const isGovernanceAdmin = getSessionRole() === 'superadmin' && getSessionEmail().trim().toLowerCase() === 'faymeg@qq.com'
const status = ref('')
const reason = ref('')
const page = ref(1)
const selectedPendingId = ref('')
const pendingJobPage = ref(1)
const pageSize = 50
const params = computed(() => ({ status: status.value, reason: reason.value.trim(), page: page.value, pageSize }))
const query = useQuery({
  queryKey: computed(() => ['company-public-quality', params.value]),
  queryFn: () => getCompanyPublicQuality(params.value),
  enabled: isGovernanceAdmin,
})
const pendingQuery = useQuery({
  queryKey: ['enterprise-nature-pending'],
  queryFn: getEnterpriseNaturePending,
  enabled: isGovernanceAdmin,
})
const pendingDetailQuery = useQuery({
  queryKey: computed(() => ['enterprise-nature-pending-detail', selectedPendingId.value, pendingJobPage.value]),
  queryFn: () => getEnterpriseNaturePendingDetail(selectedPendingId.value, { page: pendingJobPage.value, pageSize: 50 }),
  enabled: computed(() => isGovernanceAdmin && Boolean(selectedPendingId.value)),
})
const statusLabels: Record<string, string> = {
  PUBLIC_READY: '严格公开就绪',
  NAME_PENDING: '名称待补全',
  LOCATION_PENDING: '地点待补全',
  NAME_AND_LOCATION_PENDING: '名称与地点待补全',
  INVALID_PLACEHOLDER: '无效占位实体',
  IDENTITY_CONFLICT: '身份冲突',
  DISABLED: '已停用',
}
const setStatus = (value: string) => {
  status.value = value
  page.value = 1
}
const applyReason = () => { page.value = 1 }
const selectPending = (employerId: string) => {
  selectedPendingId.value = employerId
  pendingJobPage.value = 1
}
const localLocation = (item: { country: string; province: string; city: string }) =>
  [item.country, item.province, item.city].filter(Boolean).join(' / ')
</script>

<template>
  <main class="governance-page">
    <section v-if="!isGovernanceAdmin" class="forbidden">
      <ShieldCheck :size="34" /><h1>仅指定治理管理员可访问</h1>
    </section>
    <template v-else>
      <header class="page-head">
        <div><span>ADMIN · COMPANY GOVERNANCE</span><h1>公司公开质量治理</h1><p>全量 canonical 实体与普通公司目录严格分离；治理状态不会出现在求职者页面。</p></div>
        <div class="head-total"><Database /><strong>{{ query.data.value?.summary.canonical_total.toLocaleString() || 0 }}</strong><small>canonical 公司总量</small></div>
      </header>

      <section class="pending-workspace" aria-label="企业性质待核实治理">
        <header class="section-head">
          <div><span>ENTERPRISE NATURE · PENDING</span><h2>企业性质待核实</h2></div>
          <strong>{{ pendingQuery.data.value?.total || 0 }}</strong>
        </header>
        <SkeletonList v-if="pendingQuery.isPending.value" />
        <ErrorState v-else-if="pendingQuery.isError.value" :error="pendingQuery.error.value" @retry="pendingQuery.refetch()" />
        <div v-else class="pending-grid">
          <nav class="pending-list" aria-label="Pending 主体列表">
            <button v-for="item in pendingQuery.data.value?.items" :key="item.employer_id" type="button" :class="{ active: selectedPendingId === item.employer_id }" @click="selectPending(item.employer_id)">
              <span><strong>{{ item.canonical_name }}</strong><code>{{ item.employer_id }}</code></span>
              <span><b>{{ item.enterprise_nature_status }}</b><small>{{ item.public_job_count.toLocaleString() }} 岗位 · {{ item.evidence_count }} evidence</small></span>
            </button>
          </nav>
          <section class="pending-detail" aria-live="polite">
            <div v-if="!selectedPendingId" class="empty-detail">选择主体查看受控原始记录</div>
            <SkeletonList v-else-if="pendingDetailQuery.isPending.value" />
            <ErrorState v-else-if="pendingDetailQuery.isError.value" :error="pendingDetailQuery.error.value" @retry="pendingDetailQuery.refetch()" />
            <template v-else-if="pendingDetailQuery.data.value">
              <header class="raw-identity">
                <div><small>原始 canonical 名称</small><h3>{{ pendingDetailQuery.data.value.entity.canonical_name }}</h3><code>{{ pendingDetailQuery.data.value.entity.employer_id }}</code></div>
                <div><small>Pending 原因</small><strong>{{ pendingDetailQuery.data.value.entity.pending_reason }}</strong><span>{{ pendingDetailQuery.data.value.entity.enterprise_nature_status }}</span></div>
              </header>
              <section class="raw-block">
                <h3>关联岗位 <span>{{ pendingDetailQuery.data.value.totalJobs.toLocaleString() }}</span></h3>
                <div v-for="job in pendingDetailQuery.data.value.jobs" :key="job.job_id" class="raw-row">
                  <div><strong>{{ job.position }}</strong><small>{{ job.company }}</small><code>{{ job.job_id }}</code></div>
                  <div class="raw-links"><a v-if="job.apply_url" :href="job.apply_url" target="_blank" rel="noopener noreferrer">招聘链接 <ExternalLink :size="13" /></a><a v-if="job.notice_url" :href="job.notice_url" target="_blank" rel="noopener noreferrer">来源公告 <ExternalLink :size="13" /></a></div>
                </div>
                <nav v-if="pendingDetailQuery.data.value.totalPages > 1" class="pagination"><button type="button" :disabled="pendingJobPage <= 1" @click="pendingJobPage--">上一页</button><span>{{ pendingJobPage }} / {{ pendingDetailQuery.data.value.totalPages }}</span><button type="button" :disabled="pendingJobPage >= pendingDetailQuery.data.value.totalPages" @click="pendingJobPage++">下一页</button></nav>
              </section>
              <section class="raw-block"><h3>Source evidence <span>{{ pendingDetailQuery.data.value.evidence.length }}</span></h3><pre v-for="item in pendingDetailQuery.data.value.evidence" :key="item.evidence_id">{{ JSON.stringify(item, null, 2) }}</pre><p v-if="!pendingDetailQuery.data.value.evidence.length">暂无 company_field_evidence</p></section>
              <section class="raw-block"><h3>Subject assignments <span>{{ pendingDetailQuery.data.value.assignments.length }}</span></h3><pre v-for="item in pendingDetailQuery.data.value.assignments" :key="String(item.assignment_id)">{{ JSON.stringify(item, null, 2) }}</pre><p v-if="!pendingDetailQuery.data.value.assignments.length">暂无 assignment</p></section>
              <section class="raw-block"><h3>Aliases <span>{{ pendingDetailQuery.data.value.aliases.length }}</span></h3><pre v-for="item in pendingDetailQuery.data.value.aliases" :key="String(item.alias_id)">{{ JSON.stringify(item, null, 2) }}</pre><p v-if="!pendingDetailQuery.data.value.aliases.length">暂无 alias evidence</p></section>
            </template>
          </section>
        </div>
      </section>

      <section v-if="query.data.value" class="metrics" aria-label="公司公开质量概览">
        <article><Building2 /><strong>{{ query.data.value.summary.public_display_ready_total.toLocaleString() }}</strong><span>当前公开目录</span></article>
        <article><CheckCircle2 /><strong>{{ query.data.value.summary.strict_governance_ready_total.toLocaleString() }}</strong><span>严格治理完整</span></article>
        <article><MapPin /><strong>{{ query.data.value.summary.location_pending.toLocaleString() }}</strong><span>地点待补全</span></article>
        <article><AlertTriangle /><strong>{{ query.data.value.summary.invalid_placeholder.toLocaleString() }}</strong><span>无效占位实体</span></article>
        <article><ShieldCheck /><strong>{{ query.data.value.summary.identity_conflict.toLocaleString() }}</strong><span>身份冲突</span></article>
      </section>

      <section class="toolbar">
        <label><span>治理状态</span><select :value="status" @change="setStatus(($event.target as HTMLSelectElement).value)">
          <option value="">全部 canonical 实体</option>
          <option v-for="(label, value) in statusLabels" :key="value" :value="value">{{ label }}</option>
        </select></label>
        <label class="reason"><Search :size="17" /><span class="sr-only">原因码</span><input v-model="reason" placeholder="按明确原因码筛选" @change="applyReason" /></label>
        <p>当前结果 <strong>{{ query.data.value?.total.toLocaleString() || 0 }}</strong> 条 · 规则 {{ query.data.value?.summary.rule_version || '—' }}</p>
      </section>

      <SkeletonList v-if="query.isPending.value" />
      <ErrorState v-else-if="query.isError.value" :error="query.error.value" @retry="query.refetch()" />
      <section v-else class="ledger" aria-label="公司治理账本">
        <div class="ledger-row ledger-head"><span>公司身份</span><span>治理状态</span><span>公司地点事实</span><span>来源名称证据</span></div>
        <article v-for="item in query.data.value?.items" :key="item.employer_id" class="ledger-row">
          <div class="identity">
            <strong>{{ item.canonical_name || '未提供 canonical 名称' }}</strong>
            <small v-if="item.original_name !== item.canonical_name">原始名称：{{ item.original_name }}</small>
            <code>{{ item.employer_id }}</code>
          </div>
          <div class="quality">
            <b :class="item.public_quality_status.toLowerCase()">{{ statusLabels[item.public_quality_status] || item.public_quality_status }}</b>
            <small>{{ item.public_quality_reasons.join(' · ') || '无阻断原因' }}</small>
          </div>
          <div class="location">
            <strong>{{ localLocation(item) || '无公司级地点事实' }}</strong>
            <small>{{ item.entity_type }} · {{ item.mapping_status }} · {{ item.employer_status }}</small>
          </div>
          <div class="evidence">
            <span v-for="name in item.source_names.slice(0, 4)" :key="name">{{ name }}</span>
            <small v-if="!item.source_names.length">暂无来源名称证据</small>
          </div>
        </article>
      </section>

      <nav v-if="(query.data.value?.totalPages || 1) > 1" class="pagination" aria-label="公司治理分页">
        <button type="button" :disabled="page <= 1 || query.isFetching.value" @click="page--">上一页</button>
        <span>{{ page }} / {{ query.data.value?.totalPages }}</span>
        <button type="button" :disabled="page >= (query.data.value?.totalPages || 1) || query.isFetching.value" @click="page++">下一页</button>
      </nav>
    </template>
  </main>
</template>

<style scoped>
.governance-page{width:min(1420px,100%);margin:auto;padding:22px 24px 90px}.page-head{display:flex;align-items:center;justify-content:space-between;gap:22px;padding:23px 25px;border:1px solid var(--border);border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}.page-head>div>span{color:var(--primary);font-size:10px;font-weight:900}.page-head h1{margin:4px 0;font-size:25px}.page-head p{margin:0;color:var(--text-secondary);font-size:11px}.head-total{min-width:185px;display:grid;grid-template-columns:auto 1fr;align-items:center;gap:2px 9px;padding:13px 15px;border-left:3px solid var(--primary);background:var(--surface-subtle)}.head-total svg{grid-row:1/3;color:var(--primary)}.head-total strong{font-size:25px}.head-total small{color:var(--text-muted)}.metrics{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin:12px 0}.metrics article{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:1px 8px;min-width:0;padding:13px;border:1px solid var(--border);border-radius:7px;background:var(--surface)}.metrics svg{grid-row:1/3;color:var(--primary)}.metrics strong{font-size:20px}.metrics span{overflow:hidden;color:var(--text-muted);font-size:9px;text-overflow:ellipsis;white-space:nowrap}.toolbar{display:grid;grid-template-columns:230px minmax(250px,1fr) auto;align-items:end;gap:9px;margin-bottom:10px;padding:11px;border:1px solid var(--border);border-radius:8px;background:var(--surface)}.toolbar label{display:grid;gap:4px;color:var(--text-muted);font-size:9px}.toolbar select,.toolbar input{height:42px;padding:0 10px;border:1px solid var(--border);border-radius:6px;background:var(--surface-subtle);color:var(--text-primary)}.toolbar .reason{position:relative;display:flex;align-items:center}.reason svg{position:absolute;left:11px;bottom:12px}.reason input{width:100%;padding-left:36px}.toolbar p{margin:0 4px 12px;color:var(--text-muted);font-size:9px}.toolbar p strong{color:var(--text-primary);font-size:12px}.ledger{overflow:hidden;border:1px solid var(--border);border-radius:8px;background:var(--surface)}.ledger-row{display:grid;grid-template-columns:minmax(210px,1.2fr) minmax(230px,1.1fr) minmax(180px,.9fr) minmax(220px,1fr);align-items:center;gap:12px;min-height:74px;padding:10px 13px;border-top:1px solid var(--border)}.ledger-row:first-child{border-top:0}.ledger-head{min-height:36px;background:var(--surface-subtle);color:var(--text-muted);font-size:9px;font-weight:800}.identity,.quality,.location,.evidence{display:grid;min-width:0;gap:3px}.identity strong,.identity small,.identity code,.quality small,.location strong,.location small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.identity strong{font-size:12px}.identity small,.identity code,.quality small,.location small,.evidence small{color:var(--text-muted);font-size:8px}.identity code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}.quality b{width:max-content;padding:4px 6px;border-radius:5px;background:var(--warning-soft);color:var(--warning);font-size:9px}.quality b.invalid_placeholder,.quality b.identity_conflict,.quality b.disabled{background:var(--danger-soft);color:var(--danger)}.quality b.public_ready{background:var(--success-soft);color:var(--success)}.evidence{display:flex;flex-wrap:wrap}.evidence span{max-width:100%;overflow:hidden;padding:3px 5px;border-radius:4px;background:var(--surface-subtle);color:var(--text-secondary);font-size:8px;text-overflow:ellipsis;white-space:nowrap}.pagination{display:flex;align-items:center;justify-content:center;gap:12px;margin-top:14px}.pagination button{min-height:40px;padding:0 15px;border:1px solid var(--border);border-radius:6px;background:var(--surface);color:var(--text-primary);font-weight:800}.pagination button:disabled{opacity:.4}.forbidden{display:grid;place-items:center;min-height:55vh;text-align:center;color:var(--text-secondary)}.forbidden h1{margin:10px 0 0}.forbidden p{margin:4px}.forbidden svg{color:var(--primary)}
.pending-workspace{margin:12px 0;border:1px solid var(--border);border-radius:8px;background:var(--surface);overflow:hidden}.section-head{display:flex;align-items:center;justify-content:space-between;padding:15px 18px;border-bottom:1px solid var(--border)}.section-head span{color:var(--warning);font-size:9px;font-weight:900}.section-head h2{margin:3px 0 0;font-size:18px}.section-head>strong{font-size:24px}.pending-grid{display:grid;grid-template-columns:minmax(280px,360px) minmax(0,1fr);min-height:420px}.pending-list{max-height:680px;overflow:auto;border-right:1px solid var(--border)}.pending-list button{width:100%;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px;padding:10px 12px;border:0;border-bottom:1px solid var(--border);background:transparent;color:var(--text-primary);text-align:left}.pending-list button.active{background:var(--warning-soft)}.pending-list button>span{display:grid;gap:2px;min-width:0}.pending-list strong,.pending-list code,.pending-list small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.pending-list strong{font-size:10px}.pending-list code,.pending-list small{color:var(--text-muted);font-size:8px}.pending-list b{color:var(--warning);font-size:8px}.pending-detail{min-width:0;padding:14px;overflow:auto}.empty-detail{display:grid;place-items:center;min-height:360px;color:var(--text-muted)}.raw-identity{display:grid;grid-template-columns:1fr auto;gap:16px;padding:12px;background:var(--surface-subtle);border-left:3px solid var(--warning)}.raw-identity>div{display:grid;gap:3px}.raw-identity small,.raw-identity code,.raw-identity span{color:var(--text-muted);font-size:8px}.raw-identity h3{margin:0;font-size:15px}.raw-block{margin-top:12px}.raw-block h3{display:flex;justify-content:space-between;margin:0 0 6px;font-size:11px}.raw-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:12px;padding:8px 0;border-top:1px solid var(--border)}.raw-row>div:first-child{display:grid;gap:2px}.raw-row small,.raw-row code{color:var(--text-muted);font-size:8px}.raw-links{display:flex;align-items:center;gap:7px}.raw-links a{display:inline-flex;align-items:center;gap:3px;color:var(--primary);font-size:9px}.raw-block pre{max-height:220px;overflow:auto;margin:6px 0;padding:8px;border:1px solid var(--border);border-radius:6px;background:var(--surface-subtle);font-size:8px;white-space:pre-wrap;word-break:break-all}.raw-block p{color:var(--text-muted);font-size:9px}
@media(max-width:1100px){.metrics{grid-template-columns:repeat(3,1fr)}.ledger-row{grid-template-columns:1fr 1fr}.ledger-head{display:none}}
@media(max-width:700px){.governance-page{padding:12px 12px 86px}.page-head{align-items:flex-start;flex-direction:column}.head-total{width:100%}.metrics{grid-template-columns:1fr 1fr}.toolbar{grid-template-columns:1fr}.toolbar p{margin:4px}.ledger-row{grid-template-columns:1fr}.quality,.location,.evidence{padding-top:8px;border-top:1px solid var(--border)}.pending-grid{grid-template-columns:1fr}.pending-list{max-height:300px;border-right:0;border-bottom:1px solid var(--border)}.raw-identity,.raw-row{grid-template-columns:1fr}.raw-links{align-items:flex-start}}
</style>
