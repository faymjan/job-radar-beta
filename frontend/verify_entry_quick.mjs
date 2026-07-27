import { chromium } from 'playwright'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const ctx = await browser.newContext()
const page = await ctx.newPage()
// logged-out root -> login on 5175
await page.goto('http://127.0.0.1:5175/', { waitUntil: 'networkidle' })
await page.waitForTimeout(1200)
console.log('logged-out root ->', page.url(), '| form:', await page.locator('#f-login').isVisible().catch(() => false))
// login
await page.locator('#f-login input[name="email"]').fill('codex-browser-ordinary@example.test')
await page.locator('#f-login input[name="password"]').fill('QA-Preview-2026!')
await page.locator('#f-login button[type="submit"]').click()
await page.waitForURL('**/jobs-next**', { timeout: 15000 })
console.log('after login ->', page.url())
await page.reload({ waitUntil: 'networkidle' })
console.log('after refresh ->', page.url(), '| total:', (await page.locator('.result-count strong').innerText().catch(() => '?')).trim())
await browser.close()
