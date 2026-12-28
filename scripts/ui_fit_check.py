#!/usr/bin/env python3
"""Developer check: find buttons, tabs, labels and menu items whose text does
not fit, at several screen widths, in the English (or Chinese) interface.

Reports text overflowing its own box, controls sticking out past the screen,
and pages wider than the screen. Run the app with a fresh data folder and a
known initial password, then:
    QM_URL=http://127.0.0.1:3999 QM_PASSWORD=<initial> QM_LANG=en \\
    python3 scripts/ui_fit_check.py
Needs `pip install playwright` and a Chrome or Chromium binary (QM_CHROME).
"""
from __future__ import annotations

import os
from collections import defaultdict

from playwright.sync_api import sync_playwright

BASE = os.environ.get("QM_URL", "http://127.0.0.1:3999")
USER = os.environ.get("QM_USER", "qnap")
PASSWORD = os.environ.get("QM_PASSWORD", "smoke-pass-12345")
LANG = os.environ.get("QM_LANG", "en")
CHROME = os.environ.get("QM_CHROME", "/usr/bin/google-chrome")
VIEWPORTS = [(1440, 900), (1100, 800), (820, 1180), (390, 844)]
PAGES = ["/monitor", "/monitor?range=1h", "/containers", "/containers/compose", "/containers/images", "/containers/networks", "/containers/schedules", "/nodes",
         "/settings/appearance", "/settings/home", "/settings/cards", "/settings/auto-cards", "/settings/history", "/settings/updates", "/settings/proxy", "/settings/mounts",
         "/settings/integrations", "/settings/notifications", "/settings/users", "/settings/security", "/settings/system", "/settings/status", "/settings/logs", "/account"]
DESIGNS = ("glass", "blocks", "type", "dots", "grid", "keys")

MEASURE = """() => {
  const vw = document.documentElement.clientWidth
  // A home-page pane scrolls vertically; what sticks out of it still counts.
  const scrolls = (el) => { for (let a = el.parentElement; a; a = a.parentElement) { if (a.classList.contains('pane')) return false; const o = getComputedStyle(a).overflowX; if (o === 'auto' || o === 'scroll') return true } return false }
  const found = []
  const selector = 'button, [role=tab], a.admin-button, .mainnav a, .page-tabs a, .settings-nav a, label, .tone-label, .chip, th, .te-label, h1, h2, h3, .panel-title span'
  for (const el of document.querySelectorAll(selector)) {
    if (el.closest('.sr-only, [hidden], .xterm, option')) continue
    const style = getComputedStyle(el)
    if (style.visibility === 'hidden' || (!el.offsetParent && style.position !== 'fixed')) continue
    const r = el.getBoundingClientRect()
    if (r.width < 2 || r.height < 2) continue
    const text = (el.innerText || '').trim().replace(/\\s+/g, ' ')
    if (!text) continue
    const clipped = el.scrollWidth > el.clientWidth + 1
    const pane = el.closest('.pane')
    const box = pane ? pane.getBoundingClientRect() : { left: 0, right: vw }
    const outside = !scrolls(el) && (r.right > box.right + 1 || r.left < box.left - 1)
    if (clipped || outside) found.push(`${clipped ? 'clipped' : 'outside'} <${el.tagName.toLowerCase()} .${String(el.className).split(' ')[0]}> ${text.slice(0, 50)}`)
  }
  const widePane = [...document.querySelectorAll('.pane')].some(pane => pane.scrollWidth > pane.clientWidth + 1)
  return { wide: document.documentElement.scrollWidth > vw + 1 || widePane, found }
}"""


def main() -> None:
    report = defaultdict(set)
    wide_pages = []
    state = {"password": PASSWORD, "changed": False}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        for width, height in VIEWPORTS:
            context = browser.new_context(viewport={"width": width, "height": height}, locale="en-US" if LANG == "en" else "zh-CN")
            context.add_init_script(f"try {{ localStorage.setItem('qm.lang', '{LANG}') }} catch (e) {{}}")
            page = context.new_page()

            def measure(name, url=None, wait=1500):
                if url:
                    page.goto(BASE + url, wait_until="networkidle")
                page.wait_for_timeout(wait)
                result = page.evaluate(MEASURE)
                if result["wide"]:
                    wide_pages.append(f"{width}px {name}")
                for item in result["found"]:
                    report[item].add(f"{width}:{name}")

            page.goto(BASE + "/", wait_until="networkidle")
            measure("login")
            page.fill("input[autocomplete=username]", USER)
            page.fill("input[type=password]", state["password"])
            page.locator("form button[type=submit]").click()
            page.wait_for_timeout(2000)
            if not state["changed"]:
                # A fresh install forces a password change before anything else.
                measure("forced password change")
                new_password = PASSWORD + "-changed"
                page.evaluate("""async ([old, fresh]) => fetch('/api/auth/change-password', {method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({current_password: old, new_password: fresh})})""", [state["password"], new_password])
                state.update(password=new_password, changed=True)

            def look(**preferences):
                page.evaluate("""async (preferences) => { localStorage.removeItem('qm.appearance')
                    await fetch('/api/auth/appearance', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({preferences})}) }""", preferences)

            for design in DESIGNS:
                look(design=design)
                measure(f"home {design}", "/", 2500)
                measure(f"appearance {design}", "/settings/appearance")
                if width > height:
                    look(design=design, homeSplit=26)
                    measure(f"home {design} 26%", "/", 2500)
                    look(design=design, homeSplit=50, tileSize="s")
                    measure(f"home {design} 50% small", "/", 2500)
                    look(design=design, homeDirection="column", homeSwap=True)
                    measure(f"home {design} stacked", "/", 2500)
            look(design="glass")
            for route in PAGES:
                measure(route, route)
            page.goto(BASE + "/settings/cards", wait_until="networkidle")
            page.wait_for_timeout(1000)
            buttons = page.locator(".page-strip .admin-button")
            if buttons.count() >= 3:
                buttons.nth(2).click()
                measure("import drawer", wait=800)
            context.close()
        browser.close()
    print("pages wider than the screen:", ", ".join(wide_pages) or "none")
    print(f"controls that do not fit: {len(report)}")
    for item, where in sorted(report.items()):
        print(f"  {item}  [{', '.join(sorted(where)[:4])}{' …' if len(where) > 4 else ''}]")


if __name__ == "__main__":
    main()
