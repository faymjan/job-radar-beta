<script setup lang="ts">
import { LogIn, Menu, UserPlus } from 'lucide-vue-next'

const links = [
  { label: '岗位库', to: '/jobs-next' },
  { label: '公司库', to: '/jobs-next/companies' },
  { label: '为我精选', to: '/jobs-next/recommendations' },
  { label: '求职画像', to: '/jobs-next/profile' },
]
</script>

<template>
  <header class="public-header">
    <RouterLink class="public-brand" to="/" aria-label="所向有信首页"><i aria-hidden="true">向</i><span>所向有信</span></RouterLink>
    <nav aria-label="公开导航">
      <RouterLink v-for="link in links" :key="link.to" :to="link.to">{{ link.label }}</RouterLink>
    </nav>
    <div class="public-actions">
      <a href="/login"><LogIn :size="16" />登录</a>
      <a class="register" href="/login?tab=reg"><UserPlus :size="16" />邀请码注册</a>
    </div>
    <details class="public-menu">
      <summary aria-label="打开导航" title="导航"><Menu :size="20" /></summary>
      <div>
        <RouterLink v-for="link in links" :key="link.to" :to="link.to">{{ link.label }}</RouterLink>
        <a href="/login">登录</a>
        <a href="/login?tab=reg">邀请码注册</a>
      </div>
    </details>
  </header>
</template>

<style scoped>
.public-header{height:64px;display:flex;align-items:center;gap:28px;padding:0 max(22px,calc((100vw - 1180px)/2));position:sticky;top:0;z-index:40;border-bottom:1px solid rgb(255 255 255 / 8%);background:linear-gradient(112deg,#182732,#24263e 58%,#302843);box-shadow:0 6px 20px rgb(18 29 43 / 16%)}
.public-brand{min-height:42px;display:flex;align-items:center;gap:10px;color:#fff;font-size:17px;font-weight:820;text-decoration:none;white-space:nowrap}.public-brand i{width:31px;height:31px;display:grid;place-items:center;border-radius:8px;background:#6971dc;color:#fff;font-size:10px;font-style:normal;font-weight:900}
nav{height:100%;display:flex;align-items:center;gap:2px}nav a{height:38px;display:flex;align-items:center;padding:0 11px;border-radius:7px;color:rgb(255 255 255 / 70%);font-size:13px;font-weight:650;text-decoration:none}nav a:hover{background:rgb(255 255 255 / 8%);color:#fff}
.public-actions{margin-left:auto;display:flex;align-items:center;gap:7px}.public-actions a{min-height:38px;display:flex;align-items:center;gap:6px;padding:0 12px;border:1px solid rgb(255 255 255 / 12%);border-radius:7px;color:#fff;font-size:13px;font-weight:720;text-decoration:none}.public-actions a:hover{background:rgb(255 255 255 / 9%)}.public-actions .register{border-color:#747be2;background:#6971dc}.public-actions .register:hover{background:#777ee7}
.public-menu{display:none;margin-left:auto;position:relative}.public-menu summary{width:40px;height:40px;display:grid;place-items:center;border-radius:7px;color:#fff;cursor:pointer;list-style:none}.public-menu summary::-webkit-details-marker{display:none}.public-menu>div{position:absolute;right:0;top:48px;width:210px;padding:7px;border:1px solid var(--border);border-radius:8px;background:var(--surface);box-shadow:var(--shadow-lg)}.public-menu a{min-height:42px;display:flex;align-items:center;padding:0 11px;border-radius:6px;color:var(--text-primary);font-size:13px;font-weight:650;text-decoration:none}.public-menu a:hover{background:var(--surface-subtle)}
@media(max-width:900px){.public-header{height:58px;padding:0 14px}.public-header nav,.public-actions{display:none}.public-menu{display:block}}
</style>
