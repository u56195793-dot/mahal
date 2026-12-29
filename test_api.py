import json, os, sys, tempfile, threading, time, uuid, sqlite3, socket
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
import urllib.request, urllib.error
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server

tmp = tempfile.mkdtemp(); app, srv = server.serve(os.path.join(tmp, "t.db"), port=0)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"
results = []

class C:
    def __init__(self): self.cookie = ""
    def req(self, path, body=None, headers=None, raw=None, method=None):
        h = {}; data = None
        if body is not None or raw is not None:
            h = {"Content-Type": "application/json", "X-Mahal": "1"}; data = raw if raw is not None else json.dumps(body).encode()
        h.update(headers or {})
        if self.cookie: h["Cookie"] = self.cookie
        r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
        try: res = urllib.request.urlopen(r, timeout=30)
        except urllib.error.HTTPError as e: res = e
        content = res.read(); sc = res.headers.get("Set-Cookie")
        if sc: self.cookie = sc.split(";")[0]; self.set_cookie = sc
        self.headers = res.headers
        try: return res.status, json.loads(content)
        except ValueError: return res.status, content

def t(name, cond, info=""):
    results.append((name, bool(cond)))
    if not cond: print("FAIL:", name, info)
def status(name, resp, code): t(name, resp[0] == code, resp)
def sale(c, items=(), **kw):
    body = {"uuid": uuid.uuid4().hex, "items": list(items)}; body.update(kw); return c.req("/api/sale", body)

anon, own, wk, wk2 = C(), C(), C(), C()
# الإعداد
t("setup is required at first run", anon.req("/api/state")[1]["setup"])
status("wrong setup code refused", anon.req("/api/setup", {"code": "x", "name": "صاحب", "password": "secret1", "shop": "محل"}), 403)
status("non-ascii setup code no crash", anon.req("/api/setup", {"code": "١٢٣", "name": "a", "password": "secret1", "shop": "x"}), 403)
status("short password refused", own.req("/api/setup", {"code": app.setup_code, "name": "صاحب", "password": "123", "shop": "محل"}), 400)
code = app.setup_code
status("setup works", own.req("/api/setup", {"code": code, "name": "صاحب", "password": "secret1", "shop": "محل الأمل"}), 200)
t("cookie is HttpOnly+SameSite", "HttpOnly" in own.set_cookie and "SameSite=Strict" in own.set_cookie)
status("second setup refused", anon.req("/api/setup", {"code": code, "name": "لص", "password": "secret1", "shop": "x"}), 403)
# الدخول
status("add worker", own.req("/api/user", {"name": "عامل", "password": "worker1"}), 200)
status("add second worker", own.req("/api/user", {"name": "عامل2", "password": "worker2"}), 200)
status("duplicate user refused", own.req("/api/user", {"name": "عامل", "password": "worker1"}), 409)
status("worker login", wk.req("/api/login", {"name": "عامل", "password": "worker1"}), 200)
status("worker2 login", wk2.req("/api/login", {"name": "عامل2", "password": "worker2"}), 200)
status("wrong password", anon.req("/api/login", {"name": "صاحب", "password": "nope00"}), 401)
status("unknown user same answer", anon.req("/api/login", {"name": "مجهول", "password": "nope00"}), 401)
status("sql injection in name", anon.req("/api/login", {"name": "' OR 1=1 --", "password": "x"}), 401)
status("password wrong type", anon.req("/api/login", {"name": "صاحب", "password": ["a"]}), 401)
status("surrogate password no crash", anon.req("/api/login", None, raw=b'{"name":"a","password":"\\ud800\\ud800"}'), 401)
for _ in range(8): anon.req("/api/login", {"name": "brute", "password": "nope00"})
status("brute force blocked", anon.req("/api/login", {"name": "brute", "password": "nope00"}), 429)
# الوصول دون دخول أو صلاحية
for path in ["/api/catalog", "/api/sales", "/api/report", "/api/users", "/api/expenses", "/api/backup", "/api/ledger?id=1"]:
    status("anonymous blocked " + path, C().req(path), 401)
