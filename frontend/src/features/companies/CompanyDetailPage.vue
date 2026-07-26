<script setup lang="ts">
import { computed } from 'vue'
import { Bell, BellRing, Building2, ChevronLeft, CircleOff, MapPin, ShieldCheck } from 'lucide-vue-next'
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
        <div><strong>{{query.data.value.total}}</strong><span>{{ query.data.value.total ? '个真实可见在招岗位' : '暂无在招岗位' }}</span></div>
        <div><MapPin/><span>{{query.data.value.company.locations.slice(0,8).join(' / ') || '工作地点未公开'}}</span></div>
        <div><ShieldCheck/><span>展示全部真实岗位；未公开字段明确标注，不隐藏记录</span></div>
      </section>
      <section v-if="query.data.value.company.reputation" class="reputation">
        <div><span>工作节奏</span><strong>{{query.data.value.company.reputation.worklife_score ?? '—'}}</strong></div>
        <div><span>福利待遇</span><strong>{{query.data.value.company.reputation.benefits_score ?? '—'}}</strong></div>
        <p>{{query.data.value.company.reputation.summary}}</p><small>经审核的公开证据 · {{query.data.value.company.reputation.evidence_date}}</small>
      </section>
      <section class="jobs-head"><div><small>OPEN POSITIONS</small><h2>正在招聘的全部岗位</h2></div><span>{{query.data.value.total}} 个</span></section>
      <div v-if="!query.data.value.items.length" class="empty-jobs"><CircleOff :size="22"/><strong>暂无在招岗位</strong><p>该用人单位仍保留在公司库，历史岗位和来源记录不会被删除。</p></div>
      <JobList v-else :jobs="query.data.value.items" :is-admin="false" :is-vip="false" @select="$router.push(`/jobs-next/job/${encodeURIComponent($event.job_id)}`)" @prefetch="()=>{}" @status="()=>{}"/>
    </template>
  </main>
</template>
<style scoped>
.empty-jobs{display:grid;place-content:center;justify-items:center;min-height:220px;padding:20px;border:1px dashed var(--border);border-radius:12px;color:var(--text-muted);text-align:center}.empty-jobs svg{color:var(--primary)}.empty-jobs strong{margin-top:8px;color:var(--text-primary)}.empty-jobs p{max-width:440px;margin:5px 0 0;font-size:12px}
@media(max-width:760px){.company-page{padding:10px 12px 84px}.company-head{grid-template-columns:50px 1fr;padding:18px}.mark{width:50px;height:50px}.company-head button{grid-column:1/-1;justify-content:center}.company-facts{grid-template-columns:1fr}.reputation{grid-template-columns:1fr 1fr}.reputation p,.reputation small{grid-column:1/-1}}
</style>
