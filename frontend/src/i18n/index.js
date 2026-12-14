// Interface language. Chinese is the source language of every component;
// the English interface translates what is on screen with the catalogue that
// scripts/i18n_extract.py builds (source.json) and its translations (en.json).
// With Chinese selected, nothing here touches the page.

const KEY = 'qm.lang'
const CJK = /[㐀-鿿]/
const ATTRS = ['placeholder', 'title', 'aria-label', 'alt', 'label']
const SKIP = new Set(['SCRIPT', 'STYLE', 'TEXTAREA', 'CODE', 'PRE', 'NOSCRIPT'])

let language = 'zh'
let exact = new Map()
let patterns = []
let observer = null

export function preferredLanguage() {
  try {
    const saved = window.localStorage.getItem(KEY)
    if (saved === 'zh' || saved === 'en') return saved
  } catch {
    // Storage can be unavailable; fall back to the browser language.
  }
  const browser = (navigator.languages && navigator.languages[0]) || navigator.language || 'zh'
  return /^zh\b/i.test(browser) ? 'zh' : 'en'
}

export function currentLanguage() {
  return language
}

export function uiLocale() {
  return language === 'en' ? 'en-US' : 'zh-CN'
}

// Switching reloads the page, so every view starts from its source text.
export function setLanguage(next) {
  try {
    window.localStorage.setItem(KEY, next)
  } catch {
    return
  }
  window.location.reload()
}

function escapeRegex(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

export function compileCatalogue(source, english) {
  exact = new Map()
  patterns = []
  for (const { id, zh } of source) {
    const en = english[id]
    if (!en) continue
    if (!/\{\d+\}/.test(zh)) {
      exact.set(zh, en)
      continue
    }
    const pieces = zh.split(/\{\d+\}/)
    const anchor = pieces.reduce((longest, piece) => (piece.length > longest.length ? piece : longest), '')
    const cjk = (pieces.join('').match(/[\u3400-\u9fff]/g) || []).length
    // "{0} 个{1}" would match almost any sentence: too generic to be safe.
    if (cjk < 2 && !pieces[0] && !pieces[pieces.length - 1]) continue
    patterns.push({ re: new RegExp('^' + pieces.map(escapeRegex).join('(.*?)') + '$'), en, anchor, weight: pieces.join('').length, cjk })
  }
  // The most specific pattern wins.
  patterns.sort((a, b) => b.weight - a.weight)
}

function lookup(core) {
  const hit = exact.get(core)
  if (hit !== undefined) return hit
  for (const pattern of patterns) {
    if (pattern.anchor && !core.includes(pattern.anchor)) continue
    const match = pattern.re.exec(core)
    if (!match) continue
    const values = match.slice(1).map((value) => {
      if (!CJK.test(value)) return value
      const translated = lookup(value)
      // Untranslatable Chinese inside a short pattern means the pattern
      // matched the wrong thing; a specific one may carry user data (names).
      return translated ?? (pattern.cjk >= 4 ? value : null)
    })
    if (values.every((value) => value !== null)) {
      return pattern.en.replace(/\{(\d+)\}/g, (_, index) => values[Number(index)] ?? '')
    }
  }
  return null
}

const PUNCTUATION = { '。': '.', '！': '!', '？': '?', '，': ',', '；': ';' }

// Text that is not catalogued as a whole is often several catalogued parts
// joined: sentences (an error plus advice), clauses, or a label and a status.
// Every Chinese part must translate, or the text is left as it is.
function lookupParts(core, splitter, joiner) {
  // No lookbehind: older Safari (wall tablets) cannot parse it.
  const parts = (core.match(splitter) || []).map((part) => part.trim()).filter(Boolean)
  if (parts.length < 2) return null
  const translated = parts.map((part) => {
    const mark = PUNCTUATION[part.slice(-1)]
    const body = mark ? part.slice(0, -1).trim() : part
    if (!CJK.test(body)) return body + (mark || '')
    const result = lookup(body + (mark && mark !== ',' && mark !== ';' ? part.slice(-1) : '')) ?? lookup(body)
    if (result === null) return null
    return /[.!?]$/.test(result) || !mark ? result : result + mark
  })
  return translated.every((part) => part !== null) ? translated.join(joiner) : null
}

function lookupSentences(core) {
  return lookupParts(core, /[^。！？]+[。！？]?/g, ' ')
    ?? lookupParts(core, /[^。！？，；]+[。！？，；]?/g, ' ')
    ?? lookupParts(core, /\S+/g, ' ')
}

// Translates one piece of interface text; unknown text is returned unchanged.
export function translate(text) {
  if (language !== 'en' || typeof text !== 'string' || !CJK.test(text)) return text
  const core = text.replace(/\s+/g, ' ').trim()
  const result = lookup(core) ?? lookupSentences(core)
  if (result === null) return text
  return text.match(/^\s*/)[0] + result + text.match(/\s*$/)[0]
}

// Deep copy with every string translated: chart options, whose text is drawn
// on a canvas the page translation cannot see.
export function localize(value) {
  if (language !== 'en') return value
  if (typeof value === 'string') return translate(value)
  if (Array.isArray(value)) {
    // Series data (numbers or [time, value] pairs) carries no text.
    const first = value[0]
    if (value.length && typeof first !== 'string' && !(first && typeof first === 'object' && !Array.isArray(first))) return value
    return value.map(localize)
  }
  if (value && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, localize(item)]))
  }
  return value
}

