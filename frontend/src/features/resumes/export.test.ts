import { describe, expect, it } from 'vitest'
import { buildResumeDocument } from './export'

describe('resume document export', () => {
  it('renders a targeted A4 document and escapes user text', () => {
    const html = buildResumeDocument({
      name: '定制版', content_text: '张三\n项目经历\n<script>alert(1)</script>',
      selected_template_id: 'product', target_company: '示例科技', target_position: '产品经理',
    })
    expect(html).toContain('@page{size:A4')
    expect(html).toContain('示例科技 · 产品经理')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).not.toContain('<script>alert(1)</script>')
  })
})
