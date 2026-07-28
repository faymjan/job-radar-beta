import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { chromium } from 'playwright'

export const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
export const repositoryDir = path.resolve(frontendDir, '..')

export function requiredEnv(name) {
  const value = String(process.env[name] || '').trim()
  if (!value) throw new Error(`${name} is required`)
  return value
}

export function launchChromium(options = {}) {
  const executablePath = String(process.env.CHROME_EXECUTABLE_PATH || '').trim()
  return chromium.launch({
    headless: true,
    ...options,
    ...(executablePath ? { executablePath } : {}),
  })
}
