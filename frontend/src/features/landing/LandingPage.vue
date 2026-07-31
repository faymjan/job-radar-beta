<script setup lang="ts">
import {
  ArrowRight,
  BookmarkCheck,
  Bot,
  BriefcaseBusiness,
  Building2,
  Check,
  Database,
  FileSearch,
  Fingerprint,
  LayoutList,
  Radar,
  Route,
  ShieldCheck,
  Sparkles,
  UserRoundSearch,
} from 'lucide-vue-next'

const capabilities = [
  { icon: LayoutList, title: '岗位拆分', text: '把合集、公告和表格拆成独立岗位，职责、地点与截止时间逐项可读。' },
  { icon: Building2, title: '公司库', text: '按公司聚合招聘机会与公开资料，连续查看同一企业的全部岗位。' },
  { icon: Bot, title: 'AI 推荐', text: '结合真实岗位和你的目标给出推荐，保留依据，不用虚构分数代替判断。' },
  { icon: UserRoundSearch, title: '画像分析', text: '整理教育、经历、技能与偏好，形成可确认、可随时调整的求职画像。' },
  { icon: BookmarkCheck, title: '收藏关注', text: '关注公司和岗位变化，把想投、待核验与即将截止集中管理。' },
  { icon: Route, title: '投递跟踪', text: '从想投到 Offer 记录每一步，按账号隔离个人进度和求职材料。' },
]

const trust = [
  { icon: Database, title: '多来源整理', text: '表格、公告与官方招聘页统一汇入' },
  { icon: Radar, title: '持续更新', text: '保留来源、更新时间与变化状态' },
  { icon: ShieldCheck, title: '账号隔离', text: '画像、收藏和投递记录彼此独立' },
  { icon: Fingerprint, title: '字段统一', text: '公司、岗位、地点和届别口径一致' },
]
</script>

<template>
  <div class="landing-page">
    <section class="hero" aria-labelledby="landing-title">
      <div class="hero-copy">
        <span class="eyebrow"><Sparkles :size="14" />所向有信 · 全网岗位工作台</span>
        <h1 id="landing-title">把分散的招聘信息<br>拆成看得懂的单岗位</h1>
        <p>统一整理来源、字段和更新状态，再按你的目标筛选、匹配与跟踪，让每一次查看都能直接进入下一步行动。</p>
        <div class="hero-actions">
          <a class="primary-action" href="/login">登录开始使用<ArrowRight :size="17" /></a>
          <a class="secondary-action" href="/login?tab=reg">邀请码注册</a>
        </div>
        <div class="hero-proof" aria-label="产品原则">
          <span><Check :size="14" />真实来源</span><span><Check :size="14" />逐岗拆分</span><span><Check :size="14" />可追溯匹配</span>
        </div>
      </div>

      <div class="workspace-preview" aria-label="岗位工作台界面预览">
        <header><span><i></i><i></i><i></i></span><strong>岗位库 · 统一视图</strong><em>持续更新</em></header>
        <div class="preview-toolbar"><FileSearch :size="17" /><span>搜索公司、岗位、行业或技能</span><b>筛选</b></div>
        <div class="preview-body">
          <aside><small>工作地点</small><strong>全国 · 远程</strong><small>招聘对象</small><strong>应届生 · 不限届别</strong><small>更新时间</small><strong>最近 7 天</strong></aside>
          <section>
            <div class="preview-count"><b>16,000+</b><span>条招聘机会，持续拆分与核验</span></div>
            <article><span class="company-mark">01</span><div><h3>产品与业务设计</h3><p>上海 · 杭州 · 深圳　应届生</p><small>岗位职责与申请条件已分列</small></div><em>值得关注</em></article>
            <article><span class="company-mark alt">02</span><div><h3>解决方案与技术顾问</h3><p>北京 · 广州　校招 / 实习</p><small>来源、截止时间与更新状态可追溯</small></div><em>信息完整</em></article>
          </section>
        </div>
      </div>
    </section>

    <section class="capabilities" aria-labelledby="capabilities-title">
      <header><span>从发现到跟进</span><h2 id="capabilities-title">一套连续的求职工作流</h2><p>岗位不是静态链接。把查找、判断、准备和跟进放进同一个可持续更新的工作台。</p></header>
      <div class="capability-grid">
        <article v-for="item in capabilities" :key="item.title">
          <component :is="item.icon" :size="21" />
          <h3>{{ item.title }}</h3>
          <p>{{ item.text }}</p>
        </article>
      </div>
    </section>

    <section class="trust" aria-labelledby="trust-title">
      <div class="trust-copy"><span>数据可信</span><h2 id="trust-title">知道信息从哪里来，也知道它何时变化</h2><p>不把未拆分合集冒充独立岗位，不用不可解释的百分比替代事实。</p></div>
      <div class="trust-grid">
        <div v-for="item in trust" :key="item.title"><component :is="item.icon" :size="20" /><span><strong>{{ item.title }}</strong><small>{{ item.text }}</small></span></div>
      </div>
    </section>

    <section class="closing-cta">
      <BriefcaseBusiness :size="28" />
      <div><h2>把下一份机会，整理成可以行动的清单</h2><p>登录继续使用岗位库，或用邀请码创建你的独立求职空间。</p></div>
      <div><a href="/login">登录</a><a class="register" href="/login?tab=reg">邀请码注册<ArrowRight :size="16" /></a></div>
    </section>

    <footer><strong>所向有信</strong><span>招聘信息逐岗拆分 · 数据按账号隔离</span><nav><a href="/jobs-next">岗位库</a><a href="/jobs-next/companies">公司库</a><a href="/login">登录</a></nav></footer>
  </div>