function blocked(element) {
  return SKIP.has(element.tagName) || element.getAttribute('translate') === 'no' || element.classList.contains('xterm')
}

// A text box's content is the user's, but its placeholder and title are ours.
function labelsOnly(element) {
  return element.tagName === 'TEXTAREA' && element.getAttribute('translate') !== 'no' && !(element.parentElement && insideBlocked(element.parentElement))
}

function insideBlocked(node) {
  for (let element = node.nodeType === 1 ? node : node.parentElement; element; element = element.parentElement) {
    if (blocked(element)) return true
  }
  return false
}

function translateTextNode(node) {
  const value = node.nodeValue
  if (!value || !CJK.test(value)) return
  const next = translate(value)
  if (next !== value) node.nodeValue = next
}

function translateAttributes(element) {
  for (const name of ATTRS) {
    const value = element.getAttribute(name)
    if (value && CJK.test(value)) {
      const next = translate(value)
      if (next !== value) element.setAttribute(name, next)
    }
  }
}

function translateTree(root) {
  if (root.nodeType === 3) {
    translateTextNode(root)
    return
  }
  if (root.nodeType !== 1) return
  if (blocked(root)) {
    if (labelsOnly(root)) translateAttributes(root)
    return
  }
  translateAttributes(root)
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => {
      if (node.nodeType !== 1 || !blocked(node)) return NodeFilter.FILTER_ACCEPT
      if (node.tagName === 'TEXTAREA' && node.getAttribute('translate') !== 'no') translateAttributes(node)
      return NodeFilter.FILTER_REJECT
    },
  })
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeType === 3) translateTextNode(node)
    else translateAttributes(node)
  }
}

function onMutations(records) {
  for (const record of records) {
    if (record.type === 'attributes' && record.target.nodeType === 1 && labelsOnly(record.target)) {
      translateAttributes(record.target)
      continue
    }
    if (insideBlocked(record.target)) continue
    if (record.type === 'characterData') translateTextNode(record.target)
    else if (record.type === 'attributes') translateAttributes(record.target)
    else record.addedNodes.forEach(translateTree)
  }
}

function patchDialogs() {
  const nativeConfirm = window.confirm.bind(window)
  const nativeAlert = window.alert.bind(window)
  const nativePrompt = window.prompt.bind(window)
  window.confirm = (message) => nativeConfirm(translate(String(message ?? '')))
  window.alert = (message) => nativeAlert(translate(String(message ?? '')))
  window.prompt = (message, value) => nativePrompt(translate(String(message ?? '')), value)
}

// Loads the English catalogue when needed; call before mounting the app.
export async function prepareI18n() {
  language = preferredLanguage()
  document.documentElement.lang = language === 'en' ? 'en' : 'zh-CN'
  if (language !== 'en') return
  try {
    const [source, english] = await Promise.all([import('./source.json'), import('./en.json')])
    compileCatalogue(source.default, english.default)
    patchDialogs()
  } catch {
    language = 'zh'
    document.documentElement.lang = 'zh-CN'
  }
}

// Translates the page as it renders; text that appears later is translated
// before the browser paints it.
export function startTranslating() {
  if (language !== 'en' || observer) return
  translateTree(document.documentElement)
  observer = new MutationObserver(onMutations)
  observer.observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS })
}

// Charts draw text on a canvas: translate each option as it is set.
export function localizeChart(chart) {
  if (language !== 'en' || !chart || chart.__qmLocalized) return chart
  const setOption = chart.setOption.bind(chart)
  chart.setOption = (option, ...rest) => setOption(localize(option), ...rest)
  chart.__qmLocalized = true
  return chart
}

// For tests: switch language without a page.
export function useLanguageForTests(next) {
  language = next
}
