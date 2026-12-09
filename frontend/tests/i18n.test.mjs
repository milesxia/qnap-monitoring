import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compileCatalogue, localize, translate, useLanguageForTests } from '../src/i18n/index.js'

const read = (name) => JSON.parse(readFileSync(new URL(`../src/i18n/${name}`, import.meta.url), 'utf8'))

test('exact strings, patterns, reordered and nested placeholders', () => {
  compileCatalogue([
    { id: 'a', zh: '保存' }, { id: 'b', zh: '{0} 个服务' }, { id: 'c', zh: '{0} 上的 {1}' }, { id: 'd', zh: '状态：{0}' },
    { id: 'e', zh: '在线' }, { id: 'f', zh: '出错了。' }, { id: 'g', zh: '请重试。' },
  ], { a: 'Save', b: '{0} services', c: '{1} on {0}', d: 'Status: {0}', e: 'Online', f: 'Something went wrong.', g: 'Please retry.' })
  useLanguageForTests('en')
  assert.equal(translate('保存'), 'Save')
  assert.equal(translate('  保存\n '), '  Save\n ', 'surrounding whitespace is kept')
  assert.equal(translate('12 个服务'), '12 services')
  assert.equal(translate('iPhone 上的 Safari'), 'Safari on iPhone')
  assert.equal(translate('状态：在线'), 'Status: Online', 'Chinese values are translated too')
  assert.equal(translate('出错了。请重试。'), 'Something went wrong. Please retry.', 'joined sentences')
  assert.equal(translate('出错了。不认识。'), '出错了。不认识。', 'partial sentence matches are left alone')
  assert.equal(translate('没见过的文字'), '没见过的文字')
  assert.equal(translate('Plain English'), 'Plain English')
  const option = { legend: { data: ['保存'] }, series: [{ name: '保存', data: [[1, 2], [3, 4]] }] }
  const localized = localize(option)
  assert.deepEqual(localized.legend.data, ['Save'])
  assert.equal(localized.series[0].name, 'Save')
  assert.equal(localized.series[0].data, option.series[0].data, 'numeric series data is not copied')
  useLanguageForTests('zh')
  assert.equal(translate('保存'), '保存', 'Chinese interface leaves text alone')
})

test('the shipped catalogue translates real interface text', () => {
  compileCatalogue(read('source.json'), read('en.json'))
  useLanguageForTests('en')
  assert.equal(translate('服务桌面'), 'Service desktop')
  assert.equal(translate('12 个服务'), '12 services')
  assert.equal(translate('5 分钟前'), '5 min ago')
  assert.equal(translate('Chrome 上的 Windows'.replace('Chrome 上的 Windows', 'Windows 上的 Chrome')), 'Chrome on Windows')
  assert.match(translate('这个 JSON 文件不是已知的导航配置格式。支持的来源：Sun-Panel 配置 JSON、Docker-Panel 备份、Homepage 的 services.yaml / bookmarks.yaml、Dashy 的 conf.yml、Homarr 旧版导出 JSON、Heimdall 导出 JSON 或 app.sqlite、Flame 的 db.sqlite，以及 QNAP Monitoring 自己导出的导航 JSON。'), /^This JSON file is not a known navigation configuration format\. Supported sources:/)
  useLanguageForTests('zh')
})

test('generic patterns cannot mangle sentences; joined parts and labels translate', () => {
  compileCatalogue(read('source.json'), read('en.json'))
  useLanguageForTests('en')
  assert.equal(translate('0 张卡片，0 个分组。'), '0 cards, 0 groups.', 'empty placeholder at the end')
  assert.equal(translate('10 个模块中 5 个正常，1 个需要注意，4 个未配置或无权查看。'), '5 of 10 modules OK, 1 need attention, 4 not configured or not permitted.')
  assert.equal(translate('GPU / AI 无可绘制指标'), 'GPU / AI No plottable metrics')
  assert.equal(translate('删除卡片 客厅电视？'), 'Delete card 客厅电视?', 'user data inside a specific pattern is kept')
  assert.equal(translate('3 个苹果'), '3 个苹果', 'unknown text is never half translated')
  useLanguageForTests('zh')
})
