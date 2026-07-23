<script setup lang="ts">
import{useRouter}from'vue-router';
import{useQuery,useMutation,useQueryClient}from'@tanstack/vue-query';
import{Radar,BellOff,Sparkles,ArrowUpRight,BellPlus}from'lucide-vue-next';
import{getWatched,setCompanyWatch}from'../../api/companies';
import{useUiStore}from'../../stores/ui';
import SkeletonList from'../jobs/SkeletonList.vue';
import ErrorState from'../../components/ui/ErrorState.vue';
import EmptyState from'../../components/ui/EmptyState.vue';
import type{WatchItem}from'../../types';

const router=useRouter(),qc=useQueryClient(),ui=useUiStore();
const q=useQuery({queryKey:['watch'],queryFn:({signal})=>getWatched(signal)});
const unwatch=useMutation({mutationFn:(name:string)=>setCompanyWatch(name,false),
  onSuccess:(_d,name)=>{qc.invalidateQueries({queryKey:['watch']});qc.invalidateQueries({queryKey:['companies']});ui.toast(`已取消关注 ${name}`)}});
const open=(name:string)=>router.push(`/jobs-next/company/${encodeURIComponent(name)}`);
const openJob=(id:string)=>router.push(`/jobs-next/job/${encodeURIComponent(id)}`);
const fmtDay=(s?:string)=>(s||'').slice(5,10).replace('-','/');
const changeLabel=(t:string)=>({new:'新上架',changed:'有更新',reopened:'重新开放'} as Record<string,string>)[t]||t;
</script>

<template>
<div class="page">
  <header class="head">
    <h1><Radar :size="22" class="radar"/>公司监控</h1>
    <p class="muted">关注的公司有新岗位或信息更新时，第一时间出现在这里</p>
  </header>

  <SkeletonList v-if="q.isPending.value"/>
  <ErrorState v-else-if="q.isError.value" :error="q.error.value" @retry="q.refetch()"/>
  <EmptyState v-else-if="!q.data.value?.items.length" title="还没有关注任何公司"
    description="去公司库找到心仪的公司，点「关注」即可加入监控。">
    <button class="button" @click="router.push('/jobs-next/companies')"><BellPlus :size="16"/>去公司库逛逛</button>
  </EmptyState>

  <div v-else class="list">
    <article v-for="w in q.data.value.items" :key="w.name" class="item panel">
      <header class="row">
        <button class="name" @click="open(w.name)">
          {{w.name}}
          <span class="n">{{w.job_count}} 在招</span>
          <ArrowUpRight :size="15"/>
        </button>
        <button class="off" :aria-label="`取消关注${w.name}`" @click="unwatch.mutate(w.name)"><BellOff :size="15"/>取消关注</button>
      </header>
      <div class="tags" v-if="w.industries.length||w.locations.length">
        <span v-for="(ind,i) in w.industries.slice(0,2)" :key="ind" class="tag" :class="['violet','teal'][i%2]">{{ind.split('/')[0]}}</span>
        <span v-if="w.locations.length" class="tag neutral">{{w.locations.slice(0,3).join(' / ')}}</span>
      </div>
      <div v-if="w.new_jobs.length||w.changes.length" class="feed">
        <p class="feed-title"><Sparkles :size="13"/>近 14 天动态</p>
        <button v-for="j in w.new_jobs.slice(0,4)" :key="'n'+j.job_id" class="event new" @click="openJob(j.job_id)">
          <span class="badge green">新上架</span>
          <span class="pos">{{j.position}}</span>
          <span class="day">{{fmtDay(j.first_seen_at)}}</span>
        </button>
        <button v-for="c in w.changes.slice(0,4)" :key="'c'+c.job_id+c.at" class="event" @click="openJob(c.job_id)">
          <span class="badge sky">{{changeLabel(c.change_type)}}</span>
          <span class="pos">{{c.position}}</span>
          <span class="day">{{fmtDay(c.at)}}</span>
        </button>
      </div>
      <p v-else class="quiet">近 14 天暂无动态，有新岗位会第一时间出现在这里</p>
    </article>
  </div>
</div>
</template>

<style scoped>
.page{max-width:920px;margin:auto;padding:28px 24px 60px}
.head{margin-bottom:20px}
.head h1{display:flex;align-items:center;gap:9px;font-size:24px;margin:0;letter-spacing:-.01em}
.radar{color:var(--primary)}
.head p{margin:5px 0 0;font-size:13px}
.list{display:grid;gap:14px}
.item{padding:18px 20px}
.row{display:flex;justify-content:space-between;align-items:center;gap:12px}
.name{display:inline-flex;align-items:center;gap:9px;border:0;background:transparent;padding:0;font-size:16px;font-weight:750;color:var(--text-primary)}
.name:hover{color:var(--primary)}
.n{font-size:11.5px;font-weight:700;background:var(--primary-soft);color:var(--primary);padding:2px 8px;border-radius:99px}
.off{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--border);background:var(--surface);color:var(--text-muted);border-radius:9px;padding:6px 11px;font-size:12px}
.off:hover{color:var(--danger);border-color:var(--danger)}
.tags{display:flex;gap:6px;flex-wrap:wrap;margin-top:9px}
.feed{margin-top:13px;border-top:1px dashed var(--border);padding-top:11px;display:grid;gap:6px}
.feed-title{display:flex;align-items:center;gap:5px;margin:0 0 4px;font-size:12px;font-weight:700;color:var(--tag-violet)}
.event{display:flex;align-items:center;gap:10px;width:100%;border:0;background:transparent;padding:7px 9px;border-radius:9px;text-align:left;transition:background .15s}
.event:hover{background:var(--surface-subtle)}
.badge{flex:none;font-size:11px;font-weight:700;padding:2px 8px;border-radius:99px}
.badge.green{background:var(--tag-green-soft);color:var(--tag-green)}
.badge.sky{background:var(--tag-sky-soft);color:var(--tag-sky)}
.pos{flex:1;min-width:0;font-size:13px;color:var(--text-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.day{flex:none;font-size:12px;color:var(--text-muted)}
.quiet{margin:12px 0 0;font-size:12.5px;color:var(--text-muted)}
@media(max-width:768px){.page{padding:16px 16px 90px}}
</style>