</template>

<style scoped>
.landing-page{background:#f5f7fb;color:#202534}.hero{min-height:calc(100vh - 64px);padding:72px max(24px,calc((100vw - 1180px)/2)) 54px;position:relative;overflow:hidden;background:linear-gradient(145deg,#eef2f8 0%,#f8f9fc 47%,#eff0fb 100%)}.hero::before{content:"";position:absolute;inset:0;background:radial-gradient(circle at 12% 5%,rgb(96 111 222 / 14%),transparent 34%),radial-gradient(circle at 88% 30%,rgb(32 177 168 / 10%),transparent 30%);pointer-events:none}.hero-copy{position:relative;z-index:1;max-width:850px;margin:0 auto;text-align:center}.eyebrow{display:inline-flex;align-items:center;gap:7px;margin-bottom:20px;color:#565fc7;font-size:12px;font-weight:820}.hero h1{margin:0;color:#182134;font-size:clamp(42px,6vw,72px);line-height:1.08;letter-spacing:0;font-weight:850}.hero-copy>p{max-width:760px;margin:24px auto 0;color:#5a6478;font-size:17px;line-height:1.75}.hero-actions{display:flex;justify-content:center;gap:10px;margin-top:28px}.hero-actions a{min-height:48px;display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:0 22px;border-radius:8px;font-size:14px;font-weight:780;text-decoration:none}.primary-action{background:#5b63d3;color:#fff;box-shadow:0 10px 24px rgb(67 74 178 / 20%)}.primary-action:hover{background:#4f57c5}.secondary-action{border:1px solid #cfd4e5;background:rgb(255 255 255 / 72%);color:#30384c}.secondary-action:hover{border-color:#9ea5ca;background:#fff}.hero-proof{display:flex;justify-content:center;gap:20px;margin-top:20px;color:#687286;font-size:12px}.hero-proof span{display:flex;align-items:center;gap:5px}.hero-proof svg{color:#12a89d}
.workspace-preview{position:relative;z-index:1;width:min(1080px,100%);margin:46px auto 0;overflow:hidden;border:1px solid rgb(166 176 200 / 45%);border-radius:8px;background:rgb(255 255 255 / 82%);box-shadow:0 24px 70px rgb(40 52 83 / 16%);backdrop-filter:blur(16px)}.workspace-preview>header{height:44px;display:grid;grid-template-columns:1fr auto 1fr;align-items:center;padding:0 16px;border-bottom:1px solid #e4e8f0;background:#f9fafc;color:#536077;font-size:12px}.workspace-preview>header>span{display:flex;gap:5px}.workspace-preview>header i{width:8px;height:8px;border-radius:50%;background:#c8cfdd}.workspace-preview>header strong{font-weight:750}.workspace-preview>header em{justify-self:end;color:#169b91;font-style:normal;font-size:11px}.preview-toolbar{height:50px;display:flex;align-items:center;gap:9px;margin:14px 16px 10px;padding:0 14px;border:1px solid #dfe4ed;border-radius:7px;color:#8a93a6;font-size:12px}.preview-toolbar b{margin-left:auto;padding:6px 10px;border-radius:6px;background:#eef0ff;color:#5962c9}.preview-body{display:grid;grid-template-columns:200px minmax(0,1fr);gap:14px;padding:0 16px 16px}.preview-body aside{display:flex;flex-direction:column;padding:16px;border-right:1px solid #e6e9f0;text-align:left}.preview-body aside small{margin:8px 0 4px;color:#949cad;font-size:10px}.preview-body aside small:first-child{margin-top:0}.preview-body aside strong{color:#4a5366;font-size:12px}.preview-body section{min-width:0}.preview-count{height:42px;display:flex;align-items:baseline;gap:9px;border-bottom:1px solid #e5e8ef;color:#747e91;font-size:11px}.preview-count b{color:#535dca;font-size:20px}.preview-body article{min-height:74px;display:grid;grid-template-columns:38px minmax(0,1fr) auto;align-items:center;gap:12px;padding:10px 4px;border-bottom:1px solid #e7eaf0;text-align:left}.company-mark{width:34px;height:34px;display:grid;place-items:center;border-radius:7px;background:#e8f7f5;color:#159b91;font-size:10px;font-weight:850}.company-mark.alt{background:#eeefff;color:#5962c9}.preview-body h3{margin:0;color:#323a4c;font-size:13px}.preview-body p{margin:3px 0;color:#737d90;font-size:10px}.preview-body article small{color:#9aa2b1;font-size:9px}.preview-body article em{padding:5px 7px;border-radius:5px;background:#edf8f5;color:#198b82;font-size:9px;font-style:normal;white-space:nowrap}
.capabilities{padding:76px max(24px,calc((100vw - 1180px)/2));background:#fff}.capabilities>header{max-width:680px}.capabilities>header span,.trust-copy>span{color:#5962c9;font-size:11px;font-weight:850}.capabilities h2,.trust h2,.closing-cta h2{margin:7px 0 0;color:#202738;font-size:28px;line-height:1.3}.capabilities>header p,.trust-copy p{margin:12px 0 0;color:#6e7789;font-size:14px;line-height:1.7}.capability-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:34px}.capability-grid article{min-height:172px;padding:22px;border:1px solid #e3e7ef;border-radius:8px;background:#fbfcfe}.capability-grid svg{color:#5b63d3}.capability-grid h3{margin:16px 0 7px;color:#252d3e;font-size:16px}.capability-grid p{margin:0;color:#70798a;font-size:13px;line-height:1.65}
.trust{display:grid;grid-template-columns:.9fr 1.1fr;gap:70px;padding:66px max(24px,calc((100vw - 1180px)/2));background:#202a38}.trust h2{color:#fff}.trust-copy p{color:rgb(255 255 255 / 62%)}.trust-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}.trust-grid>div{min-height:86px;display:flex;align-items:center;gap:12px;padding:14px;border:1px solid rgb(255 255 255 / 9%);border-radius:7px;background:rgb(255 255 255 / 4%);color:#6ed1c9}.trust-grid span{display:grid;gap:3px}.trust-grid strong{color:#fff;font-size:13px}.trust-grid small{color:rgb(255 255 255 / 58%);font-size:11px;line-height:1.5}
.closing-cta{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:20px;padding:54px max(24px,calc((100vw - 1180px)/2));background:#eef0ff;color:#5b63d3}.closing-cta h2{font-size:22px}.closing-cta p{margin:6px 0 0;color:#687185;font-size:13px}.closing-cta>div:last-child{display:flex;gap:8px}.closing-cta a{min-height:42px;display:inline-flex;align-items:center;gap:6px;padding:0 16px;border:1px solid #c9cee1;border-radius:7px;background:#fff;color:#343c50;font-size:13px;font-weight:750;text-decoration:none}.closing-cta a.register{border-color:#5b63d3;background:#5b63d3;color:#fff}
footer{min-height:96px;display:flex;align-items:center;gap:16px;padding:0 max(24px,calc((100vw - 1180px)/2));background:#18222f;color:rgb(255 255 255 / 58%);font-size:12px}footer strong{color:#fff;font-size:14px}footer nav{margin-left:auto;display:flex;gap:16px}footer a{color:rgb(255 255 255 / 68%);text-decoration:none}
@media(max-width:760px){.hero{min-height:auto;padding:48px 16px 38px}.hero h1{font-size:40px}.hero-copy>p{font-size:15px;line-height:1.65}.hero-actions{display:grid}.hero-actions a{width:100%}.hero-proof{flex-wrap:wrap;gap:8px 14px}.workspace-preview{margin-top:34px}.workspace-preview>header{grid-template-columns:1fr auto}.workspace-preview>header strong{display:none}.preview-body{grid-template-columns:1fr;padding-inline:11px}.preview-body aside{display:none}.preview-toolbar{margin-inline:11px}.preview-body article{grid-template-columns:34px minmax(0,1fr)}.preview-body article em{display:none}.capabilities{padding:54px 16px}.capabilities h2,.trust h2{font-size:24px}.capability-grid{grid-template-columns:1fr;gap:9px}.capability-grid article{min-height:auto}.trust{grid-template-columns:1fr;gap:28px;padding:50px 16px}.trust-grid{grid-template-columns:1fr}.closing-cta{grid-template-columns:1fr;padding:44px 16px}.closing-cta>svg{display:none}.closing-cta>div:last-child{display:grid}.closing-cta a{justify-content:center}footer{min-height:130px;align-items:flex-start;flex-direction:column;gap:5px;padding:28px 16px}footer nav{margin:10px 0 0}}
.hero{min-height:auto;padding-top:56px;padding-bottom:8px}.hero h1{font-size:clamp(42px,5.5vw,64px)}.workspace-preview{margin-top:34px}
@media(max-width:760px){.hero{padding-top:36px;padding-bottom:30px}.hero h1{font-size:34px}.hero-copy>p{margin-top:18px;font-size:15px;line-height:1.6}.hero-actions{margin-top:22px}.hero-proof{margin-top:16px}.workspace-preview{margin-top:24px}.preview-toolbar{height:44px;margin-top:10px;margin-bottom:7px}.preview-body article{min-height:63px;padding-block:7px}.preview-body article:nth-of-type(3){display:none}}
</style>
