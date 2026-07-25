<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  BellRing,
  BrainCircuit,
  Check,
  Crown,
  FileSearch,
  ReceiptText,
  ShieldCheck,
  Sparkles,
  WalletCards,
  X,
} from 'lucide-vue-next'
import {
  getSessionMembershipExpiresAt,
  getSessionMembershipTier,
  getSessionRole,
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

const role = getSessionRole()
const tier = getSessionMembershipTier()
const membershipExpiresAt = getSessionMembershipExpiresAt()
const isAdmin = computed(() => ['admin', 'superadmin'].includes(role))
const isVip = computed(() => tier === 'vip' || isAdmin.value)
const checkoutOpen = ref(false)
const selectedPlan = ref<BillingPlan | null>(null)
const plans: BillingPlan[] = [
  { id: 'weekly', name: '7 日冲刺卡', price: 6.9, suffix: '/ 7天', average: '适合短期集中投递', quota: '12 次岗位定向简历分析' },
  { id: 'monthly', name: '求职月卡', price: 19.9, suffix: '/ 30天', average: '覆盖一个完整投递周期', badge: '推荐首选', quota: '80 次岗位定向简历分析' },
  { id: 'quarterly', name: '求职季卡', price: 49.9, suffix: '/ 90天', average: '折合 ¥16.6 / 月', badge: '秋招春招', quota: '260 次岗位定向简历分析' },
]
const benefits = [
  { icon: BrainCircuit, title: 'AI 岗位精选', description: '理解偏好、工作节奏和福利要求，形成岗位级决策清单。', tone: 'violet' },
  { icon: FileSearch, title: '岗位定向简历', description: '按目标岗位分析关键词、证据缺口并管理不同版本。', tone: 'teal' },
  { icon: BellRing, title: '高匹配岗位提醒', description: '出现可能喜欢的新岗位时，通过排版清晰的邮件及时提醒。', tone: 'orange' },
]
const openCheckout = (plan: BillingPlan) => {
  selectedPlan.value = plan
  checkoutOpen.value = true
}
const membershipExpiry = computed(() => {
  if (isAdmin.value) return '管理员权益持续有效'
  if (membershipExpiresAt) return `有效至 ${membershipExpiresAt.slice(0, 10)}`
  return isVip.value ? '长期有效' : '尚未开通'
})
</script>

<template>
  <main id="membership-plans" class="membership-page">
    <header class="membership-head">
      <div>
        <span>MEMBERSHIP</span>
        <h1>会员与订单</h1>
        <p>岗位库、公司库和投递管理永久免费；会员服务用于更深的个性化分析与求职决策。</p>
      </div>
      <aside class="membership-state" :class="{ active: isVip }">
        <Crown :size="22" />
        <span><strong>{{ isVip ? 'VIP 会员' : '普通会员' }}</strong><small>{{ membershipExpiry }}</small></span>
      </aside>
    </header>

    <section class="benefit-panel" aria-labelledby="vip-benefits-title">
      <header class="benefit-title">
        <span><Sparkles :size="18" /></span>
        <div><h2 id="vip-benefits-title">会员能帮你做什么</h2><p>把信息整理、匹配判断和持续跟进收进一个闭环。</p></div>
      </header>
      <div class="benefit-list">
        <article v-for="benefit in benefits" :key="benefit.title" :class="benefit.tone">
          <span><component :is="benefit.icon" :size="18" /></span>
          <div><strong>{{ benefit.title }}</strong><p>{{ benefit.description }}</p></div>
        </article>
      </div>
    </section>

    <section class="plan-section" aria-labelledby="membership-plan-title">
      <header>
        <div><span>PLANS</span><h2 id="membership-plan-title">选择会员周期</h2><p>同一套 VIP 权益，按当前求职周期选择时长。</p></div>
        <small><ShieldCheck :size="15" />本地验收环境不会产生真实扣款</small>
      </header>
      <div class="plans">
        <article v-for="plan in plans" :key="plan.id" :class="{ featured: plan.id === 'monthly' }">
          <span v-if="plan.badge" class="plan-badge">{{ plan.badge }}</span>
          <h3>{{ plan.name }}</h3>
          <p class="price"><small>¥</small><strong>{{ plan.price }}</strong><span>{{ plan.suffix }}</span></p>
          <p class="average">{{ plan.average }}</p>
          <ul>
            <li><Check />每日岗位级短名单与适配区间</li>
            <li><Check />画像优势、风险与行动顺序</li>
            <li><Check />最多 10 份简历版本管理</li>
            <li><Check />{{ plan.quota }}</li>
            <li><Check />高匹配岗位邮件提醒</li>
          </ul>
          <button type="button" @click="openCheckout(plan)">
            <WalletCards :size="17" />{{ isVip ? '选择续费' : '选择套餐' }}
          </button>
        </article>
      </div>
      <p class="billing-note"><ReceiptText :size="16" />正式支付接入时将同步提供订单、退款规则和电子发票入口。</p>
    </section>

    <section class="order-section" aria-labelledby="order-history-title">
      <header>
        <div><span>ORDERS</span><h2 id="order-history-title">订单与售后</h2></div>
        <small>0 条记录</small>
      </header>
      <div class="billing-ledger">
        <article><ReceiptText :size="18" /><span><strong>订单记录</strong><small>暂无已支付订单</small></span></article>
        <article><FileSearch :size="18" /><span><strong>电子发票</strong><small>暂无可开票订单</small></span></article>
        <article><WalletCards :size="18" /><span><strong>退款记录</strong><small>暂无退款申请</small></span></article>
      </div>
    </section>

    <Teleport to="body">
      <div v-if="checkoutOpen" class="checkout-layer" role="presentation" @click.self="checkoutOpen = false">
        <section class="checkout" role="dialog" aria-modal="true" aria-labelledby="checkout-title">
          <button class="close" type="button" aria-label="关闭收银台" @click="checkoutOpen = false"><X /></button>
          <span class="checkout-icon"><WalletCards /></span>
          <p>所向有信 MEMBERSHIP</p>
          <h2 id="checkout-title">{{ selectedPlan?.name }}</h2>
          <strong>¥{{ selectedPlan?.price }}</strong>
          <small>本地验收环境 · 不会真实扣款</small>
          <button class="pay" type="button" disabled>支付通道接入后开放</button>
          <p class="secure"><ShieldCheck :size="15" />支付信息将由持牌支付机构处理，所向有信不保存银行卡资料。</p>
        </section>
      </div>
    </Teleport>
  </main>
</template>

<style scoped>
.membership-page{width:min(1320px,100%);margin:auto;padding:0 0 20px}
.membership-head{min-height:92px;display:flex;align-items:center;justify-content:space-between;gap:24px;padding:4px 2px 18px;border-bottom:1px solid var(--border)}
.membership-head>div>span,.plan-section>header span{color:var(--violet);font-size:10px;font-weight:900;letter-spacing:.1em}
.membership-head h1{margin:3px 0;font-size:25px}
.membership-head p{max-width:700px;margin:0;color:var(--text-secondary);font-size:12px;line-height:1.7}
.membership-state{min-width:176px;display:flex;align-items:center;gap:10px;padding:11px 13px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text-muted);box-shadow:var(--shadow-sm)}
.membership-state.active{border-color:color-mix(in srgb,var(--violet) 28%,var(--border));background:var(--violet-soft);color:var(--violet)}
.membership-state span{display:grid}.membership-state strong{font-size:12px}.membership-state small{margin-top:2px;color:var(--text-muted);font-size:9px}
.benefit-panel{display:grid;grid-template-columns:250px minmax(0,1fr);margin-top:16px;overflow:hidden;border:1px solid var(--border);border-radius:10px;background:var(--surface);box-shadow:var(--shadow-sm)}
.benefit-title{display:flex;align-items:flex-start;gap:10px;padding:20px;border-right:1px solid var(--border);background:color-mix(in srgb,var(--violet-soft) 48%,var(--surface))}
.benefit-title>span{width:35px;height:35px;display:grid;flex:none;place-items:center;border-radius:9px;background:var(--violet-soft);color:var(--violet)}
.benefit-title h2{margin:0;font-size:15px}.benefit-title p,.benefit-list article p{margin:4px 0 0;color:var(--text-muted);font-size:10px;line-height:1.55}
.benefit-list{display:grid;grid-template-columns:repeat(3,1fr)}
.benefit-list article{display:flex;align-items:flex-start;gap:10px;padding:20px 18px}.benefit-list article+article{border-left:1px solid var(--border)}
.benefit-list article>span{width:32px;height:32px;display:grid;flex:none;place-items:center;border-radius:7px;background:var(--primary-soft);color:var(--primary)}.benefit-list article strong{font-size:11px}
.benefit-list article.violet>span{background:var(--violet-soft);color:var(--violet)}.benefit-list article.teal>span{background:var(--teal-soft);color:var(--teal)}.benefit-list article.orange>span{background:var(--orange-soft);color:var(--orange)}
.plan-section{margin-top:26px}
.plan-section>header{display:flex;align-items:center;justify-content:space-between;gap:18px;margin-bottom:18px}
.plan-section>header h2{margin:3px 0;font-size:20px}.plan-section>header p{margin:0;color:var(--text-muted);font-size:11px}
.plan-section>header>small{display:flex;align-items:center;gap:5px;color:var(--success);font-size:10px}
.plans{display:grid;grid-template-columns:repeat(3,1fr);gap:11px}
.plans article{position:relative;padding:20px;border:1px solid var(--border);border-top:3px solid var(--teal);border-radius:9px;background:var(--surface);box-shadow:var(--shadow-sm)}
.plans article:nth-child(3){border-top-color:var(--orange)}.plans article.featured{border-color:color-mix(in srgb,var(--violet) 42%,var(--border));border-top-color:var(--violet);background:linear-gradient(155deg,color-mix(in srgb,var(--violet-soft) 55%,var(--surface)),var(--surface))}
.plan-badge{position:absolute;top:12px;right:12px;padding:4px 7px;border-radius:5px;background:var(--violet);color:#fff;font-size:9px;font-weight:850}
.plans h3{margin:0;font-size:15px}.price{display:flex;align-items:baseline;margin:13px 0 2px}.price small{font-size:14px}.price strong{font-size:34px}.price span{margin-left:5px;color:var(--text-muted);font-size:10px}
.average{margin:0 0 15px;color:var(--primary);font-size:10px;font-weight:750}.plans ul{display:grid;gap:8px;padding:0;list-style:none}.plans li{display:flex;align-items:center;gap:7px;color:var(--text-secondary);font-size:10px}.plans li svg{width:14px;color:var(--success)}
.plans article>button{width:100%;min-height:44px;display:flex;align-items:center;justify-content:center;gap:7px;margin-top:17px;border:0;border-radius:8px;background:var(--primary);color:var(--on-primary);font-weight:800}.plans .featured>button{background:var(--violet)}
.billing-note{display:flex;align-items:center;gap:7px;margin:15px 0 0;color:var(--text-muted);font-size:10px}
.order-section{margin-top:26px;border-top:1px solid var(--border);padding-top:20px}.order-section>header{display:flex;align-items:end;justify-content:space-between;gap:12px;margin-bottom:10px}.order-section>header span{color:var(--orange);font-size:9px;font-weight:900;letter-spacing:.1em}.order-section h2{margin:2px 0 0;font-size:18px}.order-section>header small{padding:4px 7px;border-radius:5px;background:var(--surface-subtle);color:var(--text-muted);font-size:9px}.billing-ledger{display:grid;grid-template-columns:repeat(3,1fr);overflow:hidden;border:1px solid var(--border);border-radius:8px;background:var(--surface)}.billing-ledger article{min-height:78px;display:flex;align-items:center;gap:10px;padding:15px}.billing-ledger article+article{border-left:1px solid var(--border)}.billing-ledger article>svg{color:var(--orange)}.billing-ledger article span{display:grid}.billing-ledger strong{font-size:11px}.billing-ledger small{margin-top:2px;color:var(--text-muted);font-size:9px}
.checkout-layer{position:fixed;z-index:100;inset:0;display:grid;place-items:center;padding:18px;background:rgba(12,18,32,.48);backdrop-filter:blur(5px)}
.checkout{position:relative;width:min(420px,100%);padding:30px;border:1px solid var(--border);border-radius:15px;background:var(--surface);box-shadow:var(--shadow-lg);text-align:center}
.close{position:absolute;top:10px;right:10px;width:44px;height:44px;display:grid;place-items:center;border:0;border-radius:8px;background:transparent;color:var(--text-muted)}
.checkout-icon{width:50px;height:50px;display:grid;place-items:center;margin:auto;border-radius:14px;background:var(--violet-soft);color:var(--violet)}
.checkout>p{margin:14px 0 3px;color:var(--violet);font-size:9px;font-weight:850;letter-spacing:.1em}.checkout h2{margin:0}.checkout>strong{display:block;margin:10px 0 2px;font-size:34px}.checkout>small{color:var(--text-muted)}
.pay{width:100%;height:46px;margin-top:20px;border:0;border-radius:8px;background:var(--surface-subtle);color:var(--text-muted);font-weight:800}
.checkout .secure{display:flex;align-items:center;justify-content:center;gap:5px;color:var(--text-muted);font-size:9px;font-weight:500;letter-spacing:0}.checkout .secure svg{color:var(--success)}
@media(max-width:1100px){.benefit-panel{grid-template-columns:1fr}.benefit-title{border-right:0;border-bottom:1px solid var(--border)}.plans{grid-template-columns:1fr}.plans article{display:grid;grid-template-columns:1fr minmax(180px,.55fr);column-gap:24px}.plans article>*{grid-column:1}.plans article>button{grid-column:2;grid-row:1/7;align-self:center}.plan-badge{position:static;width:fit-content}}
@media(max-width:700px){.membership-head{align-items:flex-start;flex-direction:column;padding:2px 2px 16px}.membership-state{width:100%}.benefit-list{grid-template-columns:1fr}.benefit-list article+article{border-top:1px solid var(--border);border-left:0}.plan-section>header{align-items:flex-start;flex-direction:column}.plans article{display:block}.plans article>button{width:100%}.plan-badge{position:absolute}.billing-note{align-items:flex-start}.billing-ledger{grid-template-columns:1fr}.billing-ledger article+article{border-top:1px solid var(--border);border-left:0}}
</style>
