<script setup lang="ts">
import{computed,nextTick,ref,watch}from'vue';
import{useRouter}from'vue-router';
import{useQuery,useMutation,useQueryClient}from'@tanstack/vue-query';
import{Sparkles,SendHorizonal,ThumbsUp,ThumbsDown,Ban,MapPin,Trash2,Bot}from'lucide-vue-next';
import{sendCurateChat,getCurateHistory,clearCurateHistory,sendFeedback}from'../../api/curate';
import{useUiStore}from'../../stores/ui';
import type{CurateJob,FeedbackKind}from'../../types';

interface ChatItem{role:'user'|'assistant';content:string;jobs?:CurateJob[]}

const router=useRouter(),qc=useQueryClient(),ui=useUiStore();
const input=ref(''),live=ref<ChatItem[]>([]),scrollBox=ref<HTMLElement>();
const historyQ=useQuery({queryKey:['curate-history'],queryFn:({signal})=>getCurateHistory(signal),staleTime:30000});
const history=computed<ChatItem[]>(()=>(historyQ.data.value?.items||[]).map(m=>({role:m.role,content:m.content})));
const items=computed(()=>[...history.value,...live.value]);

const chatMutation=useMutation({mutationFn:(msg:string)=>sendCurateChat(msg),
  onSuccess:d=>{live.value=[...live.value,{role:'assistant',content:d.reply,jobs:d.jobs}];scroll()},
  onError:(e:any)=>{live.value=[...live.value,{role:'assistant',content:`出了点小状况(${e?.message||'网络异常'}), 请再试一次。`}];scroll()}});
const feedbackMutation=useMutation({mutationFn:(p:{job:CurateJob;kind:FeedbackKind})=>sendFeedback({job_id:p.job.job_id,kind:p.kind,company:p.job.company,position:p.job.position}),
  onSuccess:(_d,v)=>{const msg={liked:'已记下你的偏好, 类似岗位会多推',not_interested:'已记下, 类似岗位会少出现',applied_failed:'已记下这次结果, 后续推荐会参考',hide_company:'已屏蔽该公司, 不会再推荐'}[v.kind];ui.toast(msg)}});

const send=()=>{const msg=input.value.trim();if(!msg||chatMutation.isPending.value)return;live.value=[...live.value,{role:'user',content:msg}];input.value='';scroll();chatMutation.mutate(msg)};
const clearAll=()=>{clearCurateHistory().then(()=>{live.value=[];qc.invalidateQueries({queryKey:['curate-history']});ui.toast('对话已清空')})};
const scroll=()=>nextTick(()=>{const el=scrollBox.value;if(el)el.scrollTop=el.scrollHeight});
watch(items,scroll);
const openJob=(j:CurateJob)=>router.push(`/jobs-next/job/${encodeURIComponent(j.job_id)}`);
const deadline=(s?:string)=>({ROLLING:'长期开放',UNKNOWN:'截止未知',OPEN:'正在开放',CLOSING_SOON:'即将截止',DUE_TODAY:'今日截止',EXPIRED:'已截止',OFFICIAL_CLOSED:'已关闭'} as Record<string,string>)[s||'']||'';
const deadlineCls=(s?:string)=>({DUE_TODAY:'rose',CLOSING_SOON:'amber',OPEN:'green',ROLLING:'sky'} as Record<string,string>)[s||'']||'neutral';
const overtimeTag=(n?:number)=>n!=null&&n>=4?{t:'加班偏多',c:'amber'}:n!=null&&n<=2?{t:'加班少',c:'green'}:null;
const SUGGESTIONS=[
  '我想找福利待遇好、少加班的岗位',
  '杭州的算法或后端开发岗',
  '国企央企, 稳定一点的',
  '游戏公司, 氛围好一点',
  '上海的金融/量化方向'];
</script>

<template>
<div class="page">
  <header class="head">
    <div>
      <h1><Sparkles :size="21" class="sp"/>岗位精选</h1>
      <p class="muted">像聊天一样说出你的要求，AI 结合公司风评帮你挑岗位，并会从你的反馈中持续学习</p>
    </div>
    <button v-if="items.length" class="clear" @click="clearAll"><Trash2 :size="14"/>清空对话</button>
  </header>

  <div ref="scrollBox" class="chat panel">
    <div v-if="!items.length" class="hello">
      <div class="bot-avatar big"><Bot :size="26"/></div>
      <h2>告诉我你想要什么样的工作</h2>
      <p>比如城市、方向、福利、加班接受度……说得越具体，推荐越准。</p>
      <div class="sugg">
        <button v-for="s in SUGGESTIONS" :key="s" @click="input=s;send()">{{s}}</button>
      </div>
    </div>

    <template v-for="(m,i) in items" :key="i">
      <div class="msg" :class="m.role">
        <div v-if="m.role==='assistant'" class="bot-avatar"><Bot :size="16"/></div>
        <div class="bubble">
          <p class="text">{{m.content}}</p>
          <div v-if="m.jobs?.length" class="jobs">
            <article v-for="j in m.jobs" :key="j.job_id" class="job">
              <button class="j-main" @click="openJob(j)">
                <b>{{j.position}}</b>
                <span class="j-meta">{{j.company}}<template v-if="j.location"> · <MapPin :size="12"/>{{j.location}}</template></span>
                <span class="j-tags">
                  <span class="tag" :class="deadlineCls(j.deadline_status)">{{deadline(j.deadline_status)}}</span>
                  <span v-if="j.batch" class="tag neutral">{{j.batch}}</span>
                  <template v-if="j.reputation">
                    <span v-if="overtimeTag(j.reputation.overtime)" class="tag" :class="overtimeTag(j.reputation.overtime)!.c">{{overtimeTag(j.reputation.overtime)!.t}}</span>
                    <span v-if="(j.reputation.benefits||0)>=4" class="tag violet">福利好</span>
                  </template>
                </span>
              </button>
              <div class="j-fb">
                <button title="感兴趣" :aria-label="`对${j.company}${j.position}感兴趣`" @click="feedbackMutation.mutate({job:j,kind:'liked'})"><ThumbsUp :size="14"/></button>
                <button title="不感兴趣" :aria-label="`对${j.company}${j.position}不感兴趣`" @click="feedbackMutation.mutate({job:j,kind:'not_interested'})"><ThumbsDown :size="14"/></button>
                <button title="投递未通过" :aria-label="`${j.company}${j.position}投递未通过`" @click="feedbackMutation.mutate({job:j,kind:'applied_failed'})"><Ban :size="14"/></button>
              </div>
            </article>
          </div>
        </div>
      </div>
    </template>

    <div v-if="chatMutation.isPending.value" class="msg assistant">
      <div class="bot-avatar"><Bot :size="16"/></div>
      <div class="bubble typing"><i/><i/><i/></div>
    </div>
  </div>

  <div class="composer">
    <input v-model="input" class="field" placeholder="说说你的要求, 比如: 深圳 后端 不加班 福利好…"
           @keydown.enter="send" maxlength="600"/>
    <button class="button send" :disabled="!input.trim()||chatMutation.isPending.value" @click="send" aria-label="发送">
      <SendHorizonal :size="17"/>
    </button>
  </div>
