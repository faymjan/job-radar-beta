import type { ResumeAsset } from '../../types'

const escapeHtml = (value: string) => value.replace(/[&<>"']/g, character => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[character] || character))

const safeFileName = (value: string) => value.replace(/[\\/:*?"<>|\u0000-\u001f]/g, '-').trim() || '定制简历'

export const buildResumeDocument = (resume: Pick<ResumeAsset, 'name' | 'content_text' | 'selected_template_id' | 'target_company' | 'target_position'>) => {
  const lines = String(resume.content_text || '').split(/\r?\n/)
  const body = lines.map((line, index) => {
    const text = escapeHtml(line.trim())
    if (!text) return '<div class="space"></div>'
    const heading = /^(?:教育背景|实习经历|工作经历|项目经历|技能|语言|获奖|基本信息|职业摘要|核心能力)/.test(text)
    return heading || index === 0 ? `<h${index === 0 ? '1' : '2'}>${text}</h${index === 0 ? '1' : '2'}>` : `<p>${text}</p>`
  }).join('')
  const subtitle = [resume.target_company, resume.target_position].filter(Boolean).map(value => escapeHtml(String(value))).join(' · ')
  const accent = ({ product: '#21766b', technical: '#6750a4', research: '#a96616', classic: '#223043' } as Record<string, string>)[resume.selected_template_id] || '#223043'
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>${escapeHtml(resume.name)}</title><style>
@page{size:A4;margin:16mm 18mm}*{box-sizing:border-box}body{max-width:174mm;margin:0 auto;color:#1c2735;font:11pt/1.58 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}header{padding:0 0 10mm;border-bottom:3px solid ${accent}}header strong{font-size:9pt;color:${accent};letter-spacing:.08em}main h1{margin:8mm 0 2mm;font-size:22pt;line-height:1.2}main h2{margin:6mm 0 2mm;padding-bottom:1.5mm;border-bottom:1px solid #dce2e8;color:${accent};font-size:12pt}p{margin:1.2mm 0;white-space:pre-wrap}.space{height:2mm}.target{margin-top:2mm;color:#697586;font-size:9pt}@media print{body{max-width:none}}
</style></head><body><header><strong>所向有信 · 可编辑定制简历</strong>${subtitle ? `<div class="target">${subtitle}</div>` : ''}</header><main>${body}</main></body></html>`
}

export const downloadResumeDocument = (resume: ResumeAsset) => {
  const blob = new Blob(['\ufeff', buildResumeDocument(resume)], { type: 'application/msword;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${safeFileName(resume.name)}.doc`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 0)
}

export const printResumeDocument = (resume: ResumeAsset) => {
  const frame = document.createElement('iframe')
  frame.title = '简历打印预览'
  frame.style.cssText = 'position:fixed;width:1px;height:1px;right:0;bottom:0;border:0;opacity:0'
  document.body.appendChild(frame)
  frame.contentDocument?.open()
  frame.contentDocument?.write(buildResumeDocument(resume))
  frame.contentDocument?.close()
  window.setTimeout(() => {
    frame.contentWindow?.focus()
    frame.contentWindow?.print()
    window.setTimeout(() => frame.remove(), 1000)
  }, 120)
}
