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
ADMIN = ["/admin", "/admin/docker", "/admin/nodes", "/admin/compose", "/admin/navigation", "/admin/integrations",
         "/admin/schedules", "/admin/images", "/admin/networks", "/admin/mounts", "/admin/proxy", "/admin/docker-settings", "/admin/notifications", "/admin/security", "/admin/users", "/admin/system", "/admin/logs", "/admin/home-settings"]

MEASURE = """() => {
  const vw = document.documentElement.clientWidth
  // A home-page pane scrolls vertically; what sticks out of it still counts.
  const scrolls = (el) => { for (let a = el.parentElement; a; a = a.parentElement) { if (a.classList.contains('home-pane')) return false; const o = getComputedStyle(a).overflowX; if (o === 'auto' || o === 'scroll') return true } return false }
  const found = []
  const selector = 'button, [role=tab], a.admin-nav-link, .admin-button, .top-nav-button, label, .tone-label, .chip, th, .te-label, h1, h2, h3, .panel-title span'
  for (const el of document.querySelectorAll(selector)) {
    if (el.closest('.sr-only, [hidden], .tile, .xterm')) continue
    const style = getComputedStyle(el)
    if (style.visibility === 'hidden' || (!el.offsetParent && style.position !== 'fixed')) continue
    const r = el.getBoundingClientRect()
    if (r.width < 2 || r.height < 2) continue
    const text = (el.innerText || '').trim().replace(/\\s+/g, ' ')
    if (!text) continue
    const clipped = el.scrollWidth > el.clientWidth + 1
    const pane = el.closest('.home-pane')
    const box = pane ? pane.getBoundingClientRect() : { left: 0, right: vw }
    const outside = !scrolls(el) && (r.right > box.right + 1 || r.left < box.left - 1)
    if (clipped || outside) found.push(`${clipped ? 'clipped' : 'outside'} <${el.tagName.toLowerCase()} .${String(el.className).split(' ')[0]}> ${text.slice(0, 50)}`)
  }
  const widePane = [...document.querySelectorAll('.home-pane')].some(pane => pane.scrollWidth > pane.clientWidth + 1)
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
            page.locator("form.login-card button[type=submit]").click()
            page.wait_for_timeout(2000)
            if not state["changed"]:
                # A fresh install forces a password change before anything else.
                measure("forced password change")
                new_password = PASSWORD + "-changed"
                page.evaluate("""async ([old, fresh]) => fetch('/api/auth/change-password', {method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({current_password: old, new_password: fresh})})""", [state["password"], new_password])
                state.update(password=new_password, changed=True)
            for name in ("home", "history"):
                page.evaluate(f"localStorage.setItem('qm.dashboard.page', '{name}')")
                measure(name, "/", 2500)
            page.evaluate("localStorage.setItem('qm.dashboard.page', 'home')")
            if width > height:
                # The home page split ratios (the default 5:5 was measured above).
                for split in ("40", "60"):
                    page.evaluate("""async (split) => { localStorage.clear(); localStorage.setItem('qm.lang', '%s');
                        await fetch('/api/auth/appearance', {method: 'PUT', headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({preferences: {homeSplit: split}})}) }""" % LANG, split)
                    measure(f"home {split}%", "/", 2500)
                page.evaluate("""async () => fetch('/api/auth/appearance', {method: 'PUT', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({preferences: {homeSplit: '50'}})})""")
            page.goto(BASE + "/", wait_until="networkidle")
            page.wait_for_timeout(1500)
            settings = page.locator(".settings-button:visible, .mobile-bottom-nav button:visible").last
            if settings.count():
                settings.click()
                measure("settings")
                tabs = page.locator(".home-settings-drawer .settings-tabs button")
                for index in range(tabs.count()):
                    tabs.nth(index).click()
                    measure(f"settings tab {index + 1}", wait=900)
                # Top/bottom layout, swapped.
                page.evaluate("""async () => fetch('/api/auth/appearance', {method: 'PUT', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({preferences: {homeSplit: '40', homeDirection: 'column', homeSwap: true}})})""")
                measure("home top/bottom swapped", "/", 2500)
                page.evaluate("""async () => fetch('/api/auth/appearance', {method: 'PUT', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({preferences: {homeSplit: '50', homeDirection: 'row', homeSwap: false}})})""")
            for route in ADMIN:
                measure(route, route)
            page.goto(BASE + "/admin/navigation", wait_until="networkidle")
            page.wait_for_timeout(1000)
            buttons = page.locator(".page-strip .admin-button")
            if buttons.count() >= 3:
                buttons.nth(2).click()
                measure("import drawer", wait=800)
                page.locator(".import-drawer header .admin-button").click()
            page.locator(".admin-account button[aria-expanded]").click()
            measure("appearance drawer", wait=1200)
            context.close()
        browser.close()
    print("pages wider than the screen:", ", ".join(wide_pages) or "none")
    print(f"controls that do not fit: {len(report)}")
    for item, where in sorted(report.items()):
        print(f"  {item}  [{', '.join(sorted(where)[:4])}{' …' if len(where) > 4 else ''}]")


if __name__ == "__main__":
    main()
