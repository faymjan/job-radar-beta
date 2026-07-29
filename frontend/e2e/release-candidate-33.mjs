import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { launchChromium, repositoryDir, requiredEnv } from './runtime.mjs'

const baseUrl = requiredEnv('JOBRADAR_E2E_BASE_URL').replace(/\/$/, '')
const accounts = {
  user: {
    email: requiredEnv('JR_ACCEPTANCE_USER_EMAIL'),
    password: requiredEnv('JOBRADAR_ACCEPTANCE_USER_PASSWORD'),
  },
  vip: {
    email: requiredEnv('JR_ACCEPTANCE_VIP_EMAIL'),
    password: requiredEnv('JOBRADAR_ACCEPTANCE_VIP_PASSWORD'),
  },
  superadmin: {
    email: requiredEnv('JR_ACCEPTANCE_SUPERADMIN_EMAIL'),
    password: requiredEnv('JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD'),
  },
}
const outputDir = path.resolve(repositoryDir, 'artifacts', 'browser', 'release-candidate-33')
await mkdir(outputDir, { recursive: true })

const browser = await launchChromium()
const results = []
const consoleErrors = []
const pageErrors = []
const contexts = []
const expectedUnauthorizedPages = new WeakSet()

function trackPage(page, label) {
  page.on('console', message => {
    if (message.type() !== 'error') return
    if (expectedUnauthorizedPages.has(page) && message.text().includes('401 (Unauthorized)')) return
    consoleErrors.push({ page: label, message: message.text() })
  })
  page.on('pageerror', error => pageErrors.push({ page: label, message: error.message }))
  return page
}

async function createPage(label, viewport = { width: 1440, height: 900 }) {
  const context = await browser.newContext({ viewport })
  contexts.push(context)
  return trackPage(await context.newPage(), label)
}

