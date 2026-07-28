const { chromium } = require('playwright')

function requiredEnv(name) {
  const value = String(process.env[name] || '').trim()
  if (!value) throw new Error(`${name} is required`)
  return value
}

const baseUrl = requiredEnv('JR_VERIFY_BASE_URL').replace(/\/$/, '')
const email = requiredEnv('JR_VERIFY_EMAIL')
const password = requiredEnv('JR_VERIFY_PASSWORD')
const executablePath = String(process.env.CHROME_EXECUTABLE_PATH || '').trim()
const targets = [
  ['root', '/'],
  ['jobs', '/jobs-next'],
  ['companies', '/jobs-next/companies'],
  ['company governance', '/jobs-next/admin/company-governance'],
]

;(async () => {
  const browser = await chromium.launch({
    headless: true,
    ...(executablePath ? { executablePath } : {}),
  })
  let failures = 0
  try {
    const context = await browser.newContext()
    const page = await context.newPage()
    const consoleErrors = []
    const pageErrors = []
    page.on('console', message => {
      if (message.type() === 'error') consoleErrors.push(message.text())
    })
    page.on('pageerror', error => pageErrors.push(error.message))

    await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded' })
    await page.getByRole('textbox', { name: '邮箱' }).fill(email)
    await page.getByRole('textbox', { name: '密码' }).fill(password)
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForURL(url => !String(url).includes('/login'))

    for (const [name, path] of targets) {
      await page.goto(`${baseUrl}${path}`, { waitUntil: 'domcontentloaded' })
      const mounted = await page.locator('#app').evaluate(
        element => element.children.length > 0)
      const passed = mounted && !page.url().includes('/login')
      if (!passed) failures += 1
      console.log(`${name}: ${passed ? 'PASS' : 'FAIL'}`)
    }
    if (consoleErrors.length || pageErrors.length) failures += 1
    console.log(
      `browser errors: console=${consoleErrors.length} page=${pageErrors.length}`)
  } finally {
    await browser.close()
  }
  process.exitCode = failures ? 1 : 0
})().catch(error => {
  console.error(`verify failed: ${error.message}`)
  process.exitCode = 1
})