</div>
</template>

<style scoped>
.page{max-width:860px;margin:auto;padding:24px 24px 28px;display:flex;flex-direction:column;height:calc(100dvh - 64px)}
.head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:14px}
.head h1{display:flex;align-items:center;gap:8px;font-size:22px;margin:0;letter-spacing:-.01em}
.sp{color:var(--tag-violet)}
.head p{margin:4px 0 0;font-size:12.5px}
.clear{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--border);background:var(--surface);color:var(--text-muted);border-radius:9px;padding:6px 11px;font-size:12px}
.clear:hover{color:var(--danger);border-color:var(--danger)}
.chat{flex:1;min-height:0;overflow-y:auto;padding:20px;display:flex;flex-direction:column;gap:14px}
.hello{margin:auto;text-align:center;max-width:520px;padding:30px 10px}
.hello h2{margin:14px 0 6px;font-size:19px}
.hello p{margin:0 0 18px;color:var(--text-muted);font-size:13px}
.sugg{display:flex;flex-wrap:wrap;gap:8px;justify-content:center}
.sugg button{border:1px solid var(--border-strong);background:var(--surface);color:var(--text-secondary);border-radius:99px;padding:8px 15px;font-size:12.5px;transition:all .15s}
.sugg button:hover{border-color:var(--primary);color:var(--primary);background:var(--primary-soft)}
.msg{display:flex;gap:9px;align-items:flex-start}
.msg.user{justify-content:flex-end}
.bot-avatar{width:30px;height:30px;flex:none;display:grid;place-items:center;border-radius:10px;background:var(--primary-grad);color:#fff}
.bot-avatar.big{width:56px;height:56px;border-radius:18px;margin:auto}
.bubble{max-width:min(640px,86%);padding:11px 15px;border-radius:14px;font-size:13.5px;line-height:1.75;white-space:pre-wrap;word-break:break-word}
.msg.assistant .bubble{background:var(--surface-subtle);border:1px solid var(--border);border-top-left-radius:4px}
.msg.user .bubble{background:var(--primary);color:#fff;border-top-right-radius:4px}
.text{margin:0}
.typing{display:flex;gap:5px;padding:15px 17px}
.typing i{width:7px;height:7px;border-radius:50%;background:var(--text-muted);animation:blink 1.2s infinite}
.typing i:nth-child(2){animation-delay:.2s}.typing i:nth-child(3){animation-delay:.4s}
@keyframes blink{0%,80%,100%{opacity:.25}40%{opacity:1}}
.jobs{display:grid;gap:9px;margin-top:12px}
.job{display:flex;gap:6px;background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:11px 13px;transition:border-color .15s,box-shadow .15s}
.job:hover{border-color:color-mix(in srgb,var(--primary) 40%,var(--border));box-shadow:var(--shadow)}
.j-main{flex:1;min-width:0;border:0;background:transparent;text-align:left;padding:0;color:inherit}
.j-main b{display:block;font-size:13.5px;line-height:1.5;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.j-meta{display:block;margin-top:3px;font-size:12px;color:var(--text-muted)}
.j-tags{display:flex;gap:5px;flex-wrap:wrap;margin-top:7px}
.j-fb{display:flex;flex-direction:column;gap:4px}
.j-fb button{width:28px;height:28px;display:grid;place-items:center;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text-muted);transition:all .13s}
.j-fb button:hover{color:var(--primary);border-color:var(--primary)}
.j-fb button:nth-child(2):hover{color:var(--warning);border-color:var(--warning)}
.j-fb button:nth-child(3):hover{color:var(--danger);border-color:var(--danger)}
.composer{display:flex;gap:10px;margin-top:14px}
.composer .field{flex:1;border-radius:13px;height:48px}
.send{width:52px;border-radius:13px;padding:0}
@media(max-width:768px){.page{height:calc(100dvh - 56px - 64px);padding:14px 14px 16px}.chat{padding:14px}.bubble{max-width:92%}}
</style>
