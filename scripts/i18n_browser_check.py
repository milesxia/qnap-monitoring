#!/usr/bin/env python3
"""Developer check: walk the English interface in headless Chrome and list any
Chinese text still on screen, plus JavaScript errors.

Run the app with a fresh data folder and a known initial password, then:
    QM_URL=http://127.0.0.1:3999 QM_USER=qnap QM_PASSWORD=<initial> \
    QM_CHROME=/usr/bin/google-chrome python3 scripts/i18n_browser_check.py
Needs `pip install playwright` and a Chrome or Chromium binary.
"""
import os
import re
from playwright.sync_api import sync_playwright

BASE = os.environ.get("QM_URL", "http://127.0.0.1:3999")
USER = os.environ.get("QM_USER", "qnap")
PASSWORD = os.environ.get("QM_PASSWORD", "smoke-pass-12345")
NEW_PASSWORD = PASSWORD + "-changed"
CHROME = os.environ.get("QM_CHROME", "/usr/bin/google-chrome")
CJK = re.compile(r"[㐀-鿿]")
LEFTOVER_JS = """() => {
  const out = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement;
    if (!el || el.closest('[translate="no"], script, style, textarea, pre, code')) continue;
    if (!el.offsetParent && getComputedStyle(el).position !== 'fixed') continue;
    const t = n.nodeValue.replace(/\\s+/g, ' ').trim();
    if (/[\\u3400-\\u9fff]/.test(t)) out.add(t);
  }
  document.querySelectorAll('[placeholder],[title],[aria-label]').forEach(el => {
    if (el.closest('[translate="no"]')) return;
    for (const a of ['placeholder','title','aria-label']) { const v = el.getAttribute(a); if (v && /[\\u3400-\\u9fff]/.test(v)) out.add('@' + a + ': ' + v); }
  });
  return [...out];
}"""

PAGES = ["/monitor", "/monitor?range=1h", "/containers", "/containers/compose", "/containers/images", "/containers/networks", "/containers/schedules", "/nodes",
         "/settings/appearance", "/settings/home", "/settings/cards", "/settings/auto-cards", "/settings/history", "/settings/updates", "/settings/proxy", "/settings/mounts",
         "/settings/integrations", "/settings/notifications", "/settings/users", "/settings/security", "/settings/system", "/settings/status", "/settings/logs", "/account"]


def main():
    leftovers, errors = {}, []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        context = browser.new_context(locale="en-US", viewport={"width": 1440, "height": 900})
        context.add_init_script("try { localStorage.setItem('qm.lang', 'en') } catch (e) {}")
        page = context.new_page()
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        def visit(name, url=None, wait=1500):
            if url: page.goto(BASE + url, wait_until="networkidle")
            page.wait_for_timeout(wait)
            leftovers[name] = page.evaluate(LEFTOVER_JS)
        visit("login", "/")
        print("login has 'Sign in':", page.get_by_role("button", name="Sign in").count() > 0, "| html lang:", page.evaluate("document.documentElement.lang"))
        page.fill("input[autocomplete=username]", USER)
        page.fill("input[type=password]", PASSWORD)
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_timeout(2500)
        visit("after-login (forced password change)")
        r = page.evaluate("""async () => (await fetch('/api/auth/change-password', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({current_password: '%s', new_password: '%s'})})).status""" % (PASSWORD, NEW_PASSWORD))
        print("password change status:", r)
        visit("home", "/", 3000)
        for route in PAGES:
            visit(route, route, 2000)
        # The six system panels and their pieces.
        for design in ("glass", "blocks", "type", "dots", "grid", "keys"):
            page.evaluate("d => fetch('/api/auth/appearance', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({preferences: {design: d}})})", design)
            page.evaluate("localStorage.removeItem('qm.appearance')")
            visit(f"home, {design}", "/", 3000)
        page.locator(".avatar").click()
        visit("account menu", None, 500)
        page.keyboard.press("Escape")
        page.locator(".svc-edit").click()
        visit("editing", None, 700)
        page.goto(BASE + "/settings/cards", wait_until="networkidle"); page.wait_for_timeout(1200)
        page.get_by_role("button", name="Import").click(); page.wait_for_timeout(800)
        visit("import drawer")
        # Chinese interface must be untouched.
        zh = browser.new_context(locale="zh-CN")
        zh.add_init_script("try { localStorage.setItem('qm.lang', 'zh') } catch (e) {}")
        zpage = zh.new_page(); zpage.goto(BASE + "/", wait_until="networkidle"); zpage.wait_for_timeout(1000)
        print("zh login has 登录:", zpage.get_by_role("button", name="登录").count() > 0)
        browser.close()
    total = sorted({t for v in leftovers.values() for t in v})
    for name, items in leftovers.items():
        print(f"{name}: {len(items)} leftover")
    print("--- unique leftovers:", len(total))
    for t in total[:80]: print("  ", t[:150])
    print("--- console errors:", len(errors))
    for e in errors[:15]: print("  ", e[:200])

if __name__ == "__main__":
    main()
