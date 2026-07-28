<script setup lang="ts">
import { RouterLink } from 'vue-router'
</script>

<template>
  <main class="landing-page">
    <h1>把分散的招聘信息 拆成看得懂的单岗位</h1>
    <p class="landing-subtitle">所向有信 · 全网岗位工作台</p>
    <RouterLink to="/login" class="landing-cta">登录开始使用</RouterLink>
  </main>
</template>

<style scoped>
.landing-page{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:calc(100vh - 60px);gap:16px;padding:40px 24px;text-align:center}
.landing-page h1{margin:0;font-size:clamp(24px,5vw,40px);letter-spacing:-.02em;line-height:1.25;color:var(--text-primary);max-width:720px}
.landing-subtitle{margin:0;color:var(--text-secondary);font-size:14px;font-weight:600;letter-spacing:.1em}
.landing-cta{display:inline-flex;align-items:center;justify-content:center;min-height:48px;padding:0 28px;margin-top:12px;border:1px solid var(--primary);border-radius:12px;background:var(--primary);color:var(--on-primary);font-size:14px;font-weight:800;text-decoration:none;transition:opacity .2s}
.landing-cta:hover{opacity:.88}
</style>
