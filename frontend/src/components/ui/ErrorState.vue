<script setup lang="ts">
import { computed } from 'vue'
import { ApiError } from '../../api/client'
import ForeignEnterpriseAccessNotice from './ForeignEnterpriseAccessNotice.vue'

const props = defineProps<{ error?: unknown }>()
defineEmits<{ retry: [] }>()

const apiError = computed(() => props.error instanceof ApiError ? props.error : null)
const foreignVipRequired = computed(() => apiError.value?.status === 403
  && apiError.value.code === 'foreign_enterprise_vip_required')
const kind = computed(() => {
  if (apiError.value?.code === 'session_invalid') return 'session_invalid'
  if (apiError.value?.status === 401) return 'authentication_required'
  if (apiError.value?.status === 404) return 'not_found'
  if (apiError.value?.status === 429) return 'rate_limited'
  if (apiError.value?.status === 403) return 'forbidden'
  return 'network'
})
const copy = computed(() => ({
  session_invalid: ['登录会话已失效', '请重新登录后继续查看岗位。'],
  authentication_required: ['请先登录', '登录后即可继续访问岗位库。'],
  not_found: ['没有找到这个岗位', '该岗位可能已关闭或正在更新。'],
  rate_limited: ['请求过于频繁', '请稍等片刻后重试。'],
  forbidden: ['没有访问权限', '当前账号无权访问此内容。'],
  network: ['岗位加载失败', '网络连接异常，请检查连接后重试。'],
}[kind.value]))
</script>

<template>
  <ForeignEnterpriseAccessNotice v-if="foreignVipRequired" />
  <div v-else class="state" role="alert" :data-state="kind">
    <h2>{{ copy[0] }}</h2>
    <p>{{ copy[1] }}</p>
    <a v-if="kind === 'session_invalid' || kind === 'authentication_required'" class="button" href="/login">重新登录</a>
    <RouterLink v-else-if="kind === 'forbidden' || kind === 'not_found'" class="button secondary" to="/jobs-next">返回岗位列表</RouterLink>
    <button v-else class="button" type="button" @click="$emit('retry')">重新加载</button>
  </div>
</template>

<style scoped>
.state{text-align:center;padding:48px;background:var(--surface);border:1px solid var(--border);border-radius:8px}.state p{color:var(--text-muted);margin-bottom:14px}.state .button{display:inline-flex;text-decoration:none}
</style>
