import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { DASHBOARD_TEMPLATES, LAYOUT_TEMPLATES, OVERVIEW_VISUAL_OPTIONS, CHART_VISUAL_OPTIONS, thumbStyle } from '../src/dashboardTemplates.js'
import { DESKTOP_TEMPLATES } from '../src/desktop/layout.js'

const dashboardCss = readFileSync(new URL('../src/dashboardLayouts.css', import.meta.url), 'utf8')
const desktopCss = readFileSync(new URL('../src/desktop/desktopTemplates.css', import.meta.url), 'utf8')

test('ten D templates, layout only, with valid component forms', () => {
  assert.deepEqual(LAYOUT_TEMPLATES.map((t) => t.code), ['D01', 'D02', 'D03', 'D04', 'D05', 'D06', 'D07', 'D08', 'D09', 'D10'])
  const visuals = new Set(OVERVIEW_VISUAL_OPTIONS.map((o) => o.id))
  const charts = new Set(CHART_VISUAL_OPTIONS.map((o) => o.id))
  for (const template of LAYOUT_TEMPLATES) {
    assert.equal('skin' in template, false, `${template.code} must not change the skin`)
    assert.ok(['compact', 'standard', 'spacious'].includes(template.density), template.code)
    assert.ok(['auto', 'wide', 'focus'].includes(template.layout), template.code)
    assert.ok(Object.values(template.visuals).every((v) => visuals.has(v)), template.code)
    assert.ok(Object.values(template.charts).every((v) => charts.has(v)), template.code)
    assert.equal(template.thumb.length, 6, template.code)
    for (const spec of template.thumb) assert.ok(spec === '-' || /^\d\/\d\|\d(\/\d)?$/.test(spec), `${template.code} ${spec}`)
  }
  assert.equal(new Set(DASHBOARD_TEMPLATES.map((t) => t.id)).size, DASHBOARD_TEMPLATES.length, 'ids stay unique')
  assert.deepEqual(thumbStyle('1/7|2'), { gridColumn: '1 / 7', gridRow: '2' })
})

test('every D template that rearranges has rules, and D01 keeps the natural order', () => {
  for (const template of LAYOUT_TEMPLATES.slice(1)) assert.ok(dashboardCss.includes(`"${template.id}"`), template.id)
  assert.equal(dashboardCss.includes('"d01-classic-stack"'), false)
  assert.match(dashboardCss, /@container qm-monitor \(min-width: 1000px\)/)
})

test('every S template beyond the default has its own styles', () => {
  for (const template of DESKTOP_TEMPLATES.slice(1)) assert.ok(desktopCss.includes(`[data-template="${template.id}"]`), template.id)
  assert.equal(/(^|[^-])color:\s*#|background:\s*#/.test(desktopCss), false, 'colours come from the skin tokens')
})
