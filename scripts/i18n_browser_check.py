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
        visit("home (monitoring and service desktop)", "/", 3000)
        page.evaluate("localStorage.setItem('qm.dashboard.page', 'history')")
        visit("history", "/", 2500)
        for route in ["/admin", "/admin/docker", "/admin/nodes", "/admin/compose", "/admin/navigation", "/admin/integrations", "/admin/schedules", "/admin/images", "/admin/networks", "/admin/mounts", "/admin/proxy", "/admin/docker-settings", "/admin/notifications", "/admin/security", "/admin/users", "/admin/system", "/admin/logs", "/admin/home-settings"]:
            visit(route, route, 2000)
        # The admin Home settings page frames the home page; check what the frame shows.
        frame = page.frame_locator("iframe.home-settings-frame")
        frame.locator(".home-settings-drawer").wait_for(timeout=15000)
        leftovers["/admin/home-settings (frame)"] = page.frames[-1].evaluate(LEFTOVER_JS)
        # Every tab of the Home settings drawer on the home page.
        page.goto(BASE + "/", wait_until="networkidle"); page.wait_for_timeout(1500)
        page.locator(".settings-button").first.click(); page.wait_for_timeout(800)
        for index in range(page.locator(".home-settings-drawer .settings-tabs button").count()):
            tab = page.locator(".home-settings-drawer .settings-tabs button").nth(index)
            label = tab.locator("strong").inner_text()
            tab.click()
            visit(f"home settings: {label}", None, 1200)
        page.keyboard.press("Escape"); page.wait_for_timeout(300)
        page.goto(BASE + "/admin/navigation", wait_until="networkidle"); page.wait_for_timeout(1200)
        page.get_by_role("button", name="Import").click(); page.wait_for_timeout(800)
        visit("import drawer")
        page.locator(".import-drawer").get_by_role("button", name="Close").click(); page.wait_for_timeout(400)
        page.get_by_role("button", name="Appearance").click(); page.wait_for_timeout(1200)
        visit("appearance drawer")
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
