<script setup lang="ts">
import { computed } from 'vue'
import { Bell, BellRing, Building2, ChevronLeft, MapPin, ShieldCheck } from 'lucide-vue-next'
import { useRoute } from 'vue-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getCompany, setCompanyWatch } from '../../api/jobs'
import { useUiStore } from '../../stores/ui'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import JobList from '../jobs/JobList.vue'

const route=useRoute();const key=computed(()=>String(route.params.key||''));const queryClient=useQueryClient();const ui=useUiStore()
const query=useQuery({queryKey:computed(()=>['company',key.value]),queryFn:({signal})=>getCompany(key.value,{},signal)})
const watchMutation=useMutation({mutationFn:(enabled:boolean)=>setCompanyWatch(key.value,enabled),onSuccess:(_data,enabled)=>{queryClient.invalidateQueries({queryKey:['company',key.value]});queryClient.invalidateQueries({queryKey:['companies']});ui.toast(enabled?'已关注该公司':'已取消关注')}})
</script>
<template>
  <main class="company-page">
    <RouterLink class="back" to="/jobs-next/companies"><ChevronLeft :size="17"/>返回公司库</RouterLink>
    <SkeletonList v-if="query.isPending.value"/>
    <ErrorState v-else-if="query.isError.value" :error="query.error.value" @retry="query.refetch()"/>
    <template v-else-if="query.data.value">
      <header class="company-head">
        <span class="mark"><Building2/></span>
        <div>
          <small>COMPANY PROFILE</small>
          <h1>{{query.data.value.company.company}}</h1>
          <p>{{query.data.value.company.industry || '行业未公开'}} · {{query.data.value.company.company_nature || '企业性质未公开'}}</p>
        </div>
        <button type="button" :class="{active:query.data.value.company.is_watched}" @click="watchMutation.mutate(!query.data.value.company.is_watched)">
          <BellRing v-if="query.data.value.company.is_watched"/><Bell v-else/>{{query.data.value.company.is_watched?'已关注':'关注公司'}}
        </button>
      </header>
      <section class="company-facts">
        <div><strong>{{query.data.value.total}}</strong><span>个真实可见在招岗位</span></div>
        <div><MapPin/><span>{{query.data.value.company.locations.slice(0,8).join(' / ') || '工作地点未公开'}}</span></div>
        <div><ShieldCheck/><span>展示全部真实岗位；未公开字段明确标注，不隐藏记录</span></div>
      </section>
      <section v-if="query.data.value.company.reputation" class="reputation">
        <div><span>工作节奏</span><strong>{{query.data.value.company.reputation.worklife_score ?? '—'}}</strong></div>
        <div><span>福利待遇</span><strong>{{query.data.value.company.reputation.benefits_score ?? '—'}}</strong></div>
        <p>{{query.data.value.company.reputation.summary}}</p><small>经审核的公开证据 · {{query.data.value.company.reputation.evidence_date}}</small>
      </section>
      <section class="jobs-head"><div><small>OPEN POSITIONS</small><h2>正在招聘的全部岗位</h2></div><span>{{query.data.value.total}} 个</span></section>
      <JobList :jobs="query.data.value.items" :is-admin="false" :is-vip="false" @select="$router.push(`/jobs-next/job/${encodeURIComponent($event.job_id)}`)" @prefetch="()=>{}" @status="()=>{}"/>
    </template>
  </main>
</template>
<style scoped>
.company-page{width:min(1380px,100%);margin:auto;padding:16px 24px 90px}.back{min-height:44px;display:inline-flex;align-items:center;gap:4px;color:var(--text-secondary);font-weight:750;text-decoration:none}.company-head{display:grid;grid-template-columns:64px minmax(0,1fr) auto;align-items:center;gap:16px;padding:24px 26px;border:1px solid var(--border);border-radius:17px;background:linear-gradient(120deg,var(--surface),var(--teal-soft) 52%,var(--violet-soft));box-shadow:var(--shadow)}.mark{width:64px;height:64px;display:grid;place-items:center;border-radius:16px;background:var(--glass-bg-strong);color:var(--primary);box-shadow:var(--glass-shadow)}.company-head small,.jobs-head small{color:var(--primary);font-size:9px;font-weight:900;letter-spacing:.14em}.company-head h1{margin:2px 0;font-size:27px}.company-head p{margin:0;color:var(--text-secondary)}.company-head button{min-height:46px;display:flex;align-items:center;gap:7px;padding:0 15px;border:1px solid var(--border);border-radius:11px;background:var(--surface);color:var(--primary);font-weight:800}.company-head button.active{background:var(--violet-soft);color:var(--violet)}.company-facts{display:grid;grid-template-columns:auto 1fr 1fr;gap:10px;margin:12px 0}.company-facts>div{min-height:62px;display:flex;align-items:center;gap:8px;padding:10px 14px;border:1px solid var(--border);border-radius:11px;background:var(--surface);color:var(--text-secondary)}.company-facts strong{color:var(--primary);font-size:24px}.company-facts svg{color:var(--teal)}.reputation{display:grid;grid-template-columns:120px 120px 1fr auto;align-items:center;gap:12px;margin-bottom:12px;padding:14px;border:1px solid color-mix(in srgb,var(--violet) 24%,var(--border));border-radius:12px;background:var(--violet-soft)}.reputation div{display:grid}.reputation span,.reputation small{color:var(--text-muted);font-size:10px}.reputation strong{color:var(--violet);font-size:22px}.reputation p{margin:0;color:var(--text-secondary)}.jobs-head{display:flex;align-items:end;justify-content:space-between;padding:12px 4px 8px}.jobs-head h2{margin:2px 0 0;font-size:19px}.jobs-head>span{color:var(--text-muted)}
@media(max-width:760px){.company-page{padding:10px 12px 84px}.company-head{grid-template-columns:50px 1fr;padding:18px}.mark{width:50px;height:50px}.company-head button{grid-column:1/-1;justify-content:center}.company-facts{grid-template-columns:1fr}.reputation{grid-template-columns:1fr 1fr}.reputation p,.reputation small{grid-column:1/-1}}
</style>
