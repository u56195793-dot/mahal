#!/usr/bin/env python3
"""تطبيق «محل»: خادم وقاعدة بيانات SQLite. لا يحتاج إلى أي مكتبة خارجية."""
import argparse, base64, calendar, hashlib, hmac, json, math, os, re, secrets, sqlite3, ssl, tempfile, threading, time
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"), "/qr.js": ("qr.js", "text/javascript"),
          "/sw.js": ("sw.js", "text/javascript"), "/manifest.json": ("manifest.json", "application/manifest+json"),
          "/icon.svg": ("icon.svg", "image/svg+xml")}
MAX_BODY = 200_000
SESSION_DAYS = 30
EXPENSE_KINDS = ("electricity", "rent", "wages", "water_net", "tax", "other")
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, role TEXT NOT NULL CHECK(role IN('owner','worker')),
  salt BLOB NOT NULL, pwhash BLOB NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, name TEXT NOT NULL, code TEXT UNIQUE, unit TEXT NOT NULL,
  buy INTEGER NOT NULL, sell INTEGER NOT NULL, photo TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS prices(id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id), buy INTEGER, sell INTEGER, from_ts INTEGER);
CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, phone TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE NOT NULL, user_id INTEGER NOT NULL, customer_id INTEGER,
  ts INTEGER NOT NULL, day TEXT NOT NULL, total INTEGER NOT NULL, cost INTEGER NOT NULL, quick INTEGER NOT NULL, voided INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sale_lines(sale_id INTEGER NOT NULL REFERENCES sales(id), product_id INTEGER, name TEXT, qty INTEGER, price INTEGER, cost INTEGER);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE NOT NULL, customer_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  ts INTEGER NOT NULL, day TEXT NOT NULL, amount INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL, amount INTEGER NOT NULL,
  start TEXT NOT NULL, months INTEGER NOT NULL, repeats INTEGER NOT NULL, stop TEXT, deleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS spoils(id INTEGER PRIMARY KEY, product_id INTEGER, name TEXT, qty INTEGER, loss INTEGER, day TEXT, user_id INTEGER, deleted INTEGER NOT NULL DEFAULT 0);