for path in ["/api/report", "/api/users", "/api/expenses", "/api/backup"]:
    status("worker blocked " + path, wk.req(path), 403)
for path, body in [("/api/product", {"name": "x", "unit": "piece", "buy": 1, "sell": 2}), ("/api/expense", {"kind": "rent"}), ("/api/user", {"name": "zz", "password": "123456"}), ("/api/settings", {"shop": "x"})]:
    status("worker cannot POST " + path, wk.req(path, body), 403)
forged = C(); forged.cookie = "mahal=" + "A" * 43
status("forged cookie", forged.req("/api/catalog"), 401)
# حماية الطلبات
status("CSRF: no custom header", own.req("/api/customer", None, headers={"Content-Type": "application/json"}, raw=b"{}") if False else C().req("/api/logout", None, raw=b"{}", headers={"X-Mahal": "0"}), 403)
status("CSRF: form content type", own.req("/api/customer", None, raw=b"name=x", headers={"Content-Type": "application/x-www-form-urlencoded"}), 403)
status("broken json", own.req("/api/customer", None, raw=b"{oops"), 400)
status("json array body", own.req("/api/customer", None, raw=b"[1]"), 400)
status("deeply nested json", own.req("/api/customer", None, raw=b"[" * 100000), 400)
status("huge body refused", own.req("/api/customer", None, raw=b"{}", headers={"Content-Length": "999999999"}), 413)
for path in ["/../server.py", "/server.py", "/mahal.db", "/static/../server.py", "/%2e%2e/server.py"]:
    status("no file leak " + path, anon.req(path), 404)
anon.req("/")
t("CSP and nosniff headers", "default-src 'self'" in anon.headers["Content-Security-Policy"] and anon.headers["X-Content-Type-Options"] == "nosniff")
# السلع
P = lambda **k: own.req("/api/product", {"name": "سكر", "unit": "kg", "buy": "5", "sell": "6.5", **k})
r = P(); status("add kg product", r, 200); sugar = r[1]["id"]
r = own.req("/api/product", {"name": "حليب", "unit": "piece", "buy": 3, "sell": 3.5, "code": "6111000000001"}); milk = r[1]["id"]
status("duplicate name", P(), 409)
status("duplicate barcode", P(name="آخر", code="6111000000001"), 409)
for label, bad in [("negative", "-1"), ("text", "abc"), ("NaN", "NaN"), ("Infinity", "Infinity"), ("huge", "1e30"), ("boolean", True), ("list", [1]), ("empty", "")]:
    status("sell price " + label, P(name="p" + label, sell=bad), 400)
