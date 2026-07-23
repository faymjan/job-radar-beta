<script setup lang="ts">
import { computed, reactive } from 'vue'
import { CircleAlert, CloudCog, KeyRound, Save, ShieldCheck } from 'lucide-vue-next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { getSessionRole } from '../../api/client'
import { getManagedSources, updateManagedSource } from '../../api/admin'
import type { ManagedSource } from '../../types'
import ErrorState from '../../components/ui/ErrorState.vue'
import SkeletonList from '../jobs/SkeletonList.vue'
import { useUiStore } from '../../stores/ui'

const isSuperadmin=getSessionRole()==='superadmin';const drafts=reactive<Record<string,{sourceUrl:string;operatorNote:string;authState:ManagedSource['authState'];enabled:boolean}>>({})
const ui=useUiStore();const queryClient=useQueryClient();const query=useQuery({queryKey:['managed-sources'],queryFn:getManagedSources,enabled:isSuperadmin})
const draft=(source:ManagedSource)=>drafts[source.sourceId]||(drafts[source.sourceId]={sourceUrl:source.sourceUrl,operatorNote:source.operatorNote,authState:source.authState,enabled:source.enabled})
const mutation=useMutation({mutationFn:(source:ManagedSource)=>updateManagedSource(source.sourceId,draft(source)),onSuccess:()=>{queryClient.invalidateQueries({queryKey:['managed-sources']});ui.toast('来源设置已保存并写入审计日志')},onError:(error)=>ui.toast(error instanceof Error?error.message:'保存失败')})
const needsAction=computed(()=>query.data.value?.items.filter(item=>item.authState==='reauth_required'||item.state==='error').length||0)
const stateLabel=(source:ManagedSource)=>source.authState==='reauth_required'?'需要重新授权':source.state==='live_ok'?'运行正常':source.state==='error'?'采集异常':source.state==='unavailable'?'当前不可用':'尚未运行'
</script>
<template>
  <main class="sources-page">
    <section v-if="!isSuperadmin" class="forbidden"><ShieldCheck/><h1>仅超级管理员可访问</h1><p>来源链接、授权状态和替换操作不会向普通管理员公开。</p></section>
    <template v-else>
      <header class="source-head"><div><span>SUPERADMIN · SOURCES</span><h1>来源与授权中心</h1><p>公开来源由服务器定时监控；登录型表格失效后，在这里处理重新授权或更换链接。</p></div><aside><CircleAlert/><strong>{{needsAction}}</strong><small>项需要处理</small></aside></header>
      <section class="security-note"><KeyRound/><div><strong>不在服务器保存第三方密码或浏览器 Cookie</strong><p>{{query.data.value?.security.message}}</p></div></section>
      <section class="monitoring-path" aria-label="来源监控方式">
        <article><span>01</span><strong>公开官网与 ATS</strong><p>服务器定时直接读取匿名公开接口，失败时保留旧岗位并告警。</p></article>
        <article><span>02</span><strong>需要登录的表格</strong><p>在已获授权的电脑保持登录，由本地同步桥签名上传快照。</p></article>
        <article><span>03</span><strong>登录失效</strong><p>这里只显示“需要重新授权”，在授权电脑重新登录后继续同步，不上传密码和 Cookie。</p></article>
      </section>
      <SkeletonList v-if="query.isPending.value"/>
      <ErrorState v-else-if="query.isError.value" :error="query.error.value" @retry="query.refetch()"/>
      <section v-else class="source-list">
        <article v-for="source in query.data.value?.items" :key="source.sourceId" :class="{attention:source.authState==='reauth_required'||source.state==='error'}">
          <header><span class="source-icon"><CloudCog/></span><div><h2>{{source.name}}</h2><p>{{source.provider}} · {{source.capability==='direct'?'服务器直接监控':'需要有权访问的浏览器同步'}}</p></div><em :class="source.authState">{{stateLabel(source)}}</em></header>
          <div class="facts"><span>当前岗位 <b>{{source.jobCount}}</b></span><span>连续失败 <b>{{source.consecutiveFailures}}</b></span><span>最近成功 {{source.lastSuccessAt?.slice(0,16).replace('T',' ')||'暂无'}}</span></div>
          <label>来源地址<input v-model="draft(source).sourceUrl" :disabled="source.capability==='direct'" type="url"/></label>
          <div class="settings"><label>授权状态<select v-model="draft(source).authState"><option value="healthy">正常</option><option value="reauth_required">需要重新授权</option><option value="invalid">链接失效</option><option value="unknown">待确认</option></select></label><label>处理备注<input v-model="draft(source).operatorNote" placeholder="记录重新授权或链接更换情况"/></label></div>
          <footer><span>{{source.detail}}</span><button type="button" :disabled="mutation.isPending.value" @click="mutation.mutate(source)"><Save :size="16"/>保存</button></footer>
        </article>
      </section>
    </template>
  </main>
