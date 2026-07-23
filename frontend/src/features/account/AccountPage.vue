<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  ArrowRight, BriefcaseBusiness, Check, Crown, FileText, Gauge, ReceiptText,
  ShieldCheck, Sparkles, Split, UserCog, UserRound, WalletCards, X,
} from 'lucide-vue-next'
import {
  getSessionDisplayName, getSessionEmail, getSessionMembershipExpiresAt, getSessionMembershipTier, getSessionRole,
} from '../../api/client'

type BillingPlan = {
  id: 'weekly' | 'monthly' | 'quarterly'
  name: string
  price: number
  suffix: string
  average: string
  badge?: string
  quota: string
}

const displayName = getSessionDisplayName() || '我的账户'
const email = getSessionEmail()
const role = getSessionRole()
const tier = getSessionMembershipTier()
const membershipExpiresAt = getSessionMembershipExpiresAt()
const isAdmin = computed(() => ['admin', 'superadmin'].includes(role))
const isVip = computed(() => tier === 'vip' || isAdmin.value)
const checkoutOpen = ref(false)
const selectedPlan = ref<BillingPlan | null>(null)
const plans: BillingPlan[] = [
  { id: 'weekly', name: '7 日冲刺卡', price: 6.9, suffix: '/ 7天', average: '短期集中投递与面试准备', quota: '12 次岗位定向简历分析' },
  { id: 'monthly', name: '求职月卡', price: 19.9, suffix: '/ 30天', average: '一个完整投递周期', badge: '推荐首选', quota: '80 次岗位定向简历分析' },
  { id: 'quarterly', name: '求职季卡', price: 49.9, suffix: '/ 90天', average: '折合 ¥16.6 / 月', badge: '适合秋招春招', quota: '260 次岗位定向简历分析' },
]
const openCheckout = (plan: BillingPlan) => { selectedPlan.value = plan; checkoutOpen.value = true }
const roleLabel = computed(() => {
  if (role === 'superadmin') return '超级管理员'
  if (role === 'admin') return '管理员'
  if (role === 'operator') return '运营人员'
  return ''
})
const membershipExpiry = computed(() => isAdmin.value ? '管理员权益持续有效' : membershipExpiresAt ? `有效至 ${membershipExpiresAt.slice(0, 10)}` : isVip.value ? '长期有效' : '尚未开通')
</script>

