<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, Mail, Save, UserRound } from 'lucide-vue-next'
import { ApiError, useSession } from '../../api/client'
import { updateAccountProfile } from '../../api/account'

const session = useSession()
const displayName = ref(session.displayName)
const saving = ref(false)
const message = ref('')
const error = ref('')
const unchanged = computed(() => displayName.value.trim() === session.displayName)

const submit = async () => {
  message.value = ''
  error.value = ''
  const normalized = displayName.value.trim()
  if (!normalized) {
    error.value = '昵称不能为空'
    return
  }
  saving.value = true
  try {
    const account = await updateAccountProfile(normalized)
    displayName.value = account.displayName
    message.value = '昵称已保存'
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '昵称保存失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <main class="account-settings-page">
    <header class="account-settings-head">
      <span class="head-icon"><UserRound :size="21" /></span>
      <div><h1>账号设置</h1><p>管理当前账号的公开昵称与登录信息</p></div>
      <small>账号信息</small>
    </header>

    <div class="account-settings-stack">
      <section class="account-settings-section">
        <header><div><h2>基本信息</h2><p>昵称会同步显示在导航和个人中心</p></div><UserRound :size="18" /></header>
        <form class="account-form" @submit.prevent="submit">
          <label for="account-display-name">昵称
            <input id="account-display-name" v-model="displayName" class="field" name="displayName" type="text" autocomplete="name" maxlength="60" required>
          </label>
          <label for="account-email">登录邮箱
            <span class="account-readonly-field"><Mail :size="16" /><input id="account-email" class="field" :value="session.email" type="email" readonly aria-readonly="true"></span>
          </label>
          <footer>
            <span v-if="message"><Check :size="14" />{{ message }}</span>
            <span v-else-if="error" class="error" role="alert">{{ error }}</span>
            <button class="account-primary" type="submit" :disabled="saving || unchanged">
              <Save :size="15" />{{ saving ? '保存中...' : '保存昵称' }}
            </button>
          </footer>
        </form>
      </section>
    </div>
  </main>
</template>

<style src="./account-settings.css"></style>
<style scoped>
.account-settings-stack{max-width:680px}.account-readonly-field{position:relative;display:block}.account-readonly-field>svg{position:absolute;z-index:1;left:12px;top:50%;transform:translateY(-50%);color:var(--text-muted)}.account-readonly-field input{padding-left:38px;background:var(--surface-subtle);color:var(--text-secondary);cursor:not-allowed}
</style>
