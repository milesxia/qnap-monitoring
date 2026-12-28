// Pure maths for the sliding charts.

// A smooth line through the points that never overshoots them (monotone cubic).
// `points` is [[x, y], ...]; nulls in `y` split the line.
export function smoothPath(points) {
  let path = ''
  let run = []
  const flush = () => {
    if (run.length === 1) path += `M${run[0][0]} ${fix(run[0][1])}h0.01`
    else if (run.length > 1) path += segment(run)
    run = []
  }
  for (const point of points) {
    if (point[1] === null || point[1] === undefined) flush()
    else run.push(point)
  }
  flush()
  return path
}

const fix = (value) => Math.round(value * 100) / 100

function segment(points) {
  const n = points.length
  const slope = []
  for (let i = 0; i < n - 1; i += 1) slope.push((points[i + 1][1] - points[i][1]) / (points[i + 1][0] - points[i][0]))
  const tangent = points.map((_, i) => {
    if (i === 0) return slope[0]
    if (i === n - 1) return slope[n - 2]
    return slope[i - 1] * slope[i] <= 0 ? 0 : (2 * slope[i - 1] * slope[i]) / (slope[i - 1] + slope[i])
  })
  let path = `M${fix(points[0][0])} ${fix(points[0][1])}`
  for (let i = 0; i < n - 1; i += 1) {
    const step = (points[i + 1][0] - points[i][0]) / 3
    path += `C${fix(points[i][0] + step)} ${fix(points[i][1] + tangent[i] * step)} ${fix(points[i + 1][0] - step)} ${fix(points[i + 1][1] - tangent[i + 1] * step)} ${fix(points[i + 1][0])} ${fix(points[i + 1][1])}`
  }
  return path
}

// The top of a chart whose values have no natural maximum: a round number
// a little above the highest one, never below `floor`.
export function niceMax(values, floor = 1) {
  const highest = Math.max(floor, ...values.filter((value) => typeof value === 'number' && Number.isFinite(value)))
  const power = 10 ** Math.floor(Math.log10(highest))
  const step = [1, 1.5, 2, 3, 4, 5, 6, 8, 10].find((item) => item * power >= highest * 1.08) || 15
  return step * power
}

// The same for bytes per second, round in the unit it is shown in (60 MB/s, not 57.2).
export function niceRateMax(values, floor = 204800) {
  const highest = Math.max(floor, ...values.filter((value) => typeof value === 'number' && Number.isFinite(value)))
  let unit = 1
  while (highest / unit >= 1000) unit *= 1024
  return niceMax([highest / unit], 0.001) * unit
}

// Fixed length, newest last; missing history on the left is null.
export function windowOf(values, length) {
  const tail = values.slice(-length)
  return [...Array(Math.max(0, length - tail.length)).fill(null), ...tail]
}