"""

class Err(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg); self.msg, self.status = msg, status

# ---------- التحقق من المدخلات ----------
def text(v, what, lo=1, hi=60):
    if not isinstance(v, str): raise Err(f"{what}: نص مطلوب")
    v = v.strip()
    if not lo <= len(v) <= hi or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in v): raise Err(f"{what}: من {lo} إلى {hi} حرفاً")
    return v

def scaled(v, what, factor, allow_zero=False, hi=10_000_000):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)) or len(str(v)) > 20: raise Err(f"{what}: رقم مطلوب")
    try:
        d = Decimal(str(v).strip().replace(",", ".").replace("٫", "."))
        if not d.is_finite() or d < 0 or d > hi: raise Err(f"{what}: رقم غير مقبول")
        n = int((d * factor).to_integral_value(ROUND_HALF_UP))
    except (InvalidOperation, ValueError): raise Err(f"{what}: رقم غير صحيح")
    if n == 0 and not allow_zero: raise Err(f"{what}: يجب أن يكون أكبر من صفر")
    return n

def money(v, what="المبلغ", zero=False): return scaled(v, what, 100, zero)
def integer(v, what):
    if isinstance(v, bool) or not isinstance(v, int) or not 0 < v < 2**53: raise Err(f"{what}: اختيار غير صحيح")
    return v
def day_of(v, what="التاريخ"):
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v): raise Err(f"{what} غير صحيح")
    try: d = date.fromisoformat(v)
    except ValueError: raise Err(f"{what} غير صحيح")
    if not 2000 <= d.year <= 2100: raise Err(f"{what} خارج المجال")
    return d
def uid(v):
    if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", v): raise Err("معرّف العملية غير صحيح")
    return v

# ---------- قاعدة البيانات ----------
class DB:
    def __init__(self, path):
        self.path = path
        self.con = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL"); self.con.execute("PRAGMA foreign_keys=ON")
        self.con.executescript(SCHEMA)
        self.lock = threading.RLock()
    def q(self, sql, *a): return self.con.execute(sql, a).fetchall()
    def one(self, sql, *a): return self.con.execute(sql, a).fetchone()
    def run(self, sql, *a): return self.con.execute(sql, a).lastrowid
    def get(self, key, default=None):
        r = self.one("SELECT value FROM meta WHERE key=?", key)
        return r[0] if r else default
    def put(self, key, value): self.run("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, str(value))

def pw_hash(pw, salt): return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
def password(v):
    if not isinstance(v, str) or not 6 <= len(v) <= 100: raise Err("كلمة السر: 6 أحرف أو أرقام على الأقل")
    try: v.encode()
    except UnicodeError: raise Err("كلمة السر تحتوي رموزاً غير مقبولة")
    return v

def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year; m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))

def expense_share(e, d):
    """نصيب اليوم d من مصروف واحد (بالسنتيم، قد يكون كسراً)."""
    start = date.fromisoformat(e["start"])
    if d < start or (e["stop"] and d > date.fromisoformat(e["stop"])): return 0
    if e["months"] == 0: return e["amount"] if d == start else 0
    k = ((d.year - start.year) * 12 + d.month - start.month) // e["months"]
    if add_months(start, k * e["months"]) > d: k -= 1
    if k > 0 and not e["repeats"]: return 0
    a, b = add_months(start, k * e["months"]), add_months(start, (k + 1) * e["months"])
    return e["amount"] / (b - a).days

def day_expenses(expenses, d):
    total = sum(expense_share(e, d) for e in expenses)
    estimated = False
    # فاتورة الكهرباء تأتي متأخرة: نقدّر الفترة التي لم تصل فاتورتها بآخر فاتورة
    bills = [e for e in expenses if e["kind"] == "electricity" and e["months"] and not e["repeats"]]
    if bills:
        last = max(bills, key=lambda e: e["start"])
        start = date.fromisoformat(last["start"]); end = add_months(start, last["months"])
        if d >= end and not any(expense_share(e, d) for e in expenses if e["kind"] == "electricity"):
            total += last["amount"] / (end - start).days; estimated = True
    return total, estimated

# ---------- الواجهة البرمجية ----------
class App:
    def __init__(self, path):
        self.db = DB(path); self.fails = {}
        self.setup_code = None
        if not self.db.one("SELECT 1 FROM users"): self.setup_code = f"{secrets.randbelow(10**6):06d}"

    def session(self, user_id):
        tok = secrets.token_urlsafe(32)
        self.db.run("DELETE FROM sessions WHERE expires<?", int(time.time()))
        self.db.run("INSERT INTO sessions VALUES(?,?,?)", hashlib.sha256(tok.encode()).hexdigest(), user_id, int(time.time()) + SESSION_DAYS * 86400)
        return tok

    def user_for(self, tok):
        if not tok: return None
        return self.db.one("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.active=1",
                           hashlib.sha256(tok.encode()).hexdigest(), int(time.time()))

    def throttle(self, key):
        now = time.time(); hits = [t for t in self.fails.get(key, []) if now - t < 300]; self.fails[key] = hits
        if len(hits) >= 8: raise Err("محاولات كثيرة خاطئة. انتظر 5 دقائق", 429)

    def fail(self, key): self.fails.setdefault(key, []).append(time.time())

    def settings(self):
        g = self.db.get
        return {"shop": g("shop", "محل"), "currency": g("currency", "درهم"), "quick": g("quick", "1") == "1", "margin": int(g("margin", "15"))}

    def state(self, u, b, p):
        return {"setup": self.setup_code is not None, "user": u and {"id": u["id"], "name": u["name"], "role": u["role"]}, "settings": self.settings() if u else None}

    def setup(self, u, b, p):
        if self.setup_code is None: raise Err("تم إعداد المحل من قبل", 403)
        self.throttle("setup")
        if not hmac.compare_digest(str(b.get("code", "")).encode("utf-8", "replace"), self.setup_code.encode()):
            self.fail("setup"); raise Err("رمز الإعداد غير صحيح", 403)
        name, pw, shop = text(b.get("name"), "الاسم", 2, 30), password(b.get("password")), text(b.get("shop"), "اسم المحل", 1, 40)
        salt = secrets.token_bytes(16)
        i = self.db.run("INSERT INTO users(name,role,salt,pwhash) VALUES(?,'owner',?,?)", name, salt, pw_hash(pw, salt))
        self.db.put("shop", shop); self.setup_code = None
        return {"ok": True, "_token": self.session(i)}

    def login(self, u, b, p):
        name, pw = text(b.get("name"), "الاسم", 1, 30), b.get("password")
        key = "login:" + p["ip"] + ":" + name.lower(); self.throttle(key)
        r = self.db.one("SELECT * FROM users WHERE name=?", name)
        try: good = isinstance(pw, str) and len(pw) <= 100 and hmac.compare_digest(pw_hash(pw, r["salt"] if r else b"x" * 16), r["pwhash"] if r else b"")
        except UnicodeError: good = False
        if not good or not r["active"]: self.fail(key); raise Err("الاسم أو كلمة السر غير صحيحة", 401)
        self.fails.pop(key, None)
        return {"ok": True, "_token": self.session(r["id"])}

    def logout(self, u, b, p):
        self.db.run("DELETE FROM sessions WHERE token=?", hashlib.sha256(p["token"].encode()).hexdigest()); return {"ok": True, "_token": ""}

    def change_password(self, u, b, p):
        key = "pw:%d" % u["id"]; self.throttle(key)
        old = b.get("old")
        if not isinstance(old, str) or len(old) > 100 or not hmac.compare_digest(pw_hash(password(old), u["salt"]), u["pwhash"]):
            self.fail(key); raise Err("كلمة السر الحالية غير صحيحة", 403)
        salt = secrets.token_bytes(16)
        self.db.run("UPDATE users SET salt=?,pwhash=? WHERE id=?", salt, pw_hash(password(b.get("new")), salt), u["id"])
        self.db.run("DELETE FROM sessions WHERE user_id=?", u["id"])
        return {"ok": True, "_token": self.session(u["id"])}

    def catalog(self, u, b, p):
        owner = u["role"] == "owner"
        products = []
        for r in self.db.q("SELECT * FROM products WHERE active=1 ORDER BY name"):
            d = {"id": r["id"], "name": r["name"], "code": r["code"], "unit": r["unit"], "sell": r["sell"] / 100, "photo": r["photo"]}
            if owner: d["buy"] = r["buy"] / 100
            products.append(d)
        customers = [{"id": r["id"], "name": r["name"], "phone": r["phone"], "balance": r["bal"] / 100} for r in self.db.q(
            """SELECT c.*, COALESCE((SELECT SUM(total) FROM sales WHERE customer_id=c.id AND voided=0),0)
                 - COALESCE((SELECT SUM(amount) FROM payments WHERE customer_id=c.id),0) AS bal FROM customers c ORDER BY name""")]
        return {"products": products, "customers": customers, "settings": self.settings()}

    def product(self, u, b, p):
        pid = integer(b["id"], "السلعة") if b.get("id") is not None else None
        old = self.db.one("SELECT * FROM products WHERE id=?", pid) if pid else None
        if pid and not old: raise Err("السلعة غير موجودة", 404)
        if b.get("delete"):
            if not old: raise Err("السلعة غير موجودة", 404)
            self.db.run("UPDATE products SET active=0, code=NULL WHERE id=?", pid); return {"ok": True}
        name = text(b.get("name"), "اسم السلعة")
        unit = b.get("unit")
        if unit not in ("piece", "kg"): raise Err("وحدة البيع غير صحيحة")
        buy, sell = money(b.get("buy"), "ثمن الشراء", True), money(b.get("sell"), "ثمن البيع")
        code = text(b["code"], "الرمز", 1, 64) if b.get("code") else None
        photo = b.get("photo", old["photo"] if old else None) or None
        if photo is not None and (not isinstance(photo, str) or len(photo) > 80_000 or not re.fullmatch(r"data:image/jpeg;base64,[A-Za-z0-9+/]+=*", photo)):
            raise Err("الصورة غير مقبولة")
        if self.db.one("SELECT 1 FROM products WHERE active=1 AND name=? AND id IS NOT ?", name, pid): raise Err("توجد سلعة بهذا الاسم", 409)
        if code and self.db.one("SELECT 1 FROM products WHERE code=? AND id IS NOT ?", code, pid): raise Err("هذا الرمز مستعمل لسلعة أخرى", 409)
        now = int(time.time())
        if old:
            self.db.run("UPDATE products SET name=?,code=?,unit=?,buy=?,sell=?,photo=? WHERE id=?", name, code, unit, buy, sell, photo, pid)
        else:
            pid = self.db.run("INSERT INTO products(name,code,unit,buy,sell,photo) VALUES(?,?,?,?,?,?)", name, code, unit, buy, sell, photo)
        if not old or (old["buy"], old["sell"]) != (buy, sell):
            self.db.run("INSERT INTO prices(product_id,buy,sell,from_ts) VALUES(?,?,?,?)", pid, buy, sell, now if old else 0)
        if not code:  # كل سلعة بلا باركود تأخذ رمزاً داخلياً يمكن طبعه
            self.db.run("UPDATE products SET code=? WHERE id=?", f"M{pid:05d}-{secrets.token_hex(2)}", pid)
        return {"ok": True, "id": pid}

    def when(self, v):
        now = int(time.time())
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v): return now
        return int(v) if now - 30 * 86400 <= v <= now + 300 else now

    def sale(self, u, b, p):
        key = uid(b.get("uuid"))
        dup = self.db.one("SELECT id,total FROM sales WHERE uuid=?", key)
        if dup: return {"ok": True, "id": dup["id"], "total": dup["total"] / 100, "duplicate": True}
        ts = self.when(b.get("ts")); items = b.get("items") or []
        if not isinstance(items, list) or len(items) > 200: raise Err("قائمة السلع غير صحيحة")
        lines, total, cost, quick = [], 0, 0, 0
        for it in items:
            if not isinstance(it, dict): raise Err("سطر غير صحيح")
            pr = self.db.one("SELECT * FROM products WHERE id=?", integer(it.get("product_id"), "السلعة"))
            if not pr: raise Err("السلعة غير موجودة", 404)
            qty = scaled(it.get("qty"), "الكمية", 1000, hi=10_000)
            if pr["unit"] == "piece" and qty % 1000: raise Err(f"{pr['name']}: الكمية بالحبة يجب أن تكون عدداً صحيحاً")
            at = (self.db.one("SELECT * FROM prices WHERE product_id=? AND from_ts<=? ORDER BY from_ts DESC,id DESC", pr["id"], ts)
                  or self.db.one("SELECT * FROM prices WHERE product_id=? ORDER BY id", pr["id"]))
            price = at["sell"]
            if it.get("price") is not None:  # ثمن رآه العامل وهو بدون إنترنت: يُقبل فقط إن كان ثمناً حديثاً حقيقياً
                seen = money(it["price"], "الثمن")
                recent = {r["sell"] for r in self.db.q("SELECT sell FROM prices WHERE product_id=? AND from_ts>=? AND from_ts<=?", pr["id"], ts - 7 * 86400, ts)}
                if seen in recent: price = seen
            line_total, line_cost = (price * qty + 500) // 1000, (at["buy"] * qty + 500) // 1000
            total += line_total; cost += line_cost
            lines.append((pr["id"], pr["name"], qty, price, line_cost))
        if b.get("quick_amount") not in (None, ""):
            if not self.settings()["quick"]: raise Err("البيع السريع معطّل", 403)
            amt = money(b["quick_amount"]); quick = 1
            total += amt; cost += (amt * (100 - self.settings()["margin"]) + 50) // 100
            lines.append((None, "بيع سريع", 1000, amt, (amt * (100 - self.settings()["margin"]) + 50) // 100))
        if not lines: raise Err("السلة فارغة")
        cust = None
        if b.get("customer_id") is not None:
            cust = integer(b["customer_id"], "الزبون")
            if not self.db.one("SELECT 1 FROM customers WHERE id=?", cust): raise Err("الزبون غير موجود", 404)
        sid = self.db.run("INSERT INTO sales(uuid,user_id,customer_id,ts,day,total,cost,quick) VALUES(?,?,?,?,?,?,?,?)",
                          key, u["id"], cust, ts, date.fromtimestamp(ts).isoformat(), total, cost, quick)
        for l in lines: self.db.run("INSERT INTO sale_lines VALUES(?,?,?,?,?,?)", sid, *l)
        return {"ok": True, "id": sid, "total": total / 100}

    def sales(self, u, b, p):
        d = day_of(p["query"].get("day", date.today().isoformat())).isoformat()
        owner = u["role"] == "owner"
        rows = self.db.q("""SELECT s.*, u.name AS seller, c.name AS customer FROM sales s JOIN users u ON u.id=s.user_id
            LEFT JOIN customers c ON c.id=s.customer_id WHERE s.day=? AND (? OR s.user_id=?) ORDER BY s.ts DESC, s.id DESC""", d, owner, u["id"])
        out = []
        for s in rows:
            lines = self.db.q("SELECT name,qty,price FROM sale_lines WHERE sale_id=?", s["id"])
            x = {"id": s["id"], "ts": s["ts"], "seller": s["seller"], "customer": s["customer"], "total": s["total"] / 100, "voided": bool(s["voided"]),
                 "lines": [{"name": l["name"], "qty": l["qty"] / 1000, "price": l["price"] / 100} for l in lines]}
            if owner: x["profit"] = (s["total"] - s["cost"]) / 100
            out.append(x)
        return {"sales": out, "cash": sum(s["total"] for s in rows if not s["voided"] and s["customer_id"] is None) / 100}

    def void(self, u, b, p):
        s = self.db.one("SELECT * FROM sales WHERE id=?", integer(b.get("id"), "العملية"))
        if not s or (u["role"] != "owner" and s["user_id"] != u["id"]): raise Err("العملية غير موجودة", 404)
        if u["role"] != "owner" and time.time() - s["ts"] > 600: raise Err("مرّت 10 دقائق. اطلب من صاحب المحل إلغاءها", 403)
        self.db.run("UPDATE sales SET voided=1 WHERE id=?", s["id"]); return {"ok": True}

    def customer(self, u, b, p):
        name = text(b.get("name"), "اسم الزبون", 2, 40)
        phone = text(b.get("phone", ""), "الهاتف", 0, 20)
        if phone and not re.fullmatch(r"[0-9+ ]+", phone): raise Err("رقم الهاتف غير صحيح")
        r = self.db.one("SELECT id FROM customers WHERE name=?", name)
        if r: raise Err("يوجد زبون بهذا الاسم. أضف لقباً للتمييز", 409)
        return {"ok": True, "id": self.db.run("INSERT INTO customers(name,phone) VALUES(?,?)", name, phone)}

    def ledger(self, u, b, p):
        try: cid = int(p["query"].get("id", ""))
        except ValueError: raise Err("الزبون غير موجود", 404)
        c = self.db.one("SELECT * FROM customers WHERE id=?", cid) if 0 < cid < 2**53 else None
        if not c: raise Err("الزبون غير موجود", 404)
        rows = [{"ts": s["ts"], "type": "sale", "amount": s["total"] / 100} for s in self.db.q("SELECT ts,total FROM sales WHERE customer_id=? AND voided=0", cid)]
        rows += [{"ts": s["ts"], "type": "payment", "amount": s["amount"] / 100} for s in self.db.q("SELECT ts,amount FROM payments WHERE customer_id=?", cid)]
        return {"rows": sorted(rows, key=lambda r: -r["ts"])}

    def payment(self, u, b, p):
        key = uid(b.get("uuid"))
        if self.db.one("SELECT 1 FROM payments WHERE uuid=?", key): return {"ok": True, "duplicate": True}
        cid = integer(b.get("customer_id"), "الزبون")
        if not self.db.one("SELECT 1 FROM customers WHERE id=?", cid): raise Err("الزبون غير موجود", 404)
        amt = money(b.get("amount")); ts = self.when(b.get("ts"))
        bal = self.db.one("""SELECT COALESCE((SELECT SUM(total) FROM sales WHERE customer_id=? AND voided=0),0)
                            - COALESCE((SELECT SUM(amount) FROM payments WHERE customer_id=?),0)""", cid, cid)[0]
        if amt > bal: raise Err("المبلغ أكبر من الدَّين المتبقي")
        self.db.run("INSERT INTO payments(uuid,customer_id,user_id,ts,day,amount) VALUES(?,?,?,?,?,?)", key, cid, u["id"], ts, date.fromtimestamp(ts).isoformat(), amt)
        return {"ok": True}

    def spoil(self, u, b, p):
        if b.get("delete") is not None:
            if u["role"] != "owner": raise Err("هذا لصاحب المحل فقط", 403)
            self.db.run("UPDATE spoils SET deleted=1 WHERE id=?", integer(b["delete"], "السطر")); return {"ok": True}
        pr = self.db.one("SELECT * FROM products WHERE id=?", integer(b.get("product_id"), "السلعة"))
        if not pr: raise Err("السلعة غير موجودة", 404)
        qty = scaled(b.get("qty"), "الكمية", 1000, hi=10_000)
        if pr["unit"] == "piece" and qty % 1000: raise Err("الكمية بالحبة يجب أن تكون عدداً صحيحاً")
        self.db.run("INSERT INTO spoils(product_id,name,qty,loss,day,user_id) VALUES(?,?,?,?,?,?)",
                    pr["id"], pr["name"], qty, (pr["buy"] * qty + 500) // 1000, date.today().isoformat(), u["id"])
        return {"ok": True}

    def expense(self, u, b, p):
        if b.get("delete") is not None:
            self.db.run("UPDATE expenses SET deleted=1 WHERE id=?", integer(b["delete"], "المصروف")); return {"ok": True}
        if b.get("stop") is not None:
            self.db.run("UPDATE expenses SET stop=? WHERE id=?", date.today().isoformat(), integer(b["stop"], "المصروف")); return {"ok": True}
        kind, months = b.get("kind"), b.get("months")
        if kind not in EXPENSE_KINDS: raise Err("نوع المصروف غير صحيح")
        if isinstance(months, bool) or months not in (0, 1, 3, 12): raise Err("مدة المصروف غير صحيحة")
        self.db.run("INSERT INTO expenses(kind,label,amount,start,months,repeats) VALUES(?,?,?,?,?,?)", kind, text(b.get("label", ""), "الملاحظة", 0, 60),
                    money(b.get("amount")), day_of(b.get("start"), "تاريخ البداية").isoformat(), months, int(bool(b.get("repeats")) and months > 0))
        return {"ok": True}

    def expenses(self, u, b, p):
        return {"expenses": [{**dict(r), "amount": r["amount"] / 100} for r in self.db.q("SELECT * FROM expenses WHERE deleted=0 ORDER BY start DESC,id DESC")]}

    def report(self, u, b, p):
        m = p["query"].get("month", date.today().strftime("%Y-%m"))
        first = day_of(m + "-01", "الشهر"); today = date.today()
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        lo, hi = first.isoformat(), last.isoformat()
        sales = {r["day"]: r for r in self.db.q("""SELECT day, SUM(total) t, SUM(cost) c, SUM(CASE WHEN quick=1 THEN 1 ELSE 0 END) q,
            SUM(CASE WHEN customer_id IS NOT NULL THEN total ELSE 0 END) cr FROM sales WHERE voided=0 AND day BETWEEN ? AND ? GROUP BY day""", lo, hi)}
        spoils = dict(self.db.q("SELECT day,SUM(loss) FROM spoils WHERE deleted=0 AND day BETWEEN ? AND ? GROUP BY day", lo, hi))
        exps = self.db.q("SELECT * FROM expenses WHERE deleted=0")
        opened = self.db.one("""SELECT MIN(d) FROM (SELECT MIN(day) d FROM sales UNION ALL SELECT MIN(start) FROM expenses WHERE deleted=0
                                UNION ALL SELECT MIN(day) FROM spoils WHERE deleted=0)""")[0]
        days, tot = [], {"sales": 0, "gross": 0, "expenses": 0, "spoiled": 0, "net": 0, "credit": 0}
        d = first
        while d <= min(last, today):
            k = d.isoformat()
            if opened and k >= opened:
                s = sales.get(k); ex, est = day_expenses(exps, d)
                row = {"sales": s["t"] if s else 0, "gross": s["t"] - s["c"] if s else 0, "expenses": ex, "spoiled": spoils.get(k, 0), "credit": s["cr"] if s else 0}
                row["net"] = row["gross"] - row["expenses"] - row["spoiled"]
                for key in tot: tot[key] += row[key]
                days.append({"day": k, "estimated": est or bool(s and s["q"]), **{key: round(v) / 100 for key, v in row.items()}})
            d += timedelta(days=1)
        debt = self.db.one("""SELECT COALESCE((SELECT SUM(total) FROM sales WHERE customer_id IS NOT NULL AND voided=0),0)
                             - COALESCE((SELECT SUM(amount) FROM payments),0)""")[0]
        return {"month": m, "days": days[::-1], "total": {k: round(v) / 100 for k, v in tot.items()},
                "estimated": any(x["estimated"] for x in days), "debt": debt / 100,
                "spoils": [{"id": r["id"], "name": r["name"], "qty": r["qty"] / 1000, "loss": r["loss"] / 100, "day": r["day"]}
                           for r in self.db.q("SELECT * FROM spoils WHERE deleted=0 AND day BETWEEN ? AND ? ORDER BY id DESC", lo, hi)]}

    def users(self, u, b, p):
        return {"users": [{"id": r["id"], "name": r["name"], "role": r["role"], "active": bool(r["active"])} for r in self.db.q("SELECT * FROM users ORDER BY id")]}

    def user(self, u, b, p):
        if b.get("id") is not None:
            t = self.db.one("SELECT * FROM users WHERE id=? AND role='worker'", integer(b["id"], "العامل"))
            if not t: raise Err("العامل غير موجود", 404)
            if b.get("password"):
                salt = secrets.token_bytes(16)
                self.db.run("UPDATE users SET salt=?,pwhash=? WHERE id=?", salt, pw_hash(password(b["password"]), salt), t["id"])
            if "active" in b: self.db.run("UPDATE users SET active=? WHERE id=?", int(bool(b["active"])), t["id"])
            self.db.run("DELETE FROM sessions WHERE user_id=?", t["id"])
            return {"ok": True}
        name, salt = text(b.get("name"), "الاسم", 2, 30), secrets.token_bytes(16)
        if self.db.one("SELECT 1 FROM users WHERE name=?", name): raise Err("هذا الاسم مستعمل", 409)
        self.db.run("INSERT INTO users(name,role,salt,pwhash) VALUES(?,'worker',?,?)", name, salt, pw_hash(password(b.get("password")), salt))
        return {"ok": True}

    def save_settings(self, u, b, p):
        shop, cur = text(b.get("shop"), "اسم المحل", 1, 40), text(b.get("currency"), "العملة", 1, 12)
        margin = scaled(b.get("margin"), "الهامش", 1, True, hi=90)
        self.db.put("shop", shop); self.db.put("currency", cur); self.db.put("margin", margin); self.db.put("quick", "1" if b.get("quick") else "0")
        return {"ok": True}

    def backup(self, u, b, p):
        fd, tmp = tempfile.mkstemp(suffix=".db"); os.close(fd)
        try:
            dst = sqlite3.connect(tmp); self.db.con.backup(dst)
            dst.execute("DELETE FROM sessions"); dst.commit(); dst.execute("VACUUM"); dst.close()
            with open(tmp, "rb") as f: return {"_file": f.read()}
        finally: os.remove(tmp)

# (الطريقة، المسار) -> (الدالة، من يحق له)
ROUTES = {("GET", "/api/state"): ("state", None), ("POST", "/api/setup"): ("setup", None), ("POST", "/api/login"): ("login", None),
    ("POST", "/api/logout"): ("logout", "any"), ("POST", "/api/password"): ("change_password", "any"),
    ("GET", "/api/catalog"): ("catalog", "any"), ("POST", "/api/product"): ("product", "owner"),
    ("POST", "/api/sale"): ("sale", "any"), ("GET", "/api/sales"): ("sales", "any"), ("POST", "/api/void"): ("void", "any"),
    ("POST", "/api/customer"): ("customer", "any"), ("GET", "/api/ledger"): ("ledger", "any"), ("POST", "/api/payment"): ("payment", "any"),
    ("POST", "/api/spoil"): ("spoil", "any"), ("POST", "/api/expense"): ("expense", "owner"), ("GET", "/api/expenses"): ("expenses", "owner"),
    ("GET", "/api/report"): ("report", "owner"), ("GET", "/api/users"): ("users", "owner"), ("POST", "/api/user"): ("user", "owner"),
    ("POST", "/api/settings"): ("save_settings", "owner"), ("GET", "/api/backup"): ("backup", "owner")}

def make_handler(app, secure):
    class H(BaseHTTPRequestHandler):
        server_version, sys_version, timeout = "mahal", "", 20
        def log_message(self, *a): pass

        def send(self, status, body, ctype, extra=()):
            self.send_response(status)
            for k, v in [("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                         ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                         ("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"), *extra]:
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(body)

        def reply(self, status, obj, extra=()): self.send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8", "replace"), "application/json; charset=utf-8", extra)

        def do_GET(self): self.handle_one("GET")
        def do_POST(self): self.handle_one("POST")

        def handle_one(self, method):
            try:
                url = urlparse(self.path)
                if method == "GET" and url.path in STATIC:
                    name, ctype = STATIC[url.path]
                    with open(os.path.join(HERE, "static", name), "rb") as f: return self.send(200, f.read(), ctype + "; charset=utf-8")
                route = ROUTES.get((method, url.path))
                if not route: raise Err("غير موجود", 404)
                fn, need = route
                body = {}
                if method == "POST":
                    # حماية من الطلبات القادمة من مواقع أخرى
                    if self.headers.get("X-Mahal") != "1" or not self.headers.get("Content-Type", "").startswith("application/json"): raise Err("طلب مرفوض", 403)
                    n = self.headers.get("Content-Length", "")
                    if not n.isdigit() or int(n) > MAX_BODY: raise Err("حجم الطلب غير مقبول", 413)
                    try: body = json.loads(self.rfile.read(int(n)))
                    except (ValueError, RecursionError): raise Err("بيانات غير مقروءة")
                    if not isinstance(body, dict): raise Err("بيانات غير مقروءة")
                m = re.search(r"(?:^|;\s*)mahal=([A-Za-z0-9_-]+)", self.headers.get("Cookie", ""))
                token = m.group(1) if m else ""
                with app.db.lock:
                    user = app.user_for(token)
                    if need and not user: raise Err("سجّل الدخول من جديد", 401)
                    if need == "owner" and user["role"] != "owner": raise Err("هذا لصاحب المحل فقط", 403)
                    ctx = {"ip": self.client_address[0], "token": token, "query": {k: v[0] for k, v in parse_qs(url.query).items()}}
                    if method == "POST": app.db.con.execute("BEGIN IMMEDIATE")
                    try:
                        out = getattr(app, fn)(user, body, ctx)
                        if app.db.con.in_transaction: app.db.con.execute("COMMIT")
                    finally:
                        if app.db.con.in_transaction: app.db.con.execute("ROLLBACK")
                if "_file" in out:
                    return self.send(200, out["_file"], "application/octet-stream", [("Content-Disposition", f'attachment; filename="mahal-{date.today()}.db"')])
                extra = []
                if "_token" in out:
                    tok = out.pop("_token")
                    extra = [("Set-Cookie", f"mahal={tok}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_DAYS * 86400 if tok else 0}" + ("; Secure" if secure else ""))]
                self.reply(200, out, extra)
            except Err as e: self.reply(e.status, {"error": e.msg})
            except (BrokenPipeError, ConnectionError, TimeoutError): pass
            except Exception:
                import traceback; traceback.print_exc()
                self.reply(500, {"error": "خطأ داخلي في الخادم"})
    return H

def serve(db, host="127.0.0.1", port=8000, cert=None, key=None):
    app = App(db)
    srv = ThreadingHTTPServer((host, port), make_handler(app, bool(cert)))
    if cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    return app, srv

def reset_password(path, name):
    db = DB(path); u = db.one("SELECT id FROM users WHERE name=?", name)
    if not u: raise SystemExit("لا يوجد مستخدم بهذا الاسم")
    new, salt = f"{secrets.randbelow(10**8):08d}", secrets.token_bytes(16)
    db.run("UPDATE users SET salt=?,pwhash=?,active=1 WHERE id=?", salt, pw_hash(new, salt), u["id"])
    db.run("DELETE FROM sessions WHERE user_id=?", u["id"])
    print("كلمة السر الجديدة:", new)
    return new

if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--host", default="127.0.0.1", help="0.0.0.0 للسماح للهواتف على نفس الشبكة")
    a.add_argument("--port", type=int, default=8000); a.add_argument("--db", default=os.path.join(HERE, "mahal.db"))
    a.add_argument("--cert"); a.add_argument("--key")
    a.add_argument("--reset-password", metavar="NAME", help="كلمة سر جديدة لمستخدم نسيها")
    o = a.parse_args()
    if o.reset_password: reset_password(o.db, o.reset_password); raise SystemExit
    app, srv = serve(o.db, o.host, o.port, o.cert, o.key)
    print(f"Mahal: {'https' if o.cert else 'http'}://{'localhost' if o.host in ('127.0.0.1', '0.0.0.0') else o.host}:{o.port}", flush=True)
    if app.setup_code: print(f"Setup code / رمز الإعداد: {app.setup_code}", flush=True)
    srv.serve_forever()
