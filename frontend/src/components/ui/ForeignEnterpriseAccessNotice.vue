<script setup lang="ts">
import { ArrowLeft, Crown, ShieldCheck } from 'lucide-vue-next'
</script>

<template>
  <section class="vip-access" aria-label="外企岗位 VIP 权益">
    <div class="access-heading">
      <span class="access-icon" aria-hidden="true"><Crown :size="20" /></span>
      <div>
        <span>外企岗位 · VIP 专享</span>
        <h2>该岗位的完整决策信息仅向 VIP 开放</h2>
      </div>
    </div>
    <p class="reason">该岗位已由后端依据可审计证据确认为外企岗位，免费账号仍可查看公开摘要。</p>
    <ul>
      <li><ShieldCheck :size="16" />完整岗位职责与任职要求</li>
      <li><ShieldCheck :size="16" />官方投递入口与新增提醒</li>
      <li><ShieldCheck :size="16" />AI 匹配、过筛率与面试率分析</li>
      <li><ShieldCheck :size="16" />岗位定向简历建议</li>
    </ul>
    <div class="access-actions">
      <RouterLink class="button upgrade" to="/jobs-next/account/membership">查看 VIP 方案</RouterLink>
      <RouterLink class="continue" to="/jobs-next"><ArrowLeft :size="16" />继续浏览岗位</RouterLink>
    </div>
  </section>
</template>

<style scoped>
.vip-access{padding:22px 20px 24px;border-block:1px solid color-mix(in srgb,var(--violet) 22%,var(--border));background:color-mix(in srgb,var(--violet-soft) 42%,var(--surface))}
.access-heading{display:flex;align-items:center;gap:11px}.access-icon{width:40px;height:40px;display:grid;flex:0 0 auto;place-items:center;border-radius:7px;background:var(--violet);color:white}.access-heading span{color:var(--violet);font-size:11px;font-weight:800}.access-heading h2{margin:2px 0 0;font-size:17px;line-height:1.4}.reason{margin:14px 0 12px;color:var(--text-secondary);font-size:13px;line-height:1.6}.vip-access ul{display:grid;grid-template-columns:1fr 1fr;gap:8px 14px;margin:0;padding:0;list-style:none}.vip-access li{display:flex;align-items:flex-start;gap:7px;color:var(--text-secondary);font-size:12px;line-height:1.45}.vip-access li svg{flex:0 0 auto;margin-top:1px;color:var(--violet)}.access-actions{display:flex;align-items:center;gap:14px;margin-top:18px}.upgrade{background:var(--violet);box-shadow:none}.continue{min-height:44px;display:inline-flex;align-items:center;gap:5px;color:var(--text-secondary);font-size:12px;font-weight:750;text-decoration:none}
@media(max-width:520px){.vip-access{padding:19px 16px 24px}.vip-access ul{grid-template-columns:1fr}.access-actions{align-items:stretch;flex-direction:column;gap:4px}.upgrade,.continue{width:100%;justify-content:center}.continue{order:-1}.access-heading h2{font-size:16px}}
</style>
