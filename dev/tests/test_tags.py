"""v0.9.0 tag engine: counting rule, 500 limit, relevance, offline fallback, suggestion parsing, HTTP path."""
import sys, os, json, random, threading, http.server, urllib.parse as up
sys.path.insert(0, "/home/claude/KlipAtolyesi")
from app import tags as T
FAIL = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else x)
    if not c: FAIL.append(n)

# ---- counting rule (YouTube Data API: commas count, a tag with a space counts as quoted = +2)
check("empty list = 0", T.tags_len([]) == 0)
check("one tag = its length", T.tags_len(["abc"]) == 3)
check("two tags: lengths + 1 comma", T.tags_len(["abc", "de"]) == 6)
check("space tag costs 2 more (quotes)", T.tags_len(["a b", "c"]) == 3 + 2 + 1 + 1, T.tags_len(["a b", "c"]))
check("6 tags without spaces: letters + 5 commas", T.tags_len(["x" * 14, "x" * 15, "x" * 14, "x" * 15, "x" * 14, "x" * 15]) == 87 + 5)

# ---- parsing
check("parse: commas/newlines/semicolons, # dropped, case-insensitive dupes dropped", T.parse_text("Vlog, #günlük, vlog\nyeni ;  ") == ["Vlog", "günlük", "yeni"], T.parse_text("Vlog, #günlük, vlog\nyeni ;  "))
check("parse: < > and quotes removed", T.parse_text('<b>a</b>, "x y"') == ["b a /b", "x y"], T.parse_text('<b>a</b>, "x y"'))
check("fold/tr_lower", T.fold("İSTANBUL ŞEHİR Işık") == "istanbul sehir isik" and T.tr_lower("IŞIK") == "ışık", (T.fold("İSTANBUL ŞEHİR Işık"), T.tr_lower("IŞIK")))
check("suggest JSON shape", T.parse_suggest(b'["q",["a b","c"]]') == ["a b", "c"])
check("suggest JSONP shape", T.parse_suggest('window.google.ac.h(["q",[["günlük vlog",0],["yemek",0]],{}])') == ["günlük vlog", "yemek"], T.parse_suggest('window.google.ac.h(["q",[["günlük vlog",0],["yemek",0]],{}])'))
check("suggest cp1254 bytes decode", T.parse_suggest('["q",["günlük vlog"]]'.encode("cp1254")) == ["günlük vlog"])
try: T.parse_suggest(b"<html>blocked</html>"); ok = False
except Exception: ok = True
check("garbage response raises (counted as failure)", ok)

# ---- a realistic clip
WORDS = ("Bugün annemin harçlık taktiği hâlâ işe yarıyor mu diye denedim. Harçlık taktiği şöyle, her hafta harçlık veriyordu "
         "ve ben harçlık biriktiriyordum. Annem gerçekten çok akıllı. Harçlık taktiği süper. Kumbara da aldık.").split()
TITLE = "annemin harçlık taktiği hâlâ işe yarıyor"; DESC = "Annemin taktiği #vlog #harçlık"
def fake(url):
    q = up.unquote(url.split("q=")[1])
    if q == "harçlık": return json.dumps([q, ["harçlık ne kadar olmalı", "harçlık biriktirme", "iphone 17 fiyat", "harçlık zammı yaş"]]).encode()
    if q == "harçlık taktiği": return json.dumps([q, ["harçlık taktiği", "harçlık taktikleri çocuk", "bitcoin nasıl alınır"]]).encode()
    return json.dumps([q, []]).encode()
sug = T.Suggester(fetch=fake, delay=0)
r = T.make(WORDS, TITLE, DESC, "Furkan Kara, shorts", sug)
tg = r["tags"]; print(tg)
check("fixed tags come first, in order", tg[:2] == ["Furkan Kara", "shorts"], tg[:3])
check("within 500 by the API rule", T.tags_len(tg) <= 500 and r["chars"] == T.tags_len(tg), r["chars"])
check("real searches that fit the clip are used", "harçlık ne kadar olmalı" in tg and "harçlık biriktirme" in tg, tg)
check("searches unrelated to the clip are NOT used", not any(x in " ".join(tg) for x in ("iphone", "bitcoin")), tg)
check("mode online, source labels present", r["mode"] == "online" and r["src"]["Furkan Kara"] == "sabit" and "arama" in r["src"].values(), (r["mode"], r["src"]))
keys = T.content_keys(WORDS, TITLE, DESC)
bad = [t for t in tg if r["src"][t] in ("klip", "arama") and not ({f[:5] for f, _, _ in T.tokens(t)} & keys)]
check("every clip/search tag is about the clip (shares a word stem with its content)", not bad, bad)
check("no near-duplicate pairs (stuffing)", not any(T._near_dup(a, b) for i, a in enumerate(tg) for b in tg[i + 1:] if r["src"][a] != "yazım" and r["src"][b] != "yazım"), tg)
check("Turkish-character-free spelling added for short tags", "harclik taktigi" in tg and r["src"]["harclik taktigi"] == "yazım", tg)
check("at most 15 + 3 spelling variants", len(tg) <= 18, len(tg))
check("generated tags are short (<=30)", all(len(t) <= 30 for t in tg if r["src"][t] != "sabit"), [t for t in tg if len(t) > 30])

