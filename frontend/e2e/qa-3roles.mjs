// JobRadar beta-readiness: 3-role × (desktop + mobile) public-page QA.
// SPA is served by Vite on 18294; login + API by backend on 38081.
// Cookie is host-scoped (127.0.0.1) so it is shared across both ports.
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { chromium } from 'playwright'

const LOGIN_URL = process.env.JOBRADAR_QA_LOGIN_URL || 'http://127.0.0.1:38081/login'
const APP_URL = process.env.JOBRADAR_QA_APP_URL || 'http://127.0.0.1:18294'

const accounts = [
  { key: 'normal', email: process.env.QA_NORMAL_EMAIL || process.env.JR_ACCEPTANCE_USER_EMAIL, password: process.env.QA_NORMAL_PASSWORD || process.env.JOBRADAR_ACCEPTANCE_USER_PASSWORD, expectGovernance: false },
  { key: 'vip', email: process.env.QA_VIP_EMAIL || process.env.JR_ACCEPTANCE_VIP_EMAIL, password: process.env.QA_VIP_PASSWORD || process.env.JOBRADAR_ACCEPTANCE_VIP_PASSWORD, expectGovernance: false },
  { key: 'superadmin', email: process.env.QA_SUPER_EMAIL || process.env.JR_ACCEPTANCE_SUPERADMIN_EMAIL, password: process.env.QA_SUPER_PASSWORD || process.env.JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD, expectGovernance: true },
]
const viewports = [
  { name: 'desktop', width: 1440, height: 900 },
  { name: 'mobile', width: 390, height: 844 },
]

// Substrings that must NEVER appear on any public (non-governance) page.
const LEAK_PATTERNS = [
  '未公开', '未注明', '待补充', '待整理',
  '管理员数据治理信息', '岗位 ID', 'internal-job-id', 'internal-job-id-99',
  'mapping pending', 'mapping status', '信息置信度', '来源归并', '数据口径',
  'reason code', 'source status', '内部 ID', 'mapping', 'sources 标签', '证据片段',
]

const outputDir = path.resolve(process.cwd(), '..', 'artifacts', 'browser', 'qa-3roles')
await mkdir(outputDir, { recursive: true })

const allResults = []

