import { launchChromium, requiredEnv } from './e2e/runtime.mjs'

const baseUrl = requiredEnv('JOBRADAR_E2E_BASE_URL').replace(/\/$/, '')
const email = requiredEnv('JOBRADAR_E2E_EMAIL')
const password = requiredEnv('JOBRADAR_E2E_PASSWORD')

const browser = await launchChromium()
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  const consoleErrors = []
  const pageErrors = []
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('pageerror', error => pageErrors.push(error.message))

  await page.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded' })
  await page.getByRole('heading', {
    level: 1,
    name: '把分散的招聘信息 拆成看得懂的单岗位',
  }).waitFor()
  await page.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded' })
  await page.getByRole('textbox', { name: '邮箱' }).fill(email)
  await page.getByRole('textbox', { name: '密码' }).fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.waitForURL(/\/jobs-next(?:[/?#]|$)/)
  await page.reload({ waitUntil: 'networkidle' })
  if (!/\/jobs-next(?:[/?#]|$)/.test(page.url())) {
    throw new Error(`session was not preserved after refresh: ${page.url()}`)
  }
  if (consoleErrors.length || pageErrors.length) {
    throw new Error(
      `browser errors: console=${consoleErrors.length} page=${pageErrors.length}`)
  }
  console.log('entry quick verify: PASS')
} finally {
  await browser.close()
}
