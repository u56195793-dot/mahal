import os, sys, tempfile, threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server, cv2, numpy as np
from playwright.sync_api import sync_playwright, expect
tmp = tempfile.mkdtemp(); shots = sys.argv[1] if len(sys.argv) > 1 else tmp
app, srv = server.serve(os.path.join(tmp, "t.db"), port=0); threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://localhost:{srv.server_address[1]}"
res = []
def t(n, c, i=""):
    res.append(bool(c))
    if not c: print("FAIL:", n, i)
with sync_playwright() as p:
    b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 390, "height": 800}); pg = ctx.new_page()
    errs = []; pg.on("pageerror", lambda e: errs.append(str(e))); dialogs = []
    pg.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    wide = lambda: pg.evaluate("document.documentElement.scrollWidth - innerWidth")
    def toast(txt): expect(pg.locator("#toast")).to_contain_text(txt)
    pg.goto(URL); pg.fill("[name=code]", app.setup_code); pg.fill("[name=shop]", "حانوت الأمل"); pg.fill("[name=name]", "كريم"); pg.fill("[name=password]", "secret1"); pg.click("text=إنشاء المحل")
    pg.wait_for_selector("#tab-goods"); t("setup through UI", True)
    def add(name, buy, sell, unit="piece"):
        pg.click("#tab-goods"); pg.click("#newgood"); pg.fill("#box [name=name]", name); pg.fill("#box [name=buy]", buy); pg.fill("#box [name=sell]", sell)
        pg.select_option("#box [name=unit]", unit); pg.click("#box button[type=submit]"); pg.wait_for_selector("#box", state="hidden")
    add("خبز", "1", "1,20"); add("سكر", "٥", "٦٫٥", "kg"); add("حليب", "3", "3.5"); add("زيت المائدة 1 لتر", "17", "20"); add('<img src=x onerror=alert(1)>', "1", "2")
    pg.click("#tab-goods"); pg.wait_for_selector("text=السلع (5)"); t("arabic digits and commas accepted", pg.locator("text=شراء 5.00، بيع 6.50").count() == 1)
    t("no XSS from product name", not dialogs and pg.locator(".ledger img").count() == 0, dialogs)
    t("goods page fits phone", wide() <= 0, wide())
    pg.click("text=رموز QR للطبع"); pg.wait_for_selector(".label svg")
    codes = [x["code"] for x in app.db.q("SELECT code FROM products ORDER BY name")]
    ok = 0
    for i in range(pg.locator(".label svg").count()):
        img = cv2.imdecode(np.frombuffer(pg.locator(".label svg").nth(i).screenshot(), np.uint8), 0)
        img = cv2.copyMakeBorder(cv2.resize(img, None, fx=3, fy=3, interpolation=0), 40, 40, 40, 40, 0, value=255)
        ok += cv2.QRCodeDetector().detectAndDecode(img)[0] in codes
    t("every printed QR decodes to a product code", ok == 5, ok)
    pg.click("#tab-sell"); pg.click(".good:has-text('خبز')"); pg.click(".good:has-text('خبز')"); pg.click(".good:has-text('سكر')"); pg.fill("#box [name=qty]", "0,5"); pg.click("#box button[type=submit]")
    t("cart total 5.65", "5.65" in pg.inner_text(".total"), pg.inner_text(".total"))
    pg.fill("#search", codes[0]); pg.press("#search", "Enter"); t("scanner input adds product", pg.locator(".line").count() >= 3 or pg.locator("#box[open]").count() == 1)
    if pg.locator("#box[open]").count(): pg.click("#box >> text=إغلاق")
    pg.screenshot(path=f"{shots}/sell-phone.png")
    pg.set_viewport_size({"width": 390, "height": 520}); pg.evaluate("scrollTo(0,0)"); pg.wait_for_timeout(500)
    t("sticky total bar on phone", pg.locator("#jump").is_visible()); pg.click("#jump"); pg.wait_for_timeout(500); t("jump reaches pay button", pg.locator("#paycash").evaluate("e=>{const r=e.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}"))
    pg.screenshot(path=f"{shots}/pay-phone.png"); pg.set_viewport_size({"width": 390, "height": 800})
    pg.dblclick("#paycash"); toast("تم البيع"); pg.wait_for_timeout(500)
    t("double click = one sale", app.db.one("SELECT COUNT(*) FROM sales")[0] == 1)
    pg.click(".good:has-text('زيت')"); pg.click("#paydebt"); pg.click("#box >> text=زبون جديد"); pg.fill("#box [name=name]", "الحاج أحمد"); pg.click("#box button[type=submit]"); toast("سُجّل في دفتر")
    pg.click("#tab-debt"); pg.wait_for_selector("text=الحاج أحمد"); pg.screenshot(path=f"{shots}/debt.png")
    pg.click("text=الحاج أحمد"); pg.fill("#box [name=amount]", "٥"); pg.click("text=سجّل الدفعة"); toast("سُجّلت الدفعة"); t("payment via UI", app.db.one("SELECT amount FROM payments")[0] == 500)
    pg.click("#tab-costs"); pg.fill("#view [name=amount]", "450"); pg.click("text=أضف المصروف"); toast("أُضيف"); 
    pg.click("#tab-profit"); pg.wait_for_selector("#monthnet"); pg.screenshot(path=f"{shots}/profit.png", full_page=True); t("profit page fits phone", wide() <= 0, wide())
    pg.click("#tab-more"); pg.wait_for_selector("text=عامل جديد"); w = pg.locator("form:has-text('عامل جديد')"); w.locator("[name=name]").fill("سعيد"); w.locator("[name=password]").fill("123456"); w.locator("button").click(); pg.wait_for_selector(".ledger >> text=سعيد")
    # بدون إنترنت
    pg.evaluate("navigator.serviceWorker.ready.then(()=>1)"); pg.reload(); pg.wait_for_selector(".good"); pg.wait_for_timeout(500)
    n = app.db.one("SELECT COUNT(*) FROM sales")[0]
    port = srv.server_address[1]; srv.shutdown(); srv.server_close()
    pg.click(".good:has-text('حليب')"); pg.click("#paycash"); toast("حُفظ في الجهاز"); t("offline sale queued", "تنتظر" in pg.inner_text("#net"), pg.inner_text("#net"))
    pg.reload(); pg.wait_for_selector(".good", timeout=8000); t("app opens offline and keeps queue", "تنتظر" in pg.inner_text("#net"))
    pg.click(".good:has-text('خبز')"); pg.click("#paycash"); toast("حُفظ في الجهاز")
    t("nothing reached server while offline", app.db.one("SELECT COUNT(*) FROM sales")[0] == n)
    app, srv = server.serve(os.path.join(tmp, "t.db"), port=port); threading.Thread(target=srv.serve_forever, daemon=True).start()
    expect(pg.locator("#net")).to_be_hidden(timeout=25000)
    t("both offline sales synced once", app.db.one("SELECT COUNT(*) FROM sales")[0] == n + 2)
    lost = app.db.one("SELECT COUNT(*) FROM sales")[0]
    ctx2 = b.new_context(service_workers="block", viewport={"width": 390, "height": 800}); q = ctx2.new_page()
    q.goto(URL); q.fill("[name=name]", "كريم"); q.fill("[name=password]", "secret1"); q.click("button:has-text('دخول')"); q.wait_for_selector(".good")
    def lose(route): route.fetch(); route.abort()
    q.route("**/api/sale", lose); q.click(".good:has-text('خبز')"); q.click("#paycash"); expect(q.locator("#net")).to_contain_text("تنتظر")
    q.unroute("**/api/sale"); expect(q.locator("#net")).to_be_hidden(timeout=25000)
    t("lost reply does not duplicate the sale", app.db.one("SELECT COUNT(*) FROM sales")[0] == lost + 1); ctx2.close()
    # العامل
    pg.click("#who"); pg.wait_for_selector("[name=password]"); pg.fill("[name=name]", "سعيد"); pg.fill("[name=password]", "123456"); pg.click("button:has-text('دخول')"); pg.wait_for_selector(".good")
    t("worker has no owner tabs", pg.locator("#tab-profit, #tab-costs, #tab-goods").count() == 0)
    t("no buy price stored on worker device", '"buy"' not in pg.evaluate("localStorage.getItem('mahal.catalog')"))
    for tab in ["today", "debt", "more", "sell"]: pg.click("#tab-" + tab); pg.wait_for_timeout(250); t("fits phone: " + tab, wide() <= 0, wide())
    pg.set_viewport_size({"width": 320, "height": 600}); t("fits 320px", wide() <= 0, wide())
    pg.set_viewport_size({"width": 1280, "height": 800}); pg.click(".good:has-text('زيت')"); pg.screenshot(path=f"{shots}/sell-desktop.png")
    t("no javascript errors", not errs, errs)
    b.close()
print(f"{sum(res)}/{len(res)} UI passed"); srv.shutdown()