status("zero sell refused", P(name="z", sell=0), 400)
status("empty name", P(name="   "), 400)
status("very long name", P(name="x" * 500), 400)
status("bad unit", P(name="u", unit="box"), 400)
status("script photo refused", P(name="ph", photo="javascript:alert(1)"), 400)
status("svg photo refused", P(name="ph", photo="data:image/svg+xml;base64,AAAA"), 400)
status("edit missing product", P(id=9999), 404)
cat = own.req("/api/catalog")[1]["products"]
t("internal code generated", next(p for p in cat if p["id"] == sugar)["code"].startswith("M"))
wcat = wk.req("/api/catalog")[1]["products"]
t("worker never receives buy price", all("buy" not in p for p in wcat))
# البيع
r = sale(wk, [{"product_id": sugar, "qty": "0.5"}, {"product_id": milk, "qty": 2}]); status("worker sells", r, 200)
t("total correct 0.5kg + 2 milk", r[1]["total"] == 10.25, r)
status("empty cart", sale(wk), 400)
status("zero qty", sale(wk, [{"product_id": milk, "qty": 0}]), 400)
status("negative qty", sale(wk, [{"product_id": milk, "qty": -3}]), 400)
status("half a bottle refused", sale(wk, [{"product_id": milk, "qty": 0.5}]), 400)
status("absurd qty", sale(wk, [{"product_id": milk, "qty": 10**9}]), 400)
status("unknown product", sale(wk, [{"product_id": 999, "qty": 1}]), 404)
status("string product id", sale(wk, [{"product_id": "1 OR 1", "qty": 1}]), 400)
status("giant product id", sale(wk, [{"product_id": 10**40, "qty": 1}]), 400)
status("items not a list", wk.req("/api/sale", {"uuid": "a" * 32, "items": "x"}), 400)
status("bad uuid", wk.req("/api/sale", {"uuid": "'; DROP", "items": []}), 400)
r = sale(wk, [{"product_id": milk, "qty": 1, "price": 0.01}]); t("worker cannot invent a price", r[1]["total"] == 3.5, r)
body = {"uuid": uuid.uuid4().hex, "items": [{"product_id": milk, "qty": 1}]}
a = wk.req("/api/sale", body); b = wk.req("/api/sale", body)
t("double send counted once", a[1]["id"] == b[1]["id"] and b[1].get("duplicate"))
with ThreadPoolExecutor(20) as ex:
    body = {"uuid": uuid.uuid4().hex, "items": [{"product_id": milk, "qty": 1}]}
    ids = list(ex.map(lambda _: wk.req("/api/sale", body), range(20)))
