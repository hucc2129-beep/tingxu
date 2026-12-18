type SpeakerColors = readonly [string, string, string]

const palette: SpeakerColors[] = [
  ['#edf5ef', '#cbded1', '#3b6c50'],
  ['#eef4fc', '#cad8ef', '#486b9c'],
  ['#f5f0fb', '#decef0', '#795b99'],
  ['#fcf2e8', '#ebd6be', '#956b3b'],
  ['#fcf0f3', '#eacdd7', '#965e74'],
  ['#edf7f6', '#c9e4df', '#3d7971'],
]

export function createSpeakerColors(segments: readonly { speaker?: string | null }[]) {
  const colors = new Map<string, SpeakerColors>()
  for (const segment of segments) {
    const speaker = segment.speaker?.trim()
    if (!speaker || colors.has(speaker)) continue
    const numbered = speaker.match(/^发言人\s*(\d+)$/)
    const index = numbered ? Math.max(0, Number(numbered[1]) - 1) : -1
    const nameHash = Array.from(speaker).reduce((hash, char) => (hash * 31 + char.codePointAt(0)!) >>> 0, 0)
    const hue = numbered ? (140 + index * 137.508) % 360 : nameHash * 137.508 % 360
    colors.set(speaker, palette[index] || [`hsl(${hue} 50% 96%)`, `hsl(${hue} 35% 83%)`, `hsl(${hue} 35% 32%)`])
  }
  return colors
}

export function speakerStyle(colors: Map<string, SpeakerColors>, speaker?: string | null) {
  const color = colors.get(speaker?.trim() || '')
  return color ? { '--speaker-bg': color[0], '--speaker-border': color[1], '--speaker-color': color[2] } : {}
}
