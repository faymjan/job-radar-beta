<script setup lang="ts">
import { FileText, IdCard, Moon, Sun } from 'lucide-vue-next'
import AccountMenu from './AccountMenu.vue'
import { useUiStore } from '../../stores/ui'
const ui = useUiStore()
</script>

<template>
  <header class="header">
    <RouterLink class="brand" to="/jobs-next" aria-label="所向有信岗位库首页"><i aria-hidden="true">向</i><span>所向有信</span></RouterLink>
    <nav aria-label="主导航">
      <RouterLink to="/jobs-next">岗位库</RouterLink>
      <RouterLink to="/jobs-next/companies">公司库</RouterLink>
      <RouterLink to="/jobs-next/recommendations">为我精选 <span class="vip-mini">VIP</span></RouterLink>
      <RouterLink to="/jobs-next/profile">求职画像 <span class="vip-mini">VIP</span></RouterLink>
      <RouterLink to="/jobs-next/resumes">简历中心 <span class="vip-mini">VIP</span></RouterLink>
      <RouterLink to="/jobs-next/account">个人中心</RouterLink>
    </nav>
    <div class="right">
      <RouterLink class="icon mobile-vip-link" to="/jobs-next/profile" aria-label="打开求职画像 VIP" title="求职画像"><IdCard :size="18" /><span>VIP</span></RouterLink>
      <RouterLink class="icon mobile-vip-link" to="/jobs-next/resumes" aria-label="打开简历中心 VIP" title="简历中心"><FileText :size="18" /><span>VIP</span></RouterLink>
      <button class="icon" type="button" :aria-label="ui.theme === 'light' ? '切换暗色主题' : '切换亮色主题'" @click="ui.toggleTheme">
        <Moon v-if="ui.theme === 'light'" :size="19" />
        <Sun v-else :size="19" />
      </button>
      <AccountMenu />
    </div>
  </header>
</template>

<style scoped>
.header { height: 60px; display: flex; align-items: center; gap: 22px; padding: 0 max(20px, calc((100vw - 1240px) / 2)); position: sticky; top: 0; z-index: 30; border-bottom: 1px solid var(--jr-nav-border); background: linear-gradient(112deg, color-mix(in srgb,var(--jr-nav-start) 96%,transparent), color-mix(in srgb,#202c3a 95%,transparent) 52%, color-mix(in srgb,var(--jr-nav-end) 96%,transparent)); box-shadow: 0 5px 18px rgb(18 34 43 / 18%); backdrop-filter: blur(14px) saturate(136%); -webkit-backdrop-filter: blur(14px) saturate(136%); }
.brand { min-height: 40px; display: flex; align-items: center; gap: 9px; color: #fff; font-size: 17px; font-weight: 830; text-decoration: none; }
.brand i { width: 30px; height: 30px; display: grid; place-items: center; border-radius: 8px; background: var(--jr-brand); color: #fff; font-size: 10px; font-style: normal; font-weight: 900; box-shadow: none; }
.header nav { height: 100%; display: flex; align-items: center; gap: 1px; }
.header nav a { position: relative; height: 38px; display: flex; align-items: center; gap: 5px; padding: 0 11px; border: 1px solid transparent; border-radius: 8px; color: var(--jr-nav-muted); font-size: 13px; text-decoration: none; transition: color var(--motion-fast),background var(--motion-fast),border-color var(--motion-fast); white-space:nowrap; }
.header nav a:hover { color: var(--jr-nav-text); background: var(--jr-nav-hover); }
.header nav a.router-link-active { border-color:rgb(168 171 255 / 16%);background:rgb(101 105 207 / 20%);color:#fff;font-weight:740;box-shadow:inset 0 1px rgb(255 255 255 / 6%); }
.vip-mini { padding: 2px 4px; border-radius: 3px; background: var(--violet-soft); color: var(--violet); font-size: 8px; font-weight: 900; letter-spacing: .05em; }
.right { margin-left: auto; display: flex; align-items: center; gap: 8px; }
.icon { width: 40px; height: 40px; display: grid; place-items: center; border: 0; border-radius: 8px; background: transparent; color: var(--jr-nav-muted); }
.icon:hover { background: var(--jr-nav-hover); color: #fff; }
.mobile-vip-link{position:relative;display:none;text-decoration:none}.mobile-vip-link>span{position:absolute;top:3px;right:1px;padding:1px 3px;border-radius:3px;background:var(--violet);color:white;font-size:6px;font-weight:900}
@media(max-width:768px) { .header { height: 54px; padding: 0 12px; } .header nav, .right :deep(.account) { display: none; } .right{gap:0}.mobile-vip-link{display:grid}.brand{font-size:16px}.icon{width:38px;height:38px} }
@media(min-width:769px) and (max-width:1280px){.header{gap:8px;padding:0 12px}.header nav a{padding:0 7px;font-size:11px}.brand span{display:none}}
</style>
