// One drawing per purpose, for containers without an icon of their own.
export const GLYPHS = {
  media: 'M8 5l11 7-11 7z',
  download: 'M12 4v11M7 11l5 5 5-5M5 20h14',
  cloud: 'M7 18h10a4 4 0 0 0 0-8 6 6 0 0 0-11-1 4.5 4.5 0 0 0 1 9z',
  home: 'M4 11l8-7 8 7v9h-6v-6h-4v6H4z',
  network: 'M9 15l6-6M8 9l-2 2a4 4 0 0 0 6 6l1-1M16 15l2-2a4 4 0 0 0-6-6l-1 1',
  ai: 'M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2zM19 16v4M17 18h4',
  tools: 'M5 19L15 9M14 4a4 4 0 0 0 5 6l1 1-3 3-9-9 3-3z',
  monitor: 'M3 12h4l3-7 4 14 3-7h4',
  database: 'M5 6c0-2 14-2 14 0v12c0 2-14 2-14 0zM5 6c0 2 14 2 14 0M5 12c0 2 14 2 14 0',
  container: 'M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8',
  site: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18',
}

// Black or white, whichever reads better on the colour.
export function readableOn(color) {
  const match = /^#([0-9a-f]{6})$/i.exec(String(color || ''))
  if (!match) return '#ffffff'
  const [r, g, b] = [0, 2, 4].map((at) => {
    const value = parseInt(match[1].slice(at, at + 2), 16) / 255
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.42 ? '#16222b' : '#ffffff'
}