# ---- suggestions that add the same extra word to every query must not flood the list
def fk2(url):
    q = up.unquote(url.split("q=")[1]); return json.dumps([q, [q + " tarifi", q + " nasıl yapılır", q + " fikirleri"]]).encode()
r6 = T.make("kahvaltı sofrası hazırladım kahvaltı sofrası güzel simit aldım simit taze çay demledim çay güzel kahvaltı sofrası".split(), "kahvaltı sofrası hazır", "", "", T.Suggester(fetch=fk2, delay=0))
cnt = lambda st: sum(1 for x in r6["tags"] if st in {w[:5] for w in T.fold(x).split()})
check("same extra word is not repeated over many tags", cnt("tarif") <= 1 and cnt("yapil") <= 1 and cnt("fikir") <= 1, r6["tags"])
rk = T.parse_text("harçlık, harclik, Harçlık")
check("spelling variants survive a save/parse round trip", rk == ["harçlık", "harclik"], rk)

# ---- offline / failing network: 2 failures then stops asking, still gives tags
calls = []
def boom(url): calls.append(url); raise OSError("no network")
s2 = T.Suggester(fetch=boom, delay=0)
r2 = T.make(WORDS, TITLE, DESC, "shorts", s2)
check("offline: stops asking after 2 failures", len(calls) == 2 and r2["mode"] == "offline", (len(calls), r2["mode"]))
check("offline: still gives tags from the clip (title/speech), fixed first", r2["tags"][0] == "shorts" and "harçlık taktiği" in r2["tags"] and not any(v == "arama" for v in r2["src"].values()), r2["tags"])
r3 = T.make(WORDS, TITLE, DESC, "shorts", None)
check("no suggester -> mode 'yok', same quality from speech", r3["mode"] == "yok" and "harçlık taktiği" in r3["tags"])
r4 = T.make([], "", "", "kanal adı, shorts", None)
check("empty clip: only the fixed tags", r4["tags"] == ["kanal adı", "shorts"], r4["tags"])
r5 = T.make(WORDS, TITLE, DESC, "a<b>, #c, d,e", None)
check("fixed tags are sanitized (# < > ,)", all(not any(ch in t for ch in '#<>,"') for t in r5["tags"]), r5["tags"])

# ---- the limit is never exceeded, whatever comes in (fuzz)
rnd = random.Random(7)
pool = ["çocukluk", "kahvaltı", "İstanbul", "yolculuk", "sohbet", "arkadaşlarla", "güzel", "film", "müzik", "şarkı", "maç", "alışveriş",
        "yemek", "tarif", "telefon", "kamera", "spor", "antrenman", "kitap", "okul", "ders", "sınav", "çalışma", "uyku", "rutin", "sabah", "akşam"]
over = 0; many = 0
for k in range(250):
    ws = [rnd.choice(pool) + rnd.choice(["", ",", ".", ""]) for _ in range(rnd.randint(0, 120))]
    title = " ".join(rnd.choice(pool) for _ in range(rnd.randint(0, 7)))
    seeds = ", ".join("x" * rnd.randint(1, 60) for _ in range(rnd.randint(0, 12)))
    lim = rnd.choice([500, 500, 120, 60, 30])
    def fk(url):
        q = up.unquote(url.split("q=")[1]); return json.dumps([q, [q + " " + w for w in rnd.sample(pool, 5)]]).encode()
    rr = T.make(ws, title, "", seeds, T.Suggester(fetch=fk, delay=0), limit=lim)
    if T.tags_len(rr["tags"]) > lim: over += 1
    if len(rr["tags"]) > 18 + 12: many += 1
check("250 random clips x random fixed tags x random limits: never over the limit", over == 0, over)
check("tag count stays sane", many == 0, many)
# a fixed list that alone is too long is cut at the limit, not allowed to overflow
long_seeds = ", ".join(f"etiket numarasi {i}" for i in range(80))
rl = T.make(WORDS, TITLE, "", long_seeds, None)
check("huge fixed list is cut to <=500", T.tags_len(rl["tags"]) <= 500 and len(rl["tags"]) >= 5, T.tags_len(rl["tags"]))

# ---- real HTTP path (local fake endpoint, env override), incl. cache and non-UTF8 reply
hits = []
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        hits.append(self.path); q = up.parse_qs(up.urlparse(self.path).query)
        body = json.dumps([q["q"][0], [q["q"][0] + " günlük"]]).encode("cp1254")
        self.send_response(200); self.send_header("Content-Type", "application/json; charset=ISO-8859-9"); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["KLIP_SUGGEST_URL"] = f"http://127.0.0.1:{srv.server_port}/complete/search"
s3 = T.Suggester(delay=0)
a = s3.get("harçlık"); b = s3.get("HARÇLIK")
check("HTTP: query sent with ds=yt, hl=tr, UTF-8 encoded", len(hits) == 1 and "ds=yt" in hits[0] and "hl=tr" in hits[0] and "har%C3%A7l%C4%B1k" in hits[0], hits)
check("HTTP: cp1254 reply decoded", a == ["harçlık günlük"], a)
check("cache: same query (any case) not asked twice", len(hits) == 1 and b == a, len(hits))
srv.shutdown()
print("ALL PASS" if not FAIL else f"FAILS: {FAIL}")
sys.exit(1 if FAIL else 0)
