import assert from 'node:assert/strict'
import { test } from 'node:test'
import { animates, cleanUrl, defaultScope, effectiveWallpaper, mixHex, normalizeScope, normalizeTheme, paletteColors, parseColor, wallpaperUrl } from '../src/lib/wallpaperModel.js'

test('normalising matches the server rules', () => {
  const theme = normalizeTheme({ dashboard: { accent: '#ABCDEF', blur: 99, opacity: 5, wallpaper: { kind: 'stars', asset: 'wp_aaaaaaaaaaaaaaaaaaaa', palette: 'nope', dim: -4, blur: '12', mobile: 'animate' } },
    admin: { accent: 'red', blur: true, wallpaper: { kind: 'image' } } })
  assert.deepEqual(Object.keys(theme), ['dashboard', 'admin'])
  assert.equal(theme.dashboard.accent, '#abcdef')
  assert.deepEqual([theme.dashboard.blur, theme.dashboard.opacity], [40, 30])
  assert.deepEqual(theme.dashboard.wallpaper, { kind: 'stars', scene: 'hills', asset: null, palette: 'aurora', dim: 0, blur: 12, mobile: 'animate', url: null, phone: 'same', phone_asset: null, phone_url: null })
  assert.equal(theme.admin.accent, null)
  assert.equal(theme.admin.blur, null)
  assert.equal(theme.admin.wallpaper.kind, 'scene')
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

test('motion is off for still wallpapers, reduced motion and phones by default', () => {
  const stars = { kind: 'stars', mobile: 'static' }
  assert.equal(animates({ wallpaper: stars }), true)
  assert.equal(animates({ wallpaper: stars, reducedMotion: true }), false)
  assert.equal(animates({ wallpaper: stars, mobile: true }), false)
  assert.equal(animates({ wallpaper: { ...stars, mobile: 'animate' }, mobile: true }), true)
  assert.equal(animates({ wallpaper: { kind: 'image', mobile: 'animate' } }), false)
  assert.equal(animates({ wallpaper: { kind: 'scene', mobile: 'static' }, mobile: true }), true, 'the drawn landscapes move on phones too')
  assert.equal(animates({ wallpaper: { kind: 'scene' }, reducedMotion: true }), false)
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
  assert.equal(normalizeScope({ wallpaper: { kind: 'url', url: 'nope' } }).wallpaper.kind, 'scene')
  assert.equal(normalizeScope({ wallpaper: { phone: 'url', phone_url: 'nope' } }).wallpaper.phone, 'same')
  assert.equal(normalizeScope({ icon_shape: 'star' }).icon_shape, 'rounded')
  assert.deepEqual(effectiveWallpaper(scope.wallpaper, false), scope.wallpaper)
  assert.equal(effectiveWallpaper(scope.wallpaper, true).kind, 'image')
  assert.equal(effectiveWallpaper(scope.wallpaper, true).asset, 'wp_bbbbbbbbbbbbbbbbbbbb')
})

test('an unknown landscape falls back to the first', () => {
  assert.equal(normalizeScope({ wallpaper: { kind: 'scene', scene: 'night' } }).wallpaper.scene, 'night')
  assert.equal(normalizeScope({ wallpaper: { kind: 'none' } }).wallpaper.kind, 'scene', 'the old "none" becomes the landscape')
  assert.equal(normalizeScope({ wallpaper: { scene: 'moon' } }).wallpaper.scene, 'hills')
})
