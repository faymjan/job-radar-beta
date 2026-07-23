<script setup lang="ts">
import { ArrowRight, Check, Crown, LockKeyhole, Sparkles } from 'lucide-vue-next'
</script>

<template>
  <section class="access" aria-labelledby="vip-access-title">
    <div class="hero">
      <span class="eyebrow"><Crown :size="15" /> 岗见 VIP</span>
      <h2 id="vip-access-title">不是再给你一份岗位合集，而是直接给出决策清单</h2>
      <p>普通版保留完整岗位库和投递管理；VIP 在你的画像上逐岗分析匹配、风险和下一步行动，帮你少筛、少猜、更快投。</p>
      <div class="hero-actions">
        <RouterLink class="button" to="/jobs-next/account#membership-plans"><Sparkles :size="17" />查看低成本会员方案</RouterLink>
        <RouterLink class="button secondary" to="/jobs-next">继续浏览全部岗位 <ArrowRight :size="17" /></RouterLink>
      </div>
      <small><LockKeyhole :size="13" />当前为普通账号，画像、推荐与简历分析不会在本账号运行</small>
    </div>

    <div class="comparison" role="table" aria-label="普通版与 VIP 功能对比">
      <div class="compare-head" role="row">
        <span role="columnheader">求职任务</span><strong role="columnheader">普通版</strong><strong role="columnheader">VIP</strong>
      </div>
      <div role="row"><span role="cell">搜索与筛选岗位</span><b role="cell"><Check :size="15" />全量岗位</b><b role="cell"><Check :size="15" />全量岗位</b></div>
      <div role="row"><span role="cell">收藏、投递状态和备注</span><b role="cell"><Check :size="15" />可用</b><b role="cell"><Check :size="15" />可用</b></div>
      <div role="row"><span role="cell">求职画像</span><b role="cell">—</b><b role="cell"><Check :size="15" />智能画像、诊断与可解释更新</b></div>
      <div role="row"><span role="cell">个性化岗位筛选</span><b role="cell">—</b><b role="cell"><Check :size="15" />岗位级精选</b></div>
      <div role="row"><span role="cell">投递决策</span><b role="cell">自行判断</b><b role="cell"><Check :size="15" />匹配分、优势、风险、行动项</b></div>
      <div role="row"><span role="cell">简历管理与定制</span><b role="cell">—</b><b role="cell"><Check :size="15" />多版本、岗位级修改建议、适配模板</b></div>
      <div role="row"><span role="cell">排序与时间优先级</span><b role="cell">更新 / 截止日期</b><b role="cell"><Check :size="15" />画像契合度 + 行动优先级</b></div>
    </div>
  </section>
</template>

<style scoped>
.access { width: min(1100px, 100%); margin: 28px auto; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); box-shadow: var(--shadow); }
.hero { padding: 44px 48px 38px; background: radial-gradient(circle at 88% 10%, color-mix(in srgb, var(--violet-soft) 72%, transparent), transparent 25rem), linear-gradient(135deg, color-mix(in srgb, var(--primary-soft) 48%, var(--surface)), var(--surface) 58%); }
.eyebrow { width: fit-content; display: flex; align-items: center; gap: 6px; margin-bottom: 16px; color: var(--violet); font-size: 11px; font-weight: 850; letter-spacing: .1em; }
h2 { max-width: 780px; margin: 0; font-size: clamp(25px, 3vw, 38px); line-height: 1.22; letter-spacing: -.025em; }
.hero > p { max-width: 760px; margin: 16px 0 23px; color: var(--text-secondary); font-size: 15px; line-height: 1.8; }
.hero-actions { display: flex; flex-wrap: wrap; gap: 10px; }
.hero > small { display: flex; align-items: center; gap: 5px; margin-top: 15px; color: var(--text-muted); }
.comparison { padding: 10px 30px 28px; }
.comparison > div { min-height: 54px; display: grid; grid-template-columns: minmax(180px, 1.1fr) minmax(170px, .8fr) minmax(280px, 1.35fr); gap: 20px; align-items: center; padding: 9px 16px; border-bottom: 1px solid var(--border); }
.comparison > div:last-child { border-bottom: 0; }
.comparison .compare-head { min-height: 44px; color: var(--text-muted); font-size: 11px; font-weight: 800; }
.compare-head strong:last-child { color: var(--violet); }
.comparison span { color: var(--text-secondary); }
.comparison b { display: flex; align-items: center; gap: 6px; color: var(--text-muted); font-size: 12px; font-weight: 650; }
.comparison b:last-child { color: var(--text-primary); }
.comparison b svg { color: var(--success); }
@media (max-width: 700px) {
  .access { margin: 10px auto 90px; }
  .hero { padding: 28px 20px; }
  .comparison { padding: 8px 12px 18px; overflow-x: auto; }
  .comparison > div { min-width: 700px; }
}
</style>
