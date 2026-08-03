import { mkdir } from 'node:fs/promises'
import path from 'node:path'
import { launchChromium, requiredEnv } from './runtime.mjs'

const baseUrl = requiredEnv('JOBRADAR_E2E_BASE_URL').replace(/\/$/, '')
const outputDir = process.env.JOBRADAR_E2E_OUTPUT_DIR || '/tmp/jobradar-vip-frontend-qa'
await mkdir(outputDir, { recursive: true })

const publicJob = {
  job_id: 'public-1', company: '本地科技', position: '数据分析师', location: '上海',
  basic_summary: '分析业务数据并支持产品决策。', last_change_at: '2026-07-29T10:00:00Z',
}
const foreignAccess = {
  policyVersion: 'foreign-enterprise-access-v1',
  fullContent: false,
  reason: 'foreign_enterprise_vip_required',
}
const foreignPreview = {
  job_id: 'foreign-1', company: 'Verified Company', position: 'Product Engineer', location: '北京',
  enterprise_nature: 'FOREIGN_ENTERPRISE', content_access: foreignAccess,
  basic_summary: '参与核心产品研发与跨团队协作。', last_change_at: '2026-07-29T11:00:00Z',
  requirements: 'PROTECTED_DUTIES', apply_url: 'https://protected.example/apply',
  match: { decision_summary: 'PROTECTED_AI_ANALYSIS' },
}
const foreignFull = {
  ...foreignPreview,
  content_access: { policyVersion: 'foreign-enterprise-access-v1', fullContent: true },
  requirements: '岗位职责：负责完整产品交付\n任职要求：具备工程实践经验',
  apply_url: 'https://official.example/apply',
}

const cases = [
  { name: 'free-desktop', role: 'user', membershipTier: 'free', viewport: { width: 1440, height: 900 }, mode: 'locked' },
  { name: 'free-mobile', role: 'user', membershipTier: 'free', viewport: { width: 390, height: 844 }, mode: 'locked' },
  { name: 'vip-desktop', role: 'user', membershipTier: 'vip', viewport: { width: 1440, height: 900 }, mode: 'full' },
  { name: 'admin-desktop', role: 'admin', membershipTier: 'free', viewport: { width: 1440, height: 900 }, mode: 'full' },
]

const browser = await launchChromium()
const results = []

for (const scenario of cases) {
  const context = await browser.newContext({ viewport: scenario.viewport })
  const page = await context.newPage()
  const consoleErrors = []
  const pageErrors = []
  const requestFailures = []
  const unmatchedApi = []
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()) })
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('requestfailed', request => requestFailures.push(`${request.method()} ${request.url()}`))

  await page.route(`${baseUrl}/api/**`, async route => {
    const request = route.request()
    const url = new URL(request.url())
    const json = payload => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(payload) })
    if (url.pathname === '/api/v2/session') {
      return json({ csrfToken: 'qa-csrf', user: { role: scenario.role, membershipTier: scenario.membershipTier, displayName: 'QA User' } })
    }
    if (url.pathname === '/api/v2/job-filters') {
      return json({ industries: [], companyNatures: [], batches: [], recruitmentTargets: [], audienceOptions: [], deadlineStatuses: [], applicationStatuses: [], recordKinds: [], pageSizes: [40] })
    }
    if (url.pathname === '/api/v2/jobs') {
      const foreign = scenario.mode === 'full' ? foreignFull : foreignPreview
      return json({ items: [foreign, publicJob], page: 1, pageSize: 40, total: 81, totalPages: 3 })
    }
    if (url.pathname === '/api/v2/jobs/foreign-1') {
      const job = scenario.mode === 'full' ? foreignFull : foreignPreview
      return json({ job, ...(scenario.mode === 'full' ? { match: { overall_score: 91, decision_summary: '完整 AI 匹配分析' } } : { match: foreignPreview.match }) })
    }
    unmatchedApi.push(`${request.method()} ${url.pathname}`)
    return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'unmatched_test_request' }) })
  })

  await page.goto(`${baseUrl}/jobs-next`, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(500)
  if (await page.locator('.result-count strong').count() !== 1) {
    throw new Error(`catalog did not mount: url=${page.url()} body=${(await page.locator('body').innerText()).slice(0, 500)} console=${consoleErrors.join(' | ')} unmatched=${unmatchedApi.join(' | ')}`)
  }
  const catalogText = await page.locator('body').innerText()
  const catalogPassed = catalogText.includes('81')
    && catalogText.includes('Product Engineer')
    && catalogText.includes('本地科技')
    && catalogText.includes('外企')
    && (scenario.mode === 'full' || catalogText.includes('VIP 专享'))

  await page.goto(`${baseUrl}/jobs-next/job/foreign-1`, { waitUntil: 'networkidle' })
  const body = await page.locator('body').innerText()
  const html = await page.locator('body').innerHTML()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  const backBox = await page.getByRole('button', { name: '返回岗位库' }).boundingBox()
  const locked = scenario.mode === 'locked'
  const accessCount = await page.locator('.vip-access').count()
  let mobileActionOrder = true
  if (scenario.viewport.width === 390) {
    const continueBox = await page.getByText('继续浏览岗位', { exact: true }).boundingBox()
    const upgradeBox = await page.getByText('查看 VIP 方案', { exact: true }).boundingBox()
    mobileActionOrder = Boolean(continueBox && upgradeBox && continueBox.y < upgradeBox.y)
  }
  const detailPassed = locked
    ? accessCount === 1 && body.includes('查看 VIP 方案') && body.includes('继续浏览岗位')
      && !html.includes('PROTECTED_') && !html.includes('protected.example')
    : accessCount === 0 && body.includes('负责完整产品交付')
      && body.includes('完整 AI 匹配分析') && html.includes('https://official.example/apply')
  const passed = catalogPassed && detailPassed && overflow <= 1 && Boolean(backBox && backBox.y >= 0)
    && mobileActionOrder && consoleErrors.length === 0 && pageErrors.length === 0
    && requestFailures.length === 0 && unmatchedApi.length === 0

  await page.screenshot({ path: path.join(outputDir, `${scenario.name}.png`), fullPage: true })
  results.push({
    name: scenario.name,
    viewport: `${scenario.viewport.width}x${scenario.viewport.height}`,
    catalogPassed, detailPassed, horizontalOverflow: Math.max(0, overflow),
    backVisible: Boolean(backBox && backBox.y >= 0), mobileActionOrder,
    consoleErrors, pageErrors, requestFailures, unmatchedApi, passed,
  })
  await context.close()
}

await browser.close()
console.log(JSON.stringify({ baseUrl, outputDir, results, passed: results.every(result => result.passed) }, null, 2))
if (!results.every(result => result.passed)) process.exitCode = 1
