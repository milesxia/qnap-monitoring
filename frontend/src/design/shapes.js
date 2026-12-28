// Shapes drawn by more than one design.
export function scallop(cx, cy, radius, depth, waves, steps = 120) {
  let path = ''
  for (let index = 0; index < steps; index += 1) {
    const angle = (Math.PI * 2 * index) / steps
    const r = radius + depth * Math.cos(waves * angle)
    path += `${index ? 'L' : 'M'}${(cx + r * Math.cos(angle)).toFixed(1)} ${(cy + r * Math.sin(angle)).toFixed(1)}`
  }
  return `${path}Z`
}

export const FAN = 'M12 12C10 8 11 4 14 3c3 0 3 4-2 9zM12 12c4-2 8-1 9 2 0 3-4 3-9-2zM12 12c2 4 1 8-2 9-3 0-3-4 2-9zM12 12c-4 2-8 1-9-2 0-3 4-3 9 2z'

// Seconds for one turn of a drawn fan or reel: faster when the real one is.
export function turnSeconds(rpm) {
  if (!rpm) return 0
  return Math.max(0.6, Math.min(4, 1900 / rpm)).toFixed(2)
}
