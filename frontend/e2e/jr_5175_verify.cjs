const { chromium } = require('playwright')

const BASE = 'http://127.0.0.1:5175'
// 固定三账号（从环境变量读取，密码不写入代码库）；默认用超管验收治理后台
const EMAIL = process.env.JR_VERIFY_EMAIL || 'faymeg@qq.com'
const PASSWORD = process.env.JR_VERIFY_PASSWORD || ''
const targets = [
  ['根路径 /', BASE + '/'],
  ['岗位库 /jobs-next', BASE + '/jobs-next'],
  ['公司库 /jobs-next/companies', BASE + '/jobs-next/companies'],
  ['治理后台 /jobs-next/admin/company-governance', BASE + '/jobs-next/admin/company-governance'],
]

;(async () => {
  if (!PASSWORD) { console.error('缺少 JR_VERIFY_PASSWORD'); process.exit(1) }
  const browser = await chromium.launch({
    executablePath: '/Users/faymeg/Library/Caches/ms-playwright/chromium_headless_shell-1228/chrome-headless-shell-mac-arm64/chrome-headless-shell',
  })
  const ctx = await browser.newContext()
  const page = await ctx.newPage()
  // 收集 console 错误与页面异常
  const consoleErrors = []
  const pageErrors = []
  page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()) })
  page.on('pageerror', e => pageErrors.push(e.message))

  // 1) 通过 5175 的登录页真实登录（单一入口）
  await page.goto(BASE + '/login', { waitUntil: 'load', timeout: 20000 })
  await page.getByRole('textbox', { name: '邮箱' }).fill(EMAIL)
  await page.getByRole('textbox', { name: '密码' }).fill(PASSWORD)
  await Promise.all([
    page.waitForURL(u => !String(u).includes('/login'), { timeout: 15000 }).catch(() => {}),
    page.locator('#f-login button[type=submit]').click(),
  ])
  await page.waitForTimeout(1500)
  console.log('登录后URL: ' + page.url())

  let fail = 0
  for (const [name, url] of targets) {
    await page.goto(url, { waitUntil: 'load', timeout: 20000 })
    await page.waitForTimeout(2000)
    const finalUrl = page.url()
    const title = await page.title()
    const body = await page.evaluate(() => document.body.innerText.slice(0, 500))
    const appMounted = await page.evaluate(() => {
      const el = document.getElementById('app')
      return !!el && el.children.length > 0
    })
    const baseHint = /public base URL|base URL of \/static\/next|The server is configured/i.test(body)
    const ok = appMounted && !baseHint && !finalUrl.includes('/login')
    if (!ok) fail++
    console.log('=== ' + name + ' ===')
    console.log('最终URL: ' + finalUrl + ' | 标题: ' + title)
    console.log('应用已挂载: ' + appMounted + ' | 英文base提示: ' + baseHint + ' | ' + (ok ? 'PASS' : 'FAIL'))
    console.log('文本预览: ' + body.replace(/\s+/g, ' ').slice(0, 160))
    console.log('')
  }

  await browser.close()
  console.log('Console错误数: ' + consoleErrors.length + (consoleErrors.length ? ' | ' + consoleErrors.slice(0,3).join(' || ') : ''))
  console.log('页面异常数: ' + pageErrors.length + (pageErrors.length ? ' | ' + pageErrors.slice(0,3).join(' || ') : ''))
  if (consoleErrors.length || pageErrors.length) fail++
  console.log(fail ? `结果: ${fail} 项 FAIL` : '结果: 全部 PASS')
  process.exit(fail ? 1 : 0)
})().catch(e => { console.error('ERR', e.message); process.exit(1) })
