import { describe, expect, it } from 'vitest'
import { parseProfileLanguages, splitProfileLines, splitProfileList } from './model'

describe('profile form model', () => {
  it('normalizes mixed list separators and removes blank values', () => {
    expect(splitProfileList('AI产品，海外产品; 解决方案\n')).toEqual(['AI产品', '海外产品', '解决方案'])
  })

  it('keeps one experience per non-empty line', () => {
    expect(splitProfileLines('RAG 项目\n\n招聘信息结构化')).toEqual(['RAG 项目', '招聘信息结构化'])
  })

  it('parses language evidence without inventing a proficiency', () => {
    expect(parseProfileLanguages('英语：雅思6.0\n日语')).toEqual({ 英语: '雅思6.0', 日语: '待补充' })
  })
})
