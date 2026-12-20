import assert from 'node:assert/strict'
import { test } from 'node:test'
import { animates, cleanUrl, defaultScope, effectiveWallpaper, mixHex, normalizeScope, normalizeTheme, paletteColors, parseColor, themeVariables, wallpaperUrl } from '../src/theme/theme.js'

test('normalising matches the server rules', () => {
  const theme = normalizeTheme({ dashboard: { accent: '#ABCDEF', blur: 99, opacity: 5, wallpaper: { kind: 'stars', asset: 'wp_aaaaaaaaaaaaaaaaaaaa', palette: 'nope', dim: -4, blur: '12', mobile: 'animate' } },
    admin: { accent: 'red', blur: true, wallpaper: { kind: 'image' } } })
  assert.deepEqual(Object.keys(theme), ['dashboard', 'admin'])
  assert.equal(theme.dashboard.accent, '#abcdef')
  assert.deepEqual([theme.dashboard.blur, theme.dashboard.opacity], [40, 30])
  assert.deepEqual(theme.dashboard.wallpaper, { kind: 'stars', asset: null, palette: 'aurora', dim: 0, blur: 12, mobile: 'animate', url: null, phone: 'same', phone_asset: null, phone_url: null })
  assert.equal(theme.admin.accent, null)
  assert.equal(theme.admin.blur, null)
  assert.equal(theme.admin.wallpaper.kind, 'none')
  assert.deepEqual(normalizeTheme(null).dashboard, defaultScope())
})

test('colours parse in every syntax the skins use', () => {
  assert.deepEqual(parseColor('#08111f'), { r: 8, g: 17, b: 31, a: 1 })
  assert.deepEqual(parseColor('#fff'), { r: 255, g: 255, b: 255, a: 1 })
  assert.deepEqual(parseColor('rgba(10,20,35,.82)'), { r: 10, g: 20, b: 35, a: 0.82 })
  assert.deepEqual(parseColor('rgb(10 20 35 / 50%)'), { r: 10, g: 20, b: 35, a: 0.5 })
  assert.equal(parseColor('color-mix(in srgb, red, blue)'), null)
  assert.equal(mixHex('#000000', '#ffffff', 0.5), '#808080')
})

test('opacity rescales the skin surfaces and keeps their hue', () => {
  const vars = themeVariables({ accent: '#16a34a', blur: 0, opacity: 60 }, { surface: 'rgba(10,20,35,.82)', surfaceStrong: '#081120', sidebar: 'nonsense' })
  assert.equal(vars['--skin-accent'], '#16a34a')
  assert.match(vars['--skin-accent-hover'], /^#[0-9a-f]{6}$/)
  assert.equal(vars['--skin-blur'], '0px')
  assert.equal(vars['--skin-surface'], 'rgba(10,20,35,0.6)')
  assert.equal(vars['--skin-surface-strong'], 'rgba(8,17,32,0.68)')
  assert.equal('--skin-sidebar' in vars, false)
  assert.deepEqual(themeVariables(defaultScope(), {}), {}, 'nothing overridden by default')
})

test('motion is off for still wallpapers, reduced motion and phones by default', () => {
  const stars = { kind: 'stars', mobile: 'static' }
  assert.equal(animates({ wallpaper: stars }), true)
  assert.equal(animates({ wallpaper: stars, reducedMotion: true }), false)
  assert.equal(animates({ wallpaper: stars, mobile: true }), false)
  assert.equal(animates({ wallpaper: { ...stars, mobile: 'animate' }, mobile: true }), true)
  assert.equal(animates({ wallpaper: { kind: 'image', mobile: 'animate' } }), false)
})

test('palettes and wallpaper addresses', () => {
  assert.equal(paletteColors('ocean', '#2563eb')[0], '#0e7490')
  assert.equal(paletteColors('accent', '#16a34a')[0], '#16a34a')
  assert.equal(paletteColors('accent', 'bogus')[0], '#2563eb')
  assert.equal(wallpaperUrl('wp_abcdefghijklmnop12'), '/api/appearance/wallpapers/wp_abcdefghijklmnop12')
  assert.equal(wallpaperUrl('../../etc/passwd'), '')
})

test('address wallpapers, phone wallpapers, corners and icon shape', () => {
  assert.equal(cleanUrl('https://example.com/a.jpg'), 'https://example.com/a.jpg')
  for (const bad of ['javascript:alert(1)', 'https://example.com/a b.jpg', 'https://example.com/a".jpg', 'https://user:pw@example.com/a.jpg', 'ftp://example.com/a.jpg', '']) {
    assert.equal(cleanUrl(bad), null, bad)
  }
  const scope = normalizeScope({ card_radius: 40, icon_shape: 'circle', wallpaper: { kind: 'url', url: 'https://example.com/a.jpg', phone: 'image', phone_asset: 'wp_bbbbbbbbbbbbbbbbbbbb' } })
  assert.equal(scope.card_radius, 28)
  assert.equal(scope.icon_shape, 'circle')
  assert.equal(scope.wallpaper.kind, 'url')
  assert.equal(normalizeScope({ wallpaper: { kind: 'url', url: 'nope' } }).wallpaper.kind, 'none')
  assert.equal(normalizeScope({ wallpaper: { phone: 'url', phone_url: 'nope' } }).wallpaper.phone, 'same')
  assert.equal(normalizeScope({ icon_shape: 'star' }).icon_shape, 'rounded')
  assert.deepEqual(effectiveWallpaper(scope.wallpaper, false), scope.wallpaper)
  assert.equal(effectiveWallpaper(scope.wallpaper, true).kind, 'image')
  assert.equal(effectiveWallpaper(scope.wallpaper, true).asset, 'wp_bbbbbbbbbbbbbbbbbbbb')
  assert.equal(themeVariables({ card_radius: 6 })['--skin-radius'], '6px')
  assert.equal(themeVariables({ card_radius: null })['--skin-radius'], undefined)
})
