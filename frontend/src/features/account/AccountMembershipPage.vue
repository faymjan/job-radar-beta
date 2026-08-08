<script setup lang="ts">
import {
  BellRing,
  BrainCircuit,
  FileSearch,
  Radar,
  SlidersHorizontal,
  Sparkles,
  Target,
  UserRoundCheck,
} from 'lucide-vue-next'

const benefits = [
  { icon: Target, title: 'AI岗位深度匹配' },
  { icon: Radar, title: '个性化岗位推荐' },
  { icon: FileSearch, title: '简历×岗位匹配分析' },
  { icon: UserRoundCheck, title: '简历优化建议' },
  { icon: BellRing, title: '每日智能岗位雷达' },
  { icon: SlidersHorizontal, title: '高级筛选' },
  { icon: Target, title: '多条件岗位订阅' },
  { icon: BrainCircuit, title: 'AI求职分析' },
  { icon: Sparkles, title: 'AI面试准备' },
]
</script>

<template>
  <main class="vip-beta" aria-labelledby="vip-beta-title">
    <header>
      <span><Sparkles :size="17" />VIP BETA</span>
      <h1 id="vip-beta-title">JobRadar VIP</h1>
      <p>Beta 期间部分高级权益限时开放</p>
    </header>

    <section aria-labelledby="vip-benefits-title">
      <div class="section-heading">
        <h2 id="vip-benefits-title">未来 VIP 权益</h2>
        <p>正式会员服务将在后续版本上线</p>
      </div>
      <ul>
        <li v-for="benefit in benefits" :key="benefit.title">
          <component :is="benefit.icon" :size="19" />
          <span>{{ benefit.title }}</span>
        </li>
      </ul>
    </section>
  </main>
</template>

<style scoped>
.vip-beta{width:min(980px,100%);margin:auto;padding:6px 0 24px}.vip-beta>header{padding:28px 4px 26px;border-bottom:1px solid var(--border)}.vip-beta>header>span{display:inline-flex;align-items:center;gap:7px;color:var(--violet);font-size:12px;font-weight:800}.vip-beta h1{margin:10px 0 4px;font-size:30px}.vip-beta>header p{margin:0;color:var(--text-secondary);font-size:15px}.vip-beta section{margin-top:18px;padding:22px;border:1px solid var(--border);border-radius:8px;background:var(--surface);box-shadow:var(--shadow-sm)}.section-heading{display:flex;align-items:baseline;justify-content:space-between;gap:16px;padding-bottom:18px;border-bottom:1px solid var(--border)}.section-heading h2{margin:0;font-size:18px}.section-heading p{margin:0;color:var(--text-muted);font-size:13px}ul{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:20px 0 0;padding:0;list-style:none}li{display:flex;align-items:center;gap:9px;min-height:58px;padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--surface-subtle);color:var(--text-secondary);font-size:14px;font-weight:700}li svg{flex:0 0 auto;color:var(--violet)}@media(max-width:760px){.vip-beta{padding:0 0 18px}.vip-beta>header{padding:16px 2px 20px}.vip-beta h1{font-size:25px}.vip-beta section{padding:16px}.section-heading{align-items:flex-start;flex-direction:column;gap:4px}ul{grid-template-columns:1fr;gap:8px;margin-top:16px}li{min-height:52px}}
</style>
