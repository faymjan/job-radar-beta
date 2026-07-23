export const splitProfileList = (value: string) => value
  .split(/[,，;；\n]/)
  .map(item => item.trim())
  .filter(Boolean)

export const splitProfileLines = (value: string) => value
  .split('\n')
  .map(item => item.trim())
  .filter(Boolean)

export const parseProfileLanguages = (value: string): Record<string, string> => Object.fromEntries(
  splitProfileLines(value)
    .map((line): [string, string] => {
      const [name, ...rest] = line.split(/[:：]/)
      return [name.trim(), (rest.join('：') || '待补充').trim()]
    })
    .filter(([name]) => Boolean(name)),
)