<template>
  <div class="account-page">
    <section class="account-hero">
      <span class="avatar" aria-hidden="true">{{ displayName.slice(0, 1) }}</span>
      <div>
        <p>个人中心</p>
        <h1>{{ displayName }}</h1>
        <small>{{ email || '当前登录账户' }}</small>
      </div>
      <div class="badges">
        <span v-if="role === 'superadmin'" class="admin"><ShieldCheck :size="15" />超级管理员</span>
        <span v-else-if="role === 'admin'" class="admin"><ShieldCheck :size="15" />管理员</span>
        <span :class="isVip ? 'vip' : 'free'"><Crown :size="15" />{{ isVip ? 'VIP 会员' : '普通会员' }}</span>
      </div>
    </section>

    <div class="account-grid">
      <section class="panel shortcuts">
        <header><div><span>ACCOUNT</span><h2>我的求职工作台</h2></div><small>账号数据彼此隔离</small></header>
        <div class="shortcut-grid">
          <RouterLink :to="isVip ? '/jobs-next/profile' : { path: '/jobs-next/account', hash: '#membership-plans' }"><UserRound /><span><strong>求职画像 <em>VIP</em></strong><small>智能诊断方向、经历证据与偏好边界</small></span><ArrowRight /></RouterLink>
          <RouterLink :to="isVip ? '/jobs-next/resumes' : { path: '/jobs-next/account', hash: '#membership-plans' }"><FileText /><span><strong>简历中心 <em>VIP</em></strong><small>定制公司·岗位版本，分析、编辑与导出</small></span><ArrowRight /></RouterLink>
          <RouterLink to="/jobs-next/applications"><Gauge /><span><strong>投递管理</strong><small>跟踪想投、笔试和面试</small></span><ArrowRight /></RouterLink>
          <RouterLink to="/jobs-next"><BriefcaseBusiness /><span><strong>岗位库</strong><small>回到单岗位数据主库</small></span><ArrowRight /></RouterLink>
          <RouterLink v-if="isAdmin" to="/jobs-next/admin/users"><UserCog /><span><strong>用户与权限</strong><small>角色、账号状态与会员发放</small></span><ArrowRight /></RouterLink>
          <RouterLink v-if="isAdmin" to="/jobs-next/review"><Split /><span><strong>岗位数据治理</strong><small>拆分合集、核验字段与重复项</small></span><ArrowRight /></RouterLink>
        </div>
      </section>

      <section class="panel membership-card">
        <header><span><Crown :size="17" />MEMBERSHIP</span><small>{{ isVip ? '权益已生效' : '基础版' }}</small></header>
        <h2>{{ isVip ? 'VIP 智能求职会员' : '普通会员' }}</h2>
        <p class="expiry">{{ membershipExpiry }}</p>
        <p v-if="isVip">岗位级精选、画像诊断、简历管理和岗位定向改写均已开放。</p>
        <p v-else>岗位库、筛选和投递管理永久免费；升级后开放个性化岗位决策与简历优化。</p>
        <ul>
          <li><Check />完整岗位库与持续更新</li>
          <li><Check />{{ isVip ? '每日岗位级个性化精选' : '基础筛选与投递跟进' }}</li>
          <li><Check />{{ isVip ? '智能画像与岗位定向简历闭环' : '收藏、投递状态和备注' }}</li>
        </ul>
        <a href="#membership-plans">{{ isVip ? '续费与套餐' : '查看会员方案' }} <ArrowRight :size="16" /></a>
      </section>
    </div>

    <section id="membership-plans" class="pricing-section">
      <header class="section-head">
        <div><span>PLANS</span><h2>会员与充值</h2><p>同一套 VIP 权益，按求职周期选择时长。测试环境不会产生真实扣款。</p></div>
        <div class="price-principle"><Sparkles /><span><strong>效果优先，成本可控</strong><small>规则筛选优先，AI 只处理高价值分析</small></span></div>
      </header>
      <div class="plans">
        <article v-for="plan in plans" :key="plan.id" :class="{ featured: plan.id === 'monthly' }">
          <span v-if="plan.badge" class="plan-badge">{{ plan.badge }}</span>
          <h3>{{ plan.name }}</h3>
          <p class="price"><small>¥</small><strong>{{ plan.price }}</strong><span>{{ plan.suffix }}</span></p>
          <p class="average">{{ plan.average }}</p>
          <ul>
            <li><Check />每日岗位级短名单与适配区间</li>
            <li><Check />招聘画像、优势、风险与行动顺序</li>
            <li><Check />知识差距、经历与独立项目路线</li>
            <li><Check />最多 10 份简历版本管理</li>
            <li><Check />{{ plan.quota }}</li>
            <li><Check />岗位更新优先提醒</li>
          </ul>
          <button type="button" @click="openCheckout(plan)"><WalletCards :size="17" />{{ isVip ? '选择续费' : '选择套餐' }}</button>
        </article>
      </div>
      <p class="billing-note"><ReceiptText :size="16" />正式支付接入前会补充自动续费提示、订单记录、退款规则和电子发票入口。</p>
    </section>

    <Teleport to="body">
      <div v-if="checkoutOpen" class="checkout-layer" role="presentation" @click.self="checkoutOpen = false">
        <section class="checkout" role="dialog" aria-modal="true" aria-labelledby="checkout-title">
          <button class="close" type="button" aria-label="关闭收银台" @click="checkoutOpen = false"><X /></button>
          <span class="checkout-icon"><WalletCards /></span>
          <p>岗见 MEMBERSHIP</p>
          <h2 id="checkout-title">{{ selectedPlan?.name }}</h2>
          <strong>¥{{ selectedPlan?.price }}</strong>
          <small>本地验收环境 · 不会真实扣款</small>
          <button class="pay" type="button" disabled>支付通道接入后开放</button>
          <p class="secure"><ShieldCheck :size="15" />支付信息将由持牌支付机构处理，岗见不保存银行卡资料。</p>
        </section>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.account-page{width:min(1320px,100%);margin:auto;padding:18px 24px 90px}.account-hero{min-height:116px;display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:16px;padding:22px 26px;border:1px solid var(--border);border-radius:14px;background:linear-gradient(120deg,color-mix(in srgb,var(--primary-soft) 72%,var(--surface)),var(--surface) 45%,var(--violet-soft));box-shadow:var(--shadow-sm)}.avatar{width:58px;height:58px;display:grid;place-items:center;border-radius:16px;background:linear-gradient(145deg,var(--primary),var(--teal));color:var(--on-primary);font-size:22px;font-weight:900}.account-hero p,.account-hero h1,.account-hero small{margin:0}.account-hero p{color:var(--primary);font-size:10px;font-weight:850;letter-spacing:.12em}.account-hero h1{margin:3px 0;font-size:25px}.account-hero small{color:var(--text-muted)}.badges{display:flex;gap:7px;flex-wrap:wrap;justify-content:end}.badges span{min-height:34px;display:flex;align-items:center;gap:5px;padding:0 10px;border-radius:7px;font-size:11px;font-weight:800}.badges .admin{background:var(--primary-soft);color:var(--primary)}.badges .vip{background:var(--violet-soft);color:var(--violet)}.badges .free{background:var(--surface-subtle);color:var(--text-muted)}.account-grid{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(320px,.7fr);gap:16px;margin-top:16px}.panel{padding:22px;border:1px solid var(--border);border-radius:13px;background:var(--surface);box-shadow:var(--shadow-sm)}.panel>header{display:flex;align-items:start;justify-content:space-between;gap:12px;margin-bottom:16px}.panel header span{color:var(--primary);font-size:10px;font-weight:850;letter-spacing:.1em}.panel header h2{margin:3px 0 0;font-size:18px}.panel header small{color:var(--text-muted)}.shortcut-grid{display:grid;grid-template-columns:1fr 1fr;gap:9px}.shortcut-grid a{min-height:78px;display:grid;grid-template-columns:36px minmax(0,1fr) auto;align-items:center;gap:10px;padding:12px;border:1px solid var(--border);border-radius:9px;color:var(--text-primary);text-decoration:none;transition:transform var(--motion-fast),border-color var(--motion-fast),background var(--motion-fast)}.shortcut-grid a:hover{transform:translateY(-2px);border-color:color-mix(in srgb,var(--primary) 35%,var(--border));background:var(--primary-soft)}.shortcut-grid a>svg:first-child{width:34px;height:34px;padding:8px;border-radius:8px;background:var(--surface-subtle);color:var(--primary)}.shortcut-grid a>svg:last-child{width:17px;color:var(--text-muted)}.shortcut-grid span{display:grid}.shortcut-grid small{margin-top:3px;color:var(--text-muted);font-size:10px}.shortcut-grid em{margin-left:4px;color:var(--violet);font-size:8px;font-style:normal;letter-spacing:.06em}.membership-card{position:relative;overflow:hidden;background:linear-gradient(150deg,var(--surface),var(--violet-soft))}.membership-card:after{content:"VIP";position:absolute;right:-10px;bottom:-23px;color:color-mix(in srgb,var(--violet) 10%,transparent);font-size:86px;font-weight:950}.membership-card header,.membership-card h2,.membership-card p,.membership-card ul,.membership-card a{position:relative;z-index:1}.membership-card header>span{display:flex;align-items:center;gap:6px;color:var(--violet)}.membership-card h2{margin:0;font-size:20px}.membership-card p{color:var(--text-secondary);font-size:12px;line-height:1.6}.membership-card ul,.plans ul{display:grid;gap:8px;padding:0;list-style:none}.membership-card li,.plans li{display:flex;align-items:center;gap:7px;color:var(--text-secondary);font-size:11px}.membership-card li svg,.plans li svg{width:15px;color:var(--success)}.membership-card a{min-height:44px;display:flex;align-items:center;justify-content:center;gap:6px;margin-top:16px;border-radius:8px;background:var(--violet);color:white;font-size:12px;font-weight:800;text-decoration:none}.pricing-section{margin-top:16px;padding:26px;border:1px solid var(--border);border-radius:14px;background:var(--surface);box-shadow:var(--shadow-sm)}.section-head{display:flex;align-items:center;justify-content:space-between;gap:20px;margin-bottom:20px}.section-head span{color:var(--primary);font-size:10px;font-weight:850;letter-spacing:.1em}.section-head h2{margin:3px 0;font-size:22px}.section-head p{margin:0;color:var(--text-muted);font-size:12px}.price-principle{display:flex;align-items:center;gap:9px;padding:10px 12px;border-radius:9px;background:var(--teal-soft);color:var(--teal)}.price-principle span{display:grid;letter-spacing:0}.price-principle strong{font-size:11px}.price-principle small{color:var(--text-secondary);font-size:9px}.plans{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.plans article{position:relative;padding:21px;border:1px solid var(--border);border-radius:11px;background:var(--surface-subtle)}.plans article.featured{border-color:color-mix(in srgb,var(--violet) 45%,var(--border));background:linear-gradient(155deg,var(--violet-soft),var(--surface))}.plan-badge{position:absolute;top:12px;right:12px;padding:4px 7px;border-radius:999px;background:var(--violet);color:white;font-size:9px;font-weight:850}.plans h3{margin:0;font-size:16px}.price{display:flex;align-items:baseline;margin:13px 0 2px}.price small{font-size:15px}.price strong{font-size:35px;letter-spacing:-.04em}.price span{margin-left:5px;color:var(--text-muted);font-size:11px}.average{margin:0 0 16px;color:var(--primary);font-size:11px;font-weight:750}.plans article>button{width:100%;min-height:44px;display:flex;align-items:center;justify-content:center;gap:7px;margin-top:18px;border:0;border-radius:8px;background:var(--primary);color:var(--on-primary);font-weight:800}.featured>button{background:var(--violet)}.billing-note{display:flex;align-items:center;gap:7px;margin:17px 0 0;color:var(--text-muted);font-size:10px}.checkout-layer{position:fixed;z-index:100;inset:0;display:grid;place-items:center;padding:18px;background:rgba(12,18,32,.48);backdrop-filter:blur(5px)}.checkout{position:relative;width:min(420px,100%);padding:30px;border:1px solid var(--border);border-radius:15px;background:var(--surface);box-shadow:var(--shadow-lg);text-align:center}.close{position:absolute;top:10px;right:10px;width:44px;height:44px;display:grid;place-items:center;border:0;border-radius:8px;background:transparent;color:var(--text-muted)}.checkout-icon{width:50px;height:50px;display:grid;place-items:center;margin:auto;border-radius:14px;background:var(--violet-soft);color:var(--violet)}.checkout>p{margin:14px 0 3px;color:var(--violet);font-size:9px;font-weight:850;letter-spacing:.12em}.checkout h2{margin:0}.checkout>strong{display:block;margin:10px 0 2px;font-size:34px}.checkout>small{color:var(--text-muted)}.pay{width:100%;height:46px;margin-top:20px;border:0;border-radius:8px;background:var(--surface-subtle);color:var(--text-muted);font-weight:800}.checkout .secure{display:flex;align-items:center;justify-content:center;gap:5px;color:var(--text-muted);font-size:9px;font-weight:500;letter-spacing:0}.checkout .secure svg{color:var(--success)}
.account-hero,.panel,.pricing-section{border-color:var(--glass-border);background-color:var(--glass-bg-strong);-webkit-backdrop-filter:saturate(145%) blur(var(--glass-blur));backdrop-filter:saturate(145%) blur(var(--glass-blur));box-shadow:var(--glass-shadow)}
@media(max-width:900px){.account-grid{grid-template-columns:1fr}.plans{grid-template-columns:1fr}.plans article{display:grid;grid-template-columns:1fr auto;column-gap:20px}.plans article>*{grid-column:1}.plans article>button{grid-column:2;grid-row:1/6;align-self:center;width:150px}.plan-badge{position:static;width:fit-content;grid-row:1}.section-head{align-items:stretch;flex-direction:column}.price-principle{width:fit-content}}
@media(max-width:600px){.account-page{padding:10px 12px 88px}.account-hero{grid-template-columns:auto 1fr;padding:18px}.avatar{width:48px;height:48px}.badges{grid-column:1/-1;justify-content:start}.shortcut-grid{grid-template-columns:1fr}.pricing-section{padding:19px 15px}.plans article{display:block}.plans article>button{width:100%}.plan-badge{position:absolute}.billing-note{align-items:flex-start}}
</style>
