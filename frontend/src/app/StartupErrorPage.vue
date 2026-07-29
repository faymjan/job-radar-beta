<script setup lang="ts">
import { RefreshCw, ServerOff } from 'lucide-vue-next'

const retry = () => window.location.reload()
</script>

<template>
  <main class="startup-error" role="alert">
    <section>
      <div class="brand"><span aria-hidden="true">向</span><strong>所向有信</strong></div>
      <ServerOff :size="30" aria-hidden="true" />
      <h1>暂时无法连接 JobRadar 服务</h1>
      <p>页面资源已正常加载，但会话服务当前不可用。请稍后重试；如需登录，也可前往登录页。</p>
      <div class="actions">
        <button class="button" type="button" @click="retry"><RefreshCw :size="17" />重新连接</button>
        <a class="login-link" href="/login">前往登录页</a>
      </div>
    </section>
  </main>
</template>

<style scoped>
.startup-error{min-height:100vh;display:grid;place-items:center;padding:24px;background:var(--page-bg)}
.startup-error section{width:min(520px,100%);padding:30px 0;border-top:4px solid var(--jr-brand);color:var(--text-primary)}
.brand{display:flex;align-items:center;gap:10px;margin-bottom:38px}.brand span{width:36px;height:36px;display:grid;place-items:center;border-radius:7px;background:var(--jr-brand);color:white;font-size:12px;font-weight:850}.brand strong{font-size:17px}
.startup-error section>svg{color:var(--jr-radar)}h1{margin:14px 0 8px;font-size:24px;line-height:1.35}p{margin:0;color:var(--text-secondary);font-size:14px;line-height:1.7}.actions{display:flex;align-items:center;gap:16px;margin-top:22px}.button{display:inline-flex;align-items:center;gap:6px}.login-link{min-height:44px;display:inline-flex;align-items:center;color:var(--jr-brand);font-size:13px;font-weight:750;text-decoration:none}
@media(max-width:520px){.startup-error{place-items:start stretch;padding:20px 18px}.startup-error section{margin-top:56px}.brand{margin-bottom:46px}.actions{align-items:stretch;flex-direction:column;gap:4px}.actions>*{width:100%;justify-content:center}}
</style>
