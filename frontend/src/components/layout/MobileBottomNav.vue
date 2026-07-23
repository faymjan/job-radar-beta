<script setup lang="ts">
import { BriefcaseBusiness, Building2, Sparkles, ChartNoAxesColumn, UserRound } from 'lucide-vue-next'
</script>

<template>
  <nav class="mobile" aria-label="移动端导航">
    <RouterLink to="/jobs-next"><BriefcaseBusiness />岗位库</RouterLink>
    <RouterLink to="/jobs-next/companies"><Building2 />公司</RouterLink>
    <RouterLink to="/jobs-next/recommendations" class="vip-link"><Sparkles />VIP精选<span>VIP</span></RouterLink>
    <RouterLink to="/jobs-next/applications"><ChartNoAxesColumn />进度</RouterLink>
    <RouterLink to="/jobs-next/account"><UserRound />我的</RouterLink>
  </nav>
</template>

<style scoped>
.mobile { display: none; }
@media(max-width:768px) {
  .mobile { position: fixed; z-index: 40; bottom: 0; left: 0; right: 0; height: calc(58px + env(safe-area-inset-bottom)); padding-bottom: env(safe-area-inset-bottom); display: grid; grid-template-columns: repeat(5, 1fr); background: var(--glass-bg-strong); border-top: 1px solid var(--glass-border); -webkit-backdrop-filter:saturate(150%) blur(var(--glass-blur));backdrop-filter:saturate(150%) blur(var(--glass-blur));box-shadow:0 -10px 30px color-mix(in srgb,var(--text-primary) 8%,transparent); }
  .mobile a { position: relative; min-width: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px; color: var(--text-muted); font-size: 10px; text-decoration: none; }
  .mobile svg { width: 20px; }
  .mobile a.router-link-active { color: var(--primary); }
  .vip-link span { position: absolute; top: 5px; left: calc(50% + 9px); padding: 1px 3px; border-radius: 3px; background: var(--violet); color: #fff; font-size: 7px; font-weight: 900; }
}
</style>