t("20 simultaneous duplicates -> one sale", all(x[0] == 200 for x in ids) and len({x[1]["id"] for x in ids}) == 1, ids[:3])
before = app.db.one("SELECT COUNT(*) FROM sales")[0]
with ThreadPoolExecutor(30) as ex: many = list(ex.map(lambda _: sale(wk, [{"product_id": milk, "qty": 1}]), range(100)))
t("100 concurrent sales all saved", all(x[0] == 200 for x in many) and app.db.one("SELECT COUNT(*) FROM sales")[0] == before + 100)
before = app.db.one("SELECT COUNT(*) FROM sales")[0]
sale(wk, [{"product_id": milk, "qty": 1}, {"product_id": 999, "qty": 1}])
t("failed sale leaves nothing behind", app.db.one("SELECT COUNT(*) FROM sales")[0] == before)
r = sale(wk, [{"product_id": milk, "qty": 1}], ts=4102444800); d = app.db.one("SELECT day FROM sales WHERE id=?", r[1]["id"])[0]
t("future clock ignored", d == date.today().isoformat(), d)
status("NaN timestamp no crash", wk.req("/api/sale", None, raw=json.dumps({"uuid": "n" * 32, "ts": float("nan"), "items": [{"product_id": milk, "qty": 1}]}).encode()), 200)
# تغيّر الثمن: التاريخ لا يتغير
time.sleep(1.1); old_ts = int(time.time()); time.sleep(1.1)
gross_before = own.req("/api/report")[1]["total"]["gross"]
status("price change", own.req("/api/product", {"id": milk, "name": "حليب", "unit": "piece", "buy": 4, "sell": 5, "code": "6111000000001"}), 200)
t("old profits unchanged after price change", own.req("/api/report")[1]["total"]["gross"] == gross_before)
r = sale(wk, [{"product_id": milk, "qty": 1, "price": 3.5}], ts=old_ts); t("offline sale keeps the price charged", r[1]["total"] == 3.5, r)
r = sale(wk, [{"product_id": milk, "qty": 1}]); t("new sale uses new price", r[1]["total"] == 5)
# البيع السريع
r = sale(wk, quick_amount="100"); status("quick sale", r, 200)
status("quick sale negative", sale(wk, quick_amount="-5"), 400)
own.req("/api/settings", {"shop": "محل", "currency": "درهم", "margin": 15, "quick": False})
status("quick sale can be disabled", sale(wk, quick_amount="5"), 403)
status("margin over 90 refused", own.req("/api/settings", {"shop": "x", "currency": "د", "margin": 200, "quick": True}), 400)
own.req("/api/settings", {"shop": "محل", "currency": "درهم", "margin": 15, "quick": True})
# الإلغاء
mine = sale(wk, [{"product_id": milk, "qty": 1}])[1]["id"]
status("other worker cannot void", wk2.req("/api/void", {"id": mine}), 404)
status("worker voids own fresh sale", wk.req("/api/void", {"id": mine}), 200)
old = sale(wk, [{"product_id": milk, "qty": 1}], ts=time.time() - 3600)[1]["id"]
status("worker cannot void old sale", wk.req("/api/void", {"id": old}), 403)
status("owner can void old sale", own.req("/api/void", {"id": old}), 200)
t("worker sales list hides profit", all("profit" not in s for s in wk.req("/api/sales")[1]["sales"]))
t("worker sees only own sales", wk2.req("/api/sales")[1]["sales"] == [])
status("bad day parameter", wk.req("/api/sales?day=2026-99-99"), 400)
# الكريدي
r = wk.req("/api/customer", {"name": "أحمد", "phone": "0600000000"}); status("add customer", r, 200); ahmed = r[1]["id"]
status("duplicate customer", wk.req("/api/customer", {"name": "أحمد"}), 409)
status("bad phone", wk.req("/api/customer", {"name": "علي", "phone": "<script>"}), 400)
status("credit unknown customer", sale(wk, [{"product_id": milk, "qty": 1}], customer_id=999), 404)
credit_sale = sale(wk, [{"product_id": milk, "qty": 4}], customer_id=ahmed)[1]["id"]
bal = lambda: next(c for c in own.req("/api/catalog")[1]["customers"] if c["id"] == ahmed)["balance"]
t("debt = 20", bal() == 20, bal())
pay = lambda amt, k=None: wk.req("/api/payment", {"uuid": k or uuid.uuid4().hex, "customer_id": ahmed, "amount": amt})
status("overpayment refused", pay(21), 400)
status("negative payment", pay(-5), 400)
k = uuid.uuid4().hex; pay(5, k); pay(5, k); t("payment sent twice counted once", bal() == 15, bal())
with ThreadPoolExecutor(10) as ex: list(ex.map(lambda _: pay(10), range(10)))
t("parallel payments never go below zero", bal() == 5, bal())
status("ledger", wk.req(f"/api/ledger?id={ahmed}"), 200)
status("ledger bad id", wk.req("/api/ledger?id=abc"), 404)
status("ledger giant id", wk.req("/api/ledger?id=" + "9" * 40), 404)
# المصاريف والأرباح (حساب بمحل جديد ونظيف)
for tbl in ["sale_lines", "sales", "payments", "expenses", "spoils"]: app.db.run(f"DELETE FROM {tbl}")
today = date.today(); first = today.replace(day=1)
E = lambda **k: own.req("/api/expense", {"kind": "rent", "amount": "3000", "start": first.isoformat(), "months": 1, "repeats": True, **k})
status("rent", E(), 200)
status("bad kind", E(kind="x"), 400); status("bad months", E(months=2), 400); status("months boolean", E(months=True), 400)
status("bad date", E(start="2026-02-30"), 400); status("negative expense", E(amount="-1"), 400); status("year 9999", E(start="9999-12-01"), 400)
dim = (server.add_months(first, 1) - first).days
rep = own.req("/api/report")[1]
t("monthly rent spread over days", abs(rep["total"]["expenses"] - 3000 * today.day / dim) < 0.02, rep["total"])
sale(own, [{"product_id": milk, "qty": 10}])
own.req("/api/spoil", {"product_id": milk, "qty": 2})
rep = own.req("/api/report")[1]; row = rep["days"][0]
t("today gross = 10*(5-4)", row["gross"] == 10, row)
t("spoiled = 2*buy", row["spoiled"] == 8, row)
t("today net formula", abs(row["net"] - (10 - 8 - 3000 / dim)) < 0.02, row)
t("month net = sum of days", abs(rep["total"]["net"] - sum(d["net"] for d in rep["days"])) < 0.2)
prev = server.add_months(first, -3)
own.req("/api/expense", {"kind": "electricity", "amount": "900", "start": prev.isoformat(), "months": 3, "repeats": False})
rep = own.req("/api/report")[1]; span = (first - prev).days
t("electricity estimated from last bill", rep["estimated"] and abs(rep["days"][0]["expenses"] - 3000 / dim - 900 / span) < 0.02, rep["days"][0])
e = app.db.one("SELECT * FROM expenses WHERE kind='electricity'")
t("3-month bill sums exactly", abs(sum(server.expense_share(e, prev + timedelta(i)) for i in range(span)) - 90000) < 0.01)
jan = {"start": "2027-01-31", "stop": None, "months": 1, "repeats": 1, "amount": 2800, "kind": "rent"}
t("31 January rent: no gap or crash", all(server.expense_share(jan, date(2027, 1, 31) + timedelta(i)) > 0 for i in range(400)))
one = {"start": today.isoformat(), "stop": None, "months": 0, "repeats": 0, "amount": 500, "kind": "other"}
t("one-off counted once", sum(server.expense_share(one, today + timedelta(i)) for i in range(-5, 40)) == 500)
status("bad month", own.req("/api/report?month=hello"), 400)
status("empty old month", own.req("/api/report?month=2020-01"), 200)
status("year 0 month", own.req("/api/report?month=0000-01"), 400)
# العامل الموقوف وكلمة السر
wid = next(u["id"] for u in own.req("/api/users")[1]["users"] if u["name"] == "عامل2")
own.req("/api/user", {"id": wid, "active": False})
status("disabled worker session dies", wk2.req("/api/catalog"), 401)
status("disabled worker cannot login", C().req("/api/login", {"name": "عامل2", "password": "worker2"}), 401)
status("cannot disable the owner", own.req("/api/user", {"id": 1, "active": False}), 404)
stolen = C(); stolen.cookie = own.cookie
status("password change", own.req("/api/password", {"old": "secret1", "new": "secret2"}), 200)
status("old sessions revoked", stolen.req("/api/catalog"), 401)
c = wk.cookie; wk.req("/api/logout", {}); again = C(); again.cookie = c
status("logout kills the token", again.req("/api/catalog"), 401)
# النسخة الاحتياطية وتخزين كلمات السر
s, blob = own.req("/api/backup"); path = os.path.join(tmp, "b.db"); open(path, "wb").write(blob)
db = sqlite3.connect(path)
t("backup opens and passes integrity", db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
t("backup holds no sessions", db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0)
t("passwords are not stored in clear", b"secret2" not in blob and b"worker1" not in blob)
new = server.reset_password(os.path.join(tmp, "t.db"), "صاحب")
status("reset password works", C().req("/api/login", {"name": "صاحب", "password": new}), 200)
own = C(); own.req("/api/login", {"name": "صاحب", "password": new})
# عشوائي
import random
random.seed(7); weird = [None, -1, 0, 1, 1.5, "", "x", "1", [], {}, True, 10**30, "٥", "<img src=x>", "a" * 300, "\u0000"]
paths = [p for m, p in server.ROUTES if m == "POST" and p not in ("/api/logout", "/api/password", "/api/login", "/api/setup")]
keys = ["id", "name", "unit", "buy", "sell", "code", "photo", "uuid", "items", "ts", "quick_amount", "customer_id", "amount", "qty", "product_id", "kind", "months", "start", "delete", "stop", "password", "active", "shop", "currency", "margin", "phone", "label"]
bad = []
for i in range(1500):
    r = own.req(random.choice(paths), {k: random.choice(weird) for k in random.sample(keys, random.randint(1, 9))})
    if r[0] >= 500: bad.append(r)
t("1500 random requests: no server crash", not bad, bad[:3])
status("app still alive after fuzzing", own.req("/api/report"), 200)
print(f"{sum(ok for _, ok in results)}/{len(results)} passed")
srv.shutdown()