</template>
<style scoped>
.sources-page{width:min(1320px,100%);margin:auto;padding:20px 24px 90px}.source-head{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:25px 27px;border:1px solid var(--border);border-radius:17px;background:linear-gradient(125deg,var(--primary-soft),var(--surface) 52%,var(--orange-soft));box-shadow:var(--shadow)}.source-head span{color:var(--primary);font-size:10px;font-weight:900;letter-spacing:.14em}.source-head h1{margin:4px 0;font-size:27px}.source-head p{margin:0;color:var(--text-secondary)}.source-head aside{min-width:145px;display:grid;grid-template-columns:auto 1fr;align-items:center;gap:2px 9px;padding:14px;border-radius:13px;background:var(--glass-bg-strong);color:var(--warning);box-shadow:var(--glass-shadow)}.source-head aside svg{grid-row:1/3}.source-head aside strong{font-size:25px}.source-head aside small{color:var(--text-muted)}.security-note{display:flex;gap:10px;margin:12px 0;padding:14px 16px;border:1px solid color-mix(in srgb,var(--teal) 25%,var(--border));border-radius:12px;background:var(--teal-soft);color:var(--teal)}.security-note p{margin:2px 0 0;color:var(--text-secondary);font-size:11px}.source-list{display:grid;gap:10px}.source-list article{padding:17px;border:1px solid var(--border);border-left:4px solid var(--success);border-radius:13px;background:var(--surface);box-shadow:var(--shadow-sm)}.source-list article.attention{border-left-color:var(--warning)}article>header{display:grid;grid-template-columns:42px minmax(0,1fr) auto;align-items:center;gap:10px}.source-icon{width:42px;height:42px;display:grid;place-items:center;border-radius:11px;background:var(--primary-soft);color:var(--primary)}h2{margin:0;font-size:16px}header p{margin:2px 0 0;color:var(--text-muted);font-size:11px}header em{padding:5px 8px;border-radius:6px;background:var(--surface-subtle);color:var(--text-secondary);font-size:10px;font-style:normal;font-weight:800}.facts{display:flex;gap:18px;margin:13px 0;color:var(--text-muted);font-size:10px}.facts b{color:var(--text-primary)}label{display:grid;gap:5px;color:var(--text-muted);font-size:10px}input,select{min-height:42px;padding:0 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle);color:var(--text-primary)}.settings{display:grid;grid-template-columns:190px 1fr;gap:9px;margin-top:9px}article footer{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:12px;padding-top:12px;border-top:1px solid var(--border)}footer span{color:var(--text-muted);font-size:10px}footer button{min-height:42px;display:flex;align-items:center;gap:6px;padding:0 14px;border:0;border-radius:8px;background:var(--primary);color:var(--on-primary);font-weight:800}.forbidden{min-height:55vh;display:grid;place-content:center;justify-items:center;text-align:center}.forbidden svg{color:var(--primary)}.forbidden h1{margin:10px 0 0}.forbidden p{color:var(--text-muted)}
.monitoring-path{display:grid;grid-template-columns:repeat(3,1fr);gap:9px;margin:0 0 12px}.monitoring-path article{padding:14px 15px;border:1px solid var(--border);border-radius:12px;background:var(--surface);box-shadow:var(--shadow-sm)}.monitoring-path span{display:block;color:var(--orange);font-size:10px;font-weight:850;letter-spacing:.08em}.monitoring-path strong{display:block;margin-top:3px;color:var(--text-primary);font-size:13px}.monitoring-path p{margin:4px 0 0;color:var(--text-muted);font-size:11px;line-height:1.55}
@media(max-width:700px){.sources-page{padding:12px 12px 84px}.source-head{align-items:flex-start;flex-direction:column;padding:19px}.source-head aside{width:100%}.monitoring-path{grid-template-columns:1fr}.settings{grid-template-columns:1fr}.facts{flex-wrap:wrap}article>header{grid-template-columns:42px 1fr}header em{grid-column:1/-1;width:max-content}}
</style>