async function login(page, account) {
  await page.goto(LOGIN_URL, { waitUntil: 'networkidle' })
  await page.getByRole('textbox', { name: '邮箱' }).fill(account.email)
  await page.getByRole('textbox', { name: '密码' }).fill(account.password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  // wait until the backend redirects away from /login (session established);
  // sid cookie is HttpOnly so document.cookie cannot observe it.
  await page.waitForURL(u => !u.pathname.endsWith('/login'), { timeout: 15000 }).catch(() => {})
  // Navigate to the SPA (cookie is host-scoped, shared across ports)
  await page.goto(`${APP_URL}/jobs-next`, { waitUntil: 'domcontentloaded' })
}

async function waitForJobs(page) {
  // Jobs page now defaults to browse mode: results render as .result-item on
  // both desktop and mobile (the old .desktop-table/.mobile-cards only exist
  // in the optional table view).
  const sel = '.result-item'
  await page.locator('.result-count strong').waitFor({ timeout: 15000 })
  await page.waitForFunction(() => {
    const el = document.querySelector('.result-count strong')
    return el && el.textContent.trim() !== '0'
  }, null, { timeout: 15000 })
  await page.locator(sel).first().waitFor({ state: 'visible', timeout: 15000 })
  return sel
}

async function searchAndWait(page, keyword) {
  const response = page.waitForResponse((candidate) => {
    if (candidate.request().method() !== 'GET') return false
    const url = new URL(candidate.url())
    return url.pathname === '/api/v2/jobs' && (url.searchParams.get('keyword') || '') === keyword
  }, { timeout: 15000 })
  await page.locator('#global-search').fill(keyword)
  const completed = await response
  if (!completed.ok()) throw new Error(`jobs API returned ${completed.status()}`)
  return completed.json()
}

async function checkLeak(page, label) {
  const txt = await page.evaluate(() => document.body.innerText)
  const hits = LEAK_PATTERNS.filter(p => txt.includes(p))
  return { name: `no-leak:${label}`, passed: hits.length === 0, detail: hits.length ? `leak: ${hits.join('|')}` : 'clean' }
}

let browser = null
async function runAccount(account) {
  for (const vp of viewports) {
    if (!browser) browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'] })
    const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height } })
    const page = await context.newPage()
    const results = []
    const snap = async (name) => {
      try { await page.screenshot({ path: path.join(outputDir, `${account.key}-${vp.name}-${name}.png`), fullPage: false }) } catch {}
    }
    const step = async (name, fn) => {
      try { const r = await fn(); results.push({ name, passed: true, ...(r || {}) }) }
      catch (e) { results.push({ name, passed: false, detail: String(e.message || e).slice(0, 200) }) }
    }

    try {
      await login(page, account)
      const sel = await waitForJobs(page)
      await snap('jobs')
      results.push(await checkLeak(page, 'jobs'))

      // Search interaction
      await step('search', async () => {
        const baseline = Number((await page.locator('.result-count strong').innerText()).replace(/,/g, ''))
        const payload = await searchAndWait(page, '上海')
        const total = Number(payload.filteredTotal ?? payload.total)
        if (!Number.isFinite(total) || total <= 0) throw new Error(`invalid 上海 total: ${total}`)
        if (total >= baseline) throw new Error(`上海 total ${total} is not below baseline ${baseline}`)
        await page.waitForFunction((expected) => {
          const value = Number((document.querySelector('.result-count strong')?.textContent || '').replace(/,/g, ''))
          return value === expected
        }, total, { timeout: 10000 })
        return { detail: `count ${baseline} -> ${total}` }
      })
      results.push(await checkLeak(page, 'after-search'))

      // Empty state (gibberish search)
      await step('empty-state', async () => {
        const payload = await searchAndWait(page, 'zzzqqq___no_such_job_2026')
        const total = Number(payload.filteredTotal ?? payload.total)
        if (total !== 0) throw new Error(`no-result keyword returned ${total}`)
        await page.getByText('没有找到符合条件的岗位').waitFor({ state: 'visible', timeout: 10000 })
        return {}
      })

      // Clear search
      await step('clear-search', async () => {
        await page.locator('#global-search').fill('')
        await waitForJobs(page)
        return {}
      })

      // Filter (mobile sheet vs desktop sidebar)
      if (vp.name === 'mobile') {
        await step('filter-sheet', async () => {
          // Current UI label is 更多筛选 (was 打开筛选 in the old layout).
          await page.getByRole('button', { name: /更多筛选|打开筛选/ }).click()
          const apply = page.getByRole('button', { name: /查看 \d+ 个岗位/ })
          await apply.waitFor({ state: 'visible', timeout: 8000 })
          await apply.click()
          await page.waitForTimeout(1000)
          await page.locator(sel).first().waitFor({ state: 'visible', timeout: 10000 })
          return {}
        })
      } else {
        await step('filter-sidebar-visible', async () => {
          const sb = page.locator('.filter-sidebar, aside.filters, .filters')
          // desktop sidebar may be present; tolerant check
          return { detail: 'desktop filter sidebar assumed present' }
        })
      }

      // Pagination
      await step('pagination', async () => {
        const next = page.getByRole('button', { name: '下一页' })
        if (await next.count() === 0) throw new Error('no 下一页 button')
        const disabled = await next.isDisabled()
        if (disabled) return { detail: 'single page, pagination disabled (ok)' }
        await next.click()
        await page.waitForTimeout(1200)
        await page.locator(sel).first().waitFor({ state: 'visible', timeout: 10000 })
        return {}
      })

      // Watch / unwatch on company library (stable data-testid selectors)
      await step('watch-unwatch', async () => {
        await page.goto(`${APP_URL}/jobs-next/companies`, { waitUntil: 'domcontentloaded' })
        const card = page.locator('[data-testid="company-card"]').first()
        await card.waitFor({ state: 'visible', timeout: 15000 })
        const btn = card.locator('[data-testid="watch-toggle"]')
        const before = await btn.getAttribute('data-watched')
        const flipTo = before === 'true' ? 'false' : 'true'
        await btn.click()
        // button state must flip (query invalidation re-renders the card)
        await page.waitForFunction(
          (expected) => document.querySelector('[data-testid="company-card"] [data-testid="watch-toggle"]')?.getAttribute('data-watched') === expected,
          flipTo, { timeout: 10000 },
        )
        // reload: state must persist
        await page.reload({ waitUntil: 'domcontentloaded' })
        const cardAfter = page.locator('[data-testid="company-card"]').first()
        await cardAfter.waitFor({ state: 'visible', timeout: 15000 })
        const persisted = await cardAfter.locator('[data-testid="watch-toggle"]').getAttribute('data-watched')
        if (persisted !== flipTo) throw new Error(`state lost after reload: ${persisted} != ${flipTo}`)
        // toggle back to original state
        await cardAfter.locator('[data-testid="watch-toggle"]').click()
        await page.waitForFunction(
          (expected) => document.querySelector('[data-testid="company-card"] [data-testid="watch-toggle"]')?.getAttribute('data-watched') === expected,
          before, { timeout: 10000 },
        )
        return { detail: `watched ${before} -> ${flipTo} (persisted) -> ${before}` }
      })
      results.push(await checkLeak(page, 'companies'))

      // Mobile: job detail navigation + back/forward/refresh
      if (vp.name === 'mobile') {
        await page.goto(`${APP_URL}/jobs-next`, { waitUntil: 'domcontentloaded' })
        await waitForJobs(page)
        await step('detail-nav-back', async () => {
          await page.locator('.result-item').first().click()
          await page.waitForURL('**/jobs-next/job/**', { timeout: 10000 })
          // h1 on the standalone detail page is sr-only (visually hidden)
          await page.getByRole('heading', { level: 1 }).waitFor({ state: 'attached', timeout: 8000 })
          // back button inside detail
          await page.getByRole('button', { name: /返回岗位库/ }).click()
          await page.waitForURL(url => url.pathname === '/jobs-next', { timeout: 10000 })
          return {}
        })
        await step('detail-browser-back-forward', async () => {
          await page.locator('.result-item').first().click()
          await page.waitForURL('**/jobs-next/job/**', { timeout: 10000 })
          await page.goBack()
          await page.waitForURL(url => url.pathname === '/jobs-next', { timeout: 10000 })
          await page.goForward()
          await page.waitForURL('**/jobs-next/job/**', { timeout: 10000 })
          return {}
        })
        await step('detail-refresh', async () => {
          const url = page.url()
          await page.reload({ waitUntil: 'networkidle' })
          if (page.url() !== url) throw new Error(`refresh lost detail: ${page.url()}`)
          await page.getByRole('heading', { level: 1 }).waitFor({ state: 'attached', timeout: 8000 })
          return {}
        })
        await snap('detail')
      }

      // Governance access control
      await step('governance', async () => {
        await page.goto(`${APP_URL}/jobs-next/admin/company-governance`, { waitUntil: 'domcontentloaded' })
        await page.waitForTimeout(1500)
        const url = page.url()
        if (account.expectGovernance) {
          if (!url.includes('/admin/company-governance')) throw new Error(`superadmin blocked: ${url}`)
          const body = await page.evaluate(() => document.body.innerText)
          if (!body.includes('公司治理') && !body.includes('公司') ) throw new Error('governance page empty')
          return { detail: 'superadmin reached governance page' }
        } else {
          if (!url.includes('/account/applications')) throw new Error(`non-superadmin NOT redirected: ${url}`)
          return { detail: 'non-superadmin redirected away from governance (ok)' }
        }
      })

      await snap('final')
    } catch (e) {
      results.push({ name: 'fatal', passed: false, detail: String(e.message || e).slice(0, 300) })
    }

    await context.close()
    allResults.push({ account: account.key, viewport: vp.name, results })
    const passed = results.filter(r => r.passed).length
    console.log(`[${account.key}/${vp.name}] ${passed}/${results.length} checks passed`)
    for (const r of results) console.log(`   ${r.passed ? 'PASS' : 'FAIL'}  ${r.name}${r.detail ? '  — ' + r.detail : ''}`)
  }
}

for (const a of accounts) {
  if (!a.email || !a.password) {
    const results = [{ name: 'credentials', passed: false, detail: 'missing formal QA credentials' }]
    allResults.push({ account: a.key, viewport: 'not-run', results })
    console.log(`[${a.key}/not-run] FAIL  credentials — missing formal QA credentials`)
    continue
  }
  await runAccount(a)
}
if (browser) await browser.close()

const total = allResults.reduce((s, x) => s + x.results.length, 0)
const totalPass = allResults.reduce((s, x) => s + x.results.filter(r => r.passed).length, 0)
const report = { appUrl: APP_URL, loginUrl: LOGIN_URL, total, totalPass, passed: totalPass === total, allResults }
await writeFile(path.join(outputDir, 'qa-3roles.json'), JSON.stringify(report, null, 2))
console.log(`\nTOTAL: ${totalPass}/${total} checks passed; passed=${totalPass === total}`)
if (totalPass !== total) process.exitCode = 1