async function login(page, account) {
  await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded' })
  await page.getByRole('textbox', { name: '邮箱' }).fill(account.email)
  await page.getByRole('textbox', { name: '密码' }).fill(account.password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.waitForURL(/\/jobs-next(?:[/?#]|$)/, { timeout: 15000 })
}

async function check(number, name, action) {
  const started = Date.now()
  try {
    const detail = await action()
    results.push({ number, name, status: 'PASS', detail: detail || '', durationMs: Date.now() - started })
    console.log(`${String(number).padStart(2, '0')}. PASS ${name}`)
  } catch (error) {
    const detail = String(error?.message || error).slice(0, 500)
    results.push({ number, name, status: 'FAIL', detail, durationMs: Date.now() - started })
    console.log(`${String(number).padStart(2, '0')}. FAIL ${name}: ${detail}`)
  }
}

async function waitForJobs(page) {
  await page.locator('.result-count strong').waitFor({ state: 'visible', timeout: 20000 })
  await page.waitForFunction(() => {
    const value = document.querySelector('.result-count strong')?.textContent || ''
    return Number(value.replace(/[^0-9]/g, '')) > 0
  }, null, { timeout: 20000 })
  await page.locator('#job-results').waitFor({ state: 'visible' })
}

async function chooseCities(locationControl, selections) {
  const details = locationControl.locator('details')
  for (const [province, city] of selections) {
    // The province <select> lives INSIDE the <details> panel, so open it first.
    if (await details.getAttribute('open') === null) await details.locator('summary').click()
    await locationControl.locator('select').selectOption(province)
    const checkbox = details.locator('.city-options label').filter({ hasText: city }).getByRole('checkbox')
    await checkbox.check()
  }
  // Collapse the panel so it does not cover subsequent click targets.
  if (await details.getAttribute('open') !== null) await details.locator('summary').click()
}

let anonymous
let ordinaryLogin
let ordinary
let vip
let superadmin

try {
  anonymous = await createPage('anonymous')
  await check(1, '首页入口', async () => {
    await anonymous.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded' })
    await anonymous.getByRole('heading', {
      level: 1,
      name: '把分散的招聘信息 拆成看得懂的单岗位',
    }).waitFor({ state: 'visible' })
    return 'public entry is reachable'
  })
  await check(2, '登录页', async () => {
    await anonymous.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded' })
    await anonymous.getByRole('textbox', { name: '邮箱' }).waitFor()
    await anonymous.getByRole('textbox', { name: '密码' }).waitFor()
    await anonymous.getByRole('button', { name: '登录', exact: true }).waitFor()
  })

  ordinaryLogin = await createPage('ordinary-login')
  await check(3, '普通用户登录', async () => login(ordinaryLogin, accounts.user))
  expectedUnauthorizedPages.add(ordinaryLogin)
  vip = await createPage('vip-mobile', { width: 390, height: 844 })
  await check(4, 'VIP 登录', async () => login(vip, accounts.vip))
  superadmin = await createPage('superadmin')
  await check(5, '超管登录', async () => login(superadmin, accounts.superadmin))

  ordinary = await createPage('ordinary-recovery')
  await check(6, '错误密码', async () => {
    await ordinary.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded' })
    await ordinary.getByRole('textbox', { name: '邮箱' }).fill(accounts.user.email)
    await ordinary.getByRole('textbox', { name: '密码' }).fill(`${accounts.user.password}-invalid`)
    expectedUnauthorizedPages.add(ordinary)
    await ordinary.getByRole('button', { name: '登录', exact: true }).click()
    await ordinary.waitForTimeout(350)
    expectedUnauthorizedPages.delete(ordinary)
    if (!ordinary.url().includes('/login')) throw new Error('wrong password created a session')
  })
  await check(7, '错误后正确密码', async () => {
    await ordinary.getByRole('textbox', { name: '密码' }).fill(accounts.user.password)
    await ordinary.getByRole('button', { name: '登录', exact: true }).click()
    await ordinary.waitForURL(/\/jobs-next(?:[/?#]|$)/, { timeout: 15000 })
  })
  await check(8, '刷新保持登录', async () => {
    await ordinary.reload({ waitUntil: 'networkidle' })
    if (ordinary.url().includes('/login')) throw new Error('session lost after refresh')
  })
  await check(9, '退出会话失效', async () => {
    await ordinaryLogin.locator('.account > button').click()
    await ordinaryLogin.getByRole('button', { name: '退出登录' }).click()
    await ordinaryLogin.waitForURL(/\/login(?:[/?#]|$)/)
    await ordinaryLogin.goto(`${baseUrl}/jobs-next`, { waitUntil: 'domcontentloaded' })
    await ordinaryLogin.waitForURL(/\/login(?:[/?#]|$)/)
  })

  await check(10, '岗位列表', async () => {
    await ordinary.goto(`${baseUrl}/jobs-next`, { waitUntil: 'domcontentloaded' })
    await waitForJobs(ordinary)
  })
  await check(11, '岗位 total', async () => {
    const value = await ordinary.locator('.result-count strong').innerText()
    const total = Number(value.replace(/[^0-9]/g, ''))
    if (!(total > 0)) throw new Error(`invalid total: ${value}`)
    return `total=${total}`
  })
  await check(12, '岗位关键词搜索', async () => {
    await ordinary.locator('#global-search').fill('工程师')
    await ordinary.waitForFunction(() => new URL(location.href).searchParams.get('keyword') === '工程师')
    await ordinary.locator('#job-results').waitFor({ state: 'visible' })
  })
  await check(13, '岗位地点多选', async () => {
    const control = ordinary.locator('.quick-location')
    await chooseCities(control, [['上海市', '上海'], ['浙江省', '杭州']])
    await ordinary.waitForFunction(() =>
      new URL(location.href).searchParams.get('location') === '上海,杭州')
    // Current design summarizes selections inside the picker <summary> (no chip list).
    const summaryText = await control.locator('details summary').innerText()
    if (!summaryText.includes('上海') || !summaryText.includes('杭州')) {
      throw new Error(`selected cities are not both visible: ${summaryText}`)
    }
  })
  await check(14, '岗位筛选重置', async () => {
    await ordinary.locator('.reset-filters').click()
    await ordinary.waitForFunction(() => {
      const query = new URL(location.href).searchParams
      return !query.get('keyword') && !query.get('location')
    })
  })
  await check(15, '岗位分页', async () => {
    const next = ordinary.getByRole('button', { name: '下一页' })
    await ordinary.waitForFunction(() => {
      const button = [...document.querySelectorAll('button')]
        .find(item => item.textContent?.trim() === '下一页')
      return button && !button.disabled
    })
    if (await next.isDisabled()) throw new Error('next page unexpectedly disabled')
    await next.click()
    await ordinary.waitForFunction(() => new URL(location.href).searchParams.get('page') === '2')
    await waitForJobs(ordinary)
  })
  await check(16, '岗位详情', async () => {
    // The jobs page now defaults to browse mode (.result-item + inline detail panel).
    // The '岗位详情' dialog drawer only exists in table mode, so switch views first.
    await ordinary.goto(`${baseUrl}/jobs-next?view=table`, { waitUntil: 'domcontentloaded' })
    await waitForJobs(ordinary)
    await ordinary.locator('.role-button').first().click()
    const drawer = ordinary.getByRole('dialog', { name: '岗位详情' })
    await drawer.waitFor({ state: 'visible' })
    await drawer.getByRole('heading').first().waitFor()
  })
  await check(17, '岗位收藏', async () => {
    const drawer = ordinary.getByRole('dialog', { name: '岗位详情' })
    const button = drawer.getByRole('button', { name: '加入想投' })
    await button.click()
    await ordinary.getByText('已加入想投', { exact: true }).waitFor({ timeout: 10000 })
  })

  await check(18, '公司列表', async () => {
    await ordinary.goto(`${baseUrl}/jobs-next/companies`, { waitUntil: 'domcontentloaded' })
    await ordinary.locator('.company-grid article').first().waitFor({ timeout: 20000 })
  })
  await check(19, '公司 total', async () => {
    const value = await ordinary.locator('.hero-stat strong').innerText()
    if (!(Number(value.replace(/[^0-9]/g, '')) > 0)) throw new Error(`invalid company total: ${value}`)
  })
  await check(20, '公司搜索', async () => {
    const company = (await ordinary.locator('.company-grid article h2').first().innerText()).trim()
    await ordinary.getByPlaceholder('搜索公司或行业').fill(company)
    await ordinary.waitForFunction(expected =>
      new URL(location.href).searchParams.get('keyword') === expected, company)
    await ordinary.locator('.company-grid article').first().waitFor({ timeout: 15000 })
  })
  await check(21, '公司地点多选', async () => {
    const control = ordinary.locator('.company-filters .location-select').first()
    await chooseCities(control, [['上海市', '上海'], ['浙江省', '杭州']])
    await ordinary.waitForFunction(() =>
      new URL(location.href).searchParams.get('companyLocation') === '上海,杭州')
    await ordinary.locator('.companies-page').waitFor({ state: 'visible' })
  })
  await check(22, '公司筛选重置', async () => {
    await ordinary.locator('.reset-company-filters').click()
    await ordinary.waitForFunction(() => {
      const query = new URL(location.href).searchParams
      return !query.get('keyword') && !query.get('companyLocation') && !query.get('recruitmentRegion')
    })
    await ordinary.locator('.company-grid article').first().waitFor({ timeout: 20000 })
  })
  await check(23, '公司详情', async () => {
    await ordinary.getByRole('link', { name: /查看全部岗位/ }).first().click()
    await ordinary.waitForURL(/\/jobs-next\/companies\//)
    await ordinary.locator('.company-description').waitFor()
  })
  await check(24, '公司岗位', async () => {
    await ordinary.locator('.company-jobs .company-job-card').first().waitFor({ timeout: 20000 })
  })

  await check(25, '人物画像读取', async () => {
    await vip.goto(`${baseUrl}/jobs-next/profile`, { waitUntil: 'domcontentloaded' })
    await vip.locator('[data-profile-field="graduation_status"]').waitFor({ timeout: 20000 })
  })
  await check(26, '毕业日期保存', async () => {
    await vip.locator('[data-profile-field="graduation_status"]').selectOption('studying')
    await vip.locator('[data-profile-field="expected_graduation_date"]').fill('2027-12')
    await vip.getByRole('button', { name: '保存画像' }).click()
    await vip.getByText(/资料已保存/).first().waitFor({ timeout: 15000 })
  })
  await check(27, '届别计算', async () => {
    const cohort = await vip.locator('.cohort-result').innerText()
    if (!cohort.includes('2027 届') || !cohort.includes('12 月')) {
      throw new Error(`unexpected cohort display: ${cohort}`)
    }
    await vip.reload({ waitUntil: 'networkidle' })
    if (await vip.locator('[data-profile-field="expected_graduation_date"]').inputValue() !== '2027-12') {
      throw new Error('graduation date did not persist across refresh')
    }
  })
  await check(28, 'AI 推荐入口', async () => {
    await vip.goto(`${baseUrl}/jobs-next/recommendations`, { waitUntil: 'domcontentloaded' })
    await vip.locator('#recommendation-chat').waitFor({ timeout: 20000 })
    await vip.getByText('准备调整的画像字段').count()
  })
  await check(29, '普通用户治理后台拒绝', async () => {
    await ordinary.goto(`${baseUrl}/jobs-next/admin/company-governance`, { waitUntil: 'domcontentloaded' })
    await ordinary.waitForURL(/\/jobs-next\/account\/applications/)
  })
  await check(30, 'VIP 治理后台拒绝', async () => {
    await vip.goto(`${baseUrl}/jobs-next/admin/company-governance`, { waitUntil: 'domcontentloaded' })
    await vip.waitForURL(/\/jobs-next\/account\/applications/)
  })
  await check(31, '超管治理后台可达', async () => {
    await superadmin.goto(`${baseUrl}/jobs-next/admin/company-governance`, { waitUntil: 'domcontentloaded' })
    await superadmin.waitForURL(/\/jobs-next\/admin\/company-governance/)
    await superadmin.getByRole('heading', { name: /公司/ }).first().waitFor({ timeout: 20000 })
  })
  await check(32, '普通页面无内部 ID 和 reason code', async () => {
    await ordinary.goto(`${baseUrl}/jobs-next`, { waitUntil: 'domcontentloaded' })
    await waitForJobs(ordinary)
    const text = await ordinary.locator('body').innerText()
    const forbidden = [
      'company_key', 'entity_id', 'reason code', 'SOURCE_STATUS_UNKNOWN',
      'FIELD_INCOMPLETE', 'mapping_status', '信息待确认', '状态待核实', '待核实',
    ].filter(value => text.includes(value))
    if (forbidden.length) throw new Error(`visible internal copy: ${forbidden.join(', ')}`)
  })
  await check(33, 'Console/page error 为 0', async () => {
    if (consoleErrors.length || pageErrors.length) {
      throw new Error(`console=${consoleErrors.length} page=${pageErrors.length}`)
    }
  })

  await ordinary.screenshot({ path: path.join(outputDir, 'jobs-desktop.png'), fullPage: false })
  await vip.screenshot({ path: path.join(outputDir, 'vip-mobile.png'), fullPage: false })
} finally {
  await Promise.all(contexts.map(context => context.close().catch(() => {})))
  await browser.close()
}

const passed = results.filter(item => item.status === 'PASS').length
const report = {
  suite: 'JobRadar equivalent 33-item release candidate acceptance',
  baseUrl,
  generatedAt: new Date().toISOString(),
  total: 33,
  passed,
  failed: 33 - passed,
  skipped: 0,
  results,
  browserErrors: { console: consoleErrors, page: pageErrors },
}
await writeFile(path.join(outputDir, 'release-candidate-33.json'), `${JSON.stringify(report, null, 2)}\n`)
console.log(`release candidate acceptance: ${passed}/33 PASS, ${33 - passed} FAIL, 0 SKIP`)
if (passed !== 33) process.exitCode = 1
