import { chromium } from 'playwright'

const targets = [
  ['根路径 /', 'http://127.0.0.1:18294/'],
  ['岗位库 /jobs-next', 'http://127.0.0.1:18294/jobs-next'],
  ['公司库 /jobs-next/companies', 'http://127.0.0.1:18294/jobs-next/companies'],
  ['治理后台 /jobs-next/admin/company-governance', 'http://127.0.0.1:18294/jobs-next/admin/company-governance'],
]

const browser = await chromium.launch({
  executablePath: '/Users/faymeg/Library/Caches/ms-playwright/chromium_headless_shell-1228/chrome-headless-shell-mac-arm64/chrome-headless-shell',
})
const page = await browser.newPage()
let fail = 0

for (const [name, url] of targets) {
  await page.goto(url, { waitUntil: 'networkidle', timeout: 20000 })
  await page.waitForTimeout(800)
  const finalUrl = page.url()
  const title = await page.title()
  const body = await page.evaluate(() => document.body.innerText.slice(0, 400))
  const appMounted = await page.evaluate(() => {
    const el = document.getElementById('app')
    return !!el && el.children.length > 0
  })
  const baseHint = /public base URL|base URL of \/static\/next/i.test(body)
  const ok = appMounted && !baseHint
  if (!ok) fail++
  console.log(`\n=== ${name} ===`)
  console.log(`最终URL: ${finalUrl}`)
  console.log(`标题: ${title}`)
  console.log(`应用已挂载: ${appMounted} | 出现英文base提示: ${baseHint} | ${ok ? 'PASS' : 'FAIL'}`)
  console.log(`页面文本预览: ${body.replace(/\n+/g, ' | ').slice(0, 200)}`)
}

await browser.close()
process.exit(fail ? 1 : 0)
