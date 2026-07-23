import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { chromium } from 'playwright'

const baseUrl = process.env.JOBRADAR_E2E_BASE_URL || 'http://127.0.0.1:38080'
const email = process.env.JOBRADAR_E2E_EMAIL || 'faymeg.admin@local.test'
const password = process.env.JOBRADAR_E2E_PASSWORD
if (!password) throw new Error('JOBRADAR_E2E_PASSWORD is required')

const outputDir = path.resolve(process.cwd(), '..', 'artifacts', 'browser')
await mkdir(outputDir, { recursive: true })

const browser = await chromium.launch({ channel: 'chrome', headless: true })
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  extraHTTPHeaders: { 'X-Forwarded-For': '127.0.0.42' },
})
const page = await context.newPage()
const consoleProblems = []
const missingResources = []

page.on('console', message => {
  if (message.type() === 'error' || message.type() === 'warning') {
    consoleProblems.push(`${message.type()}: ${message.text()}`)
  }
})
page.on('pageerror', error => consoleProblems.push(`pageerror: ${error.message}`))
page.on('response', response => {
  if (response.status() === 404 && new URL(response.url()).origin === new URL(baseUrl).origin) {
    missingResources.push(response.url())
  }
})

await page.goto(`${baseUrl}/login`, { waitUntil: 'networkidle' })
await page.getByRole('textbox', { name: '邮箱' }).fill(email)
await page.getByRole('textbox', { name: '密码' }).fill(password)
await page.getByRole('button', { name: '登录', exact: true }).click()
await Promise.race([
  page.waitForURL(/\/jobs-next(?:[/?#]|$)/),
  page.waitForTimeout(8000),
])
if (!/\/jobs-next(?:[/?#]|$)/.test(page.url())) {
  throw new Error(`登录未进入岗位库：${page.url()}；${(await page.locator('main').innerText()).slice(0, 500)}`)
}

const cases = [
  { width: 1440, height: 900, theme: 'light' },
  { width: 1024, height: 768, theme: 'light' },
  { width: 768, height: 1024, theme: 'light' },
  { width: 390, height: 844, theme: 'light' },
  { width: 320, height: 568, theme: 'light' },
  { width: 1440, height: 900, theme: 'dark' },
]
const results = []

for (const item of cases) {
  await page.setViewportSize({ width: item.width, height: item.height })
  await page.goto(`${baseUrl}/jobs-next?pageSize=20`, { waitUntil: 'domcontentloaded' })
  await page.evaluate(theme => {
    localStorage.setItem('theme', theme)
    document.documentElement.dataset.theme = theme
  }, item.theme)
  await page.locator('.result-count strong').waitFor()
  await page.waitForFunction(() => document.querySelector('.result-count strong')?.textContent?.trim() !== '0')
  const contentSelector = item.width > 1100 ? '.desktop-table tbody tr' : '.mobile-cards .card'
  await page.locator(contentSelector).first().waitFor({ state: 'visible' })

  const dimensions = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }))
  const visibleItems = await page.locator(contentSelector).evaluateAll((nodes, viewportHeight) =>
    nodes.filter(node => {
      const box = node.getBoundingClientRect()
      return box.bottom > 0 && box.top < viewportHeight
    }).length, item.height)
  const firstBox = await page.locator(contentSelector).first().evaluate(node => {
    const box = node.getBoundingClientRect()
    return { top: box.top, bottom: box.bottom, width: box.width, height: box.height }
  })
  const passed = dimensions.scrollWidth <= dimensions.clientWidth + 1
    && Boolean(firstBox)
    && (item.width !== 1440 || item.theme === 'dark' || visibleItems >= 3)
    && (item.width !== 390 || (firstBox?.top || item.height) < item.height)
  results.push({
    viewport: `${item.width}x${item.height}`,
    theme: item.theme,
    horizontalOverflow: Math.max(0, dimensions.scrollWidth - dimensions.clientWidth),
    visibleItems,
    firstItemTop: firstBox?.top ?? null,
    passed,
  })
  await page.screenshot({
    path: path.join(outputDir, `jobs-${item.width}x${item.height}-${item.theme}.png`),
    fullPage: false,
  })

  if (item.width === 390 && item.theme === 'light') {
    await page.getByRole('button', { name: '打开筛选' }).click()
    const applyFilter = page.getByRole('button', { name: /查看 \d+ 个岗位/ })
    await applyFilter.waitFor({ state: 'visible' })
    const filterBox = await applyFilter.boundingBox()
    results.push({
      viewport: '390x844',
      feature: 'filter-sheet',
      applyButtonVisible: Boolean(filterBox && filterBox.y + filterBox.height <= item.height),
      passed: Boolean(filterBox && filterBox.y + filterBox.height <= item.height),
    })
    await page.screenshot({
      path: path.join(outputDir, 'jobs-390x844-filter-sheet.png'),
      fullPage: false,
    })
    await page.getByRole('button', { name: '关闭筛选' }).click()

    await page.locator('.mobile-cards .card .main').first().click()
    await page.waitForURL('**/jobs-next/job/**')
    const detailUrl = page.url()
    await page.reload({ waitUntil: 'networkidle' })
    results.push({
      viewport: '390x844',
      feature: 'direct-detail-refresh',
      url: detailUrl,
      passed: page.url() === detailUrl
        && await page.getByRole('heading', { level: 1 }).count() > 0
        && await page.getByText('职位描述与任职要求', { exact: true }).count() > 0,
    })
    await page.screenshot({
      path: path.join(outputDir, 'job-detail-390x844-light.png'),
      fullPage: false,
    })
  }
}

await browser.close()
const report = {
  baseUrl,
  chrome: 'system Google Chrome',
  results,
  consoleProblems: [...new Set(consoleProblems)],
  missingResources: [...new Set(missingResources)],
  passed: results.every(item => item.passed)
    && consoleProblems.length === 0
    && missingResources.length === 0,
}
await writeFile(path.join(outputDir, 'responsive-qa.json'), JSON.stringify(report, null, 2))
console.log(JSON.stringify(report, null, 2))
if (!report.passed) process.exitCode = 1
