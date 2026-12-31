"""What a short is ABOUT: is the moment worth it, its title and its tags.

Tags are never cut out of the transcript. Gemini (free) names the subject and what people would really search for; without
it a small hand-made list of the channel's own subjects is used. Pieces of sentences ("güzeldi sonrasında", "kendi", "maaşımı
verdim") and YouTube suggestions made from such pieces ("güzeldir kabe yolları") cannot get in any more."""
import re
import time

from . import gemini
from .tags import clean_tag, fold, tags_len, tr_lower

LIMIT = 500

# the channel's own subjects: pattern on folded text (start of a word) -> what people search for
TOPICS = (
    (r"deadlift|squat|bench|antrenman|gym\b|spor salonu|fitness|plaka|calisthenics|biceps|triceps|bacak gunu",
     "spor vlog, antrenman, fitness, gym vlog, spor salonu, antrenman vlog, spor motivasyonu, fitness türkiye"),
    (r"diyet|kalori|protein|kilo ver|kilodan|kiloya",
     "diyet, kilo verme, fit beslenme, protein, diyet vlog, kilo verme süreci, sağlıklı beslenme, fit tarifler"),
    (r"yumurta|yemek|kahvalti|tarif|kofte|pirzola|mutfak|kefir|misir patlat|kuymak",
     "yemek vlog, yemek, mutfak vlog, pratik tarifler, ne yedim, kahvaltı, ev yemekleri"),
    (r"kedi", "kedi, kedi videoları, komik kedi, kedili vlog, evcil hayvan, kedi vlog"),
    (r"araba|direksiyon|vites|lastik|nissan|350z|bmw|honda|motor yag|check engine|sanayi",
     "araba, araba vlog, araba tutkusu, araba sevgisi, otomobil, araba videoları"),
    (r"motosiklet|x ?max|forza|scooter|mt ?25|mt ?07", "motosiklet, motovlog, scooter, motor vlog, motosiklet tutkusu"),
    (r"issiz|is gorusme|is basvuru|kovul|maas|istifa|mulakat",
     "işsizlik, iş arama, iş görüşmesi, işsiz vlog, iş hayatı, iş bulmak, işsiz kaldım"),
    (r"film|sinema|dizi|deadpool|nolan|odyssey|hathaway|oyuncu", "film, sinema, film önerisi, film sohbeti, film yorumu, sinema vlog"),
    (r"gumushane|sumela|trabzon|zigana|karadeniz|yayla|macka",
     "karadeniz, karadeniz gezisi, gümüşhane, trabzon, sümela manastırı, gezi vlog, yayla, karadeniz vlog"),
    (r"tatil|gezi|otel|ucak|teras|manzara|seyahat|yolculuk", "gezi vlog, gezi, seyahat, seyahat vlog, yolculuk vlog, gezilecek yerler"),
    (r"gta|playstation|ps5|oyun oyna|steam|konsol", "oyun, gta, oyun videoları, ps5, oyun vlog"),
    (r"tiras|sakal|berber|maske|cilt|sac kes", "erkek bakımı, kişisel bakım, cilt bakımı, tıraş, sakal, bakım rutini"),
    (r"osimhen|galatasaray|fenerbahce|besiktas|mac(i|ta|a)\b|futbol", "futbol, futbol sohbeti, maç, süper lig"),
    (r"kamera|cekim|kurgu|montaj|sd kart|sarj", "vlog çekmek, içerik üreticisi, youtuber olmak, kamera arkası, vlog nasıl çekilir"),
    (r"kitap|ders|universite|ogrenci|sinav", "öğrenci vlog, üniversite, ders çalışma, kitap, kitap önerisi"),
    (r"kahve", "kahve, kahve vlog, kahve keyfi, kahve tarifi"),
)

_JUNK = {fold(w) for w in """
ve ile ama ki da de mi mu bir bu su o ne icin gibi kadar daha cok az en var yok ben sen biz siz onlar kendi sonra once simdi
zaten yani iste hani sey neyse tamam evet hayir nedir nasil neden diye olan oldu olur etti dedi geldi gitti kalan geride cikti soyle boyle
oyle giderken hepsi biraz bana sana ona beni seni onu keske gereksinimleri acaba belki hala falan filan""".split()}
_LOOSE_END = {fold(w) for w in "ve ama ki da de mi mu bir bu şu için gibi kadar diye olan ile çok sonra önce sonrasında çekerken giderken".split()}


def clean_tags(tags, bad=()):
    """Drops empty, too long and broken tags; keeps the order."""
    bad = {tr_lower(b) for b in bad}
    out, seen = [], set()
    for t in tags or []:
        t = tr_lower(clean_tag(t)).strip(" .!?'’")
        words = [fold(w) for w in t.split()]
        if not words or t in seen or t in bad or len(t) < 2 or len(t) > 40 or len(words) > 4:
            continue
        if words[-1] in _LOOSE_END or all(w in _JUNK for w in words) or re.search(r"[?!:;…]", t):
            continue
        seen.add(t)
        out.append(t)
    return out


def topic_tags(text, title="", most=3):
    """Without AI: tags of the subjects that are clearly there (in the title, or said at least twice)."""
    head, said = fold(title), fold(text)
    found = []
    for pat, tags in TOPICS:
        rx = r"\b(?:" + pat + ")"
        n = 2 * len(re.findall(rx, head)) + len(re.findall(rx, said))
        if n >= 2:
            found.append((n, tags))
    lists = [[t.strip() for t in tags.split(",")] for _, tags in sorted(found, key=lambda x: -x[0])[:most]]
    return [lst[i] for i in range(12) for lst in lists if i < len(lst)]


def _ask(settings, prompt, schema, **more):
    """Nobody is there to press again on a Sunday: a busy or unreachable Gemini gets two more chances."""
    for wait in (15, 45, 0):
        try:
            return gemini.ask_json(settings, prompt, schema, **{"timeout": 75, **more})[0]
        except gemini.GeminiError as e:
            if not wait or e.kind in ("key", "quota", "gone", "off"):
                raise
            time.sleep(wait)


_ORDER = {"type": "OBJECT", "required": ["items"], "properties": {"items": {"type": "ARRAY", "items": {
    "type": "OBJECT", "required": ["id", "score", "clear"], "properties": {
        "id": {"type": "INTEGER"}, "score": {"type": "INTEGER"}, "clear": {"type": "BOOLEAN"}, "why": {"type": "STRING"}}}}}}


def judge(settings, texts, video_title="", what=()):
    """A second, strict look at the moments that were picked. -> {index: score 1-10} of the ones a stranger understands,
    or None when there is no AI to ask."""
    if not texts or not gemini.ai_ready(settings):
        return None
    seen = lambda i: f"\n(Videoda olan: {what[i]})" if i < len(what) and what[i] else ""
    lines = "\n\n".join(f"[{i}] {t[:1500]}{seen(i)}" for i, t in enumerate(texts))
    prompt = (
        "Sen sert bir YouTube Shorts editörüsün. Aşağıda bir Türkçe günlük vlogdan seçilmiş klip adaylarının konuşma metinleri var"
        + (f" (vlogun adı: {video_title})" if video_title else "") + ". Metinler otomatik yazıldı, küçük yazım hatalarını önemseme.\n"
        "Kanalı hiç tanımayan, akışta kaydıran birini düşün ve her adayı puanla:\n"
        "- clear: yalnızca bu metni duyan biri konunun ne olduğunu anlıyor mu? Konu ortadan başlıyorsa, 'bu/şu/o' neyi anlattığı belli "
        "değilse, kopuk cümlelerden oluşuyorsa false.\n"
        "- score 1-10: gerçekten ÖNE ÇIKAN bir an mı? 8-10: net bir olay, komik bir durum, itiraf, şaşırtıcı ya da çok tanıdık bir düşünce; "
        "ilk cümle durduruyor ve bir sonuca varıyor. 5-7: idare eder. 1-4: sıradan geçiş konuşması, selamlama, boş sohbet.\n"
        "- Önemsiz anlık ayrıntılar (burnunda bir şey var, saçım nasıl, ışık kötü, kamera kaydı mı) komik bir olaya dönüşmüyorsa en çok 4 alır.\n"
        "Kibar olma, çoğu aday 8'i hak etmez.\n\nAdaylar:\n" + lines)
    obj = _ask(settings, prompt, _ORDER)
    out = {}
    for it in (obj or {}).get("items") or []:
        try:
            i = int(it["id"])
            if 0 <= i < len(texts) and it.get("clear"):
                out[i] = max(1, min(10, int(it["score"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def video_part(video_id):
    return {"file_data": {"file_uri": f"https://www.youtube.com/watch?v={video_id}"}}


def _clock(text):
    """'1:02:03', '12:34' or 754.5 -> seconds."""
    try:
        t = 0.0
        for p in str(text).strip().split(":"):
            t = t * 60 + float(p)
        return t
    except ValueError:
        return None


_WATCH = {"type": "OBJECT", "required": ["clips"], "properties": {"clips": {"type": "ARRAY", "items": {
    "type": "OBJECT", "required": ["start", "end", "title", "score", "what"], "properties": {
        "start": {"type": "STRING"}, "end": {"type": "STRING"}, "what": {"type": "STRING"}, "why": {"type": "STRING"},
        "title": {"type": "STRING"}, "score": {"type": "INTEGER"}}}}}}


def watch(settings, video_id, title, duration, n, min_len, max_len, lesson="", used=()):
    """Gemini watches the public vlog itself (picture and sound, free) and names its best moments.
    -> [{start, end, title, score, reason}] in seconds, best first; None when there is no AI."""
    if not gemini.ai_ready(settings):
        return None
    clock = lambda s: f"{int(s) // 60:02d}:{int(s) % 60:02d}"
    prompt = (
        f"Bu Türkçe günlük vlogu ('{title}', {clock(duration)}) baştan sona İZLE ve DİNLE. Sen YouTube Shorts kurgucususun. "
        f"Vlogdan tek başına izlenecek EN İYİ {n} anı seç; yeterince iyi an yoksa daha az ver.\n"
        "İyi an nedir: bir OLAY, bir TEPKİ, komik bir durum, içten bir itiraf ya da net bir fikir; bir başı ve bir sonucu var. "
        "Görüntüde bir şey oluyorsa (yüz ifadesi, şaşkınlık, düşme, yemek, hayvan, araç) daha değerli.\n"
        "Seçme: selamlama, 'şimdi şunu yapacağım', yol ve geçiş görüntüsü, ne anlatıldığı belirsiz konuşma, müzikli montaj, "
        "sessiz bölüm, önemsiz ayrıntı (burnumda bir şey var, ışık kötü).\n"
        f"- Her an {min_len:.0f}-{max_len:.0f} saniye. İlk cümle merak uyandıran yerden başlasın, cümle ortasında başlama ve bitirme.\n"
        "- Kanalı hiç bilmeyen biri ilk 3 saniyede konuyu anlasın.\n"
        "- start, end: DAKİKA:SANİYE (örn. 04:37), videodaki gerçek zaman.\n"
        "- what: o anda ne oluyor ve ne anlatılıyor, 1-2 düz cümle.\n"
        "- title: konuyu somut söyleyen, konuşma dilinde kısa başlık (örn. 'Nasıl işsiz kaldım?', '3 plaka neden kalkmadı').\n"
        "- score: 1-10, dürüst ol; 8 ve üstü gerçekten durup izletecek anlar.\n"
        + (f"\nBu kanalda ne tuttu (yön versin, birebir kopyalama):\n{lesson}\n" if lesson else "")
        + ("\nBu aralıklar daha önce kullanıldı, seçme: " + ", ".join(f"{clock(a)}-{clock(b)}" for a, b in used) + "\n" if used else ""))
    obj = _ask(settings, prompt, _WATCH, parts=[video_part(video_id)], low_res=True, timeout=300)
    out = []
    for it in (obj or {}).get("clips") or []:
        a, b = _clock(it.get("start")), _clock(it.get("end"))
        if a is None or b is None or not 0 <= a < b <= duration + 5 or b - a < 5:
            continue
        out.append({"start": a, "end": min(b, duration), "title": it.get("title") or "", "score": it.get("score") or 5,
                    "reason": str(it.get("what") or "")[:400]})
    return sorted(out, key=lambda x: -int(x["score"]))


_LESSON = {"type": "OBJECT", "required": ["lesson"], "properties": {"lesson": {"type": "STRING"}}}


def study(settings, best, weak=()):
    """Watches the channel's most watched Shorts and writes down, briefly, what they have in common."""
    if not best or not gemini.ai_ready(settings):
        return ""
    row = lambda r: f"- {r['title']}: {r['views']} izlenme, {r['likes']} beğeni, {r['age']:.0f} günlük, {r.get('sec', 0)} sn"
    prompt = (
        "Ekteki videolar küçük bir Türkçe vlog kanalının EN ÇOK izlenen Shorts'ları (sırayla):\n" + "\n".join(row(r) for r in best[:3])
        + ("\n\nEn az izlenenler (yalnızca başlık):\n" + "\n".join(row(r) for r in weak) if weak else "")
        + "\n\nVideoları izle. Yeni klip seçecek kişiye en çok 6 kısa madde yaz (lesson): hangi KONULAR, nasıl bir AÇILIŞ, hangi duygu ve "
          "tempo, ne uzunluk izlenmiş; en az izlenenlerden farkı ne? Videoda gerçekten gördüğünü yaz. Sayılar küçük, kesin konuşma; "
          "bir şey belli değilse yazma.")
    obj = _ask(settings, prompt, _LESSON, parts=[video_part(r["id"]) for r in best[:3]], low_res=True, timeout=240)
    return str((obj or {}).get("lesson") or "").strip()[:1500]


_PACK = {"type": "OBJECT", "required": ["topic", "title", "tags"], "properties": {
    "topic": {"type": "STRING"}, "title": {"type": "STRING"}, "hashtag": {"type": "STRING"}, "tags": {"type": "ARRAY", "items": {"type": "STRING"}}}}


def package(settings, text, video_title="", learned=None, top=(), about=""):
    """Title and tags for one finished short -> {"topic", "title", "tags"}; None when there is no AI to ask."""
    if not text.strip() or not gemini.ai_ready(settings):
        return None
    ln = learned or {}
    pairs = "\n".join(f"  - öneri: {a}  ->  onun yazdığı: {b}" for a, b in (ln.get("titles") or [])[-14:])
    added, bad = ", ".join((ln.get("added") or [])[-40:]), ", ".join((ln.get("bad") or [])[-60:])
    prompt = (
        "Türkçe günlük vlog kanalı için bir YouTube Shorts klibine başlık ve etiket yaz.\n\n"
        f"Klibin alındığı vlog: {video_title}\nKlipteki konuşma: {text[:2500]}\n"
        + (f"Klipte olan: {about}\n" if about else "") + "\n"
        "ÖNCE konuyu bul (topic): klip NEYLE ilgili? 2-6 kelime (örn. 'iş görüşmesinden ret almak', 'Nissan 350Z görmek').\n\n"
        "BAŞLIK (title):\n"
        "- Konuyu SOMUT bir kelimeyle söylesin (ne, kim, nerede), yanında duygu, espri ya da merak olsun. 2-7 kelime, en çok 45 karakter.\n"
        "- Konuşma dilinde, birinci ağızdan ve samimi. 'Çok güzel', 'Ne oldu?', 'Değil mi?', 'Şöyle bir mevzu var' gibi hiçbir şey "
        "anlatmayan başlık YASAK. Klipte olmayan bir şeyi vaat etme. Emoji ve ünlem yok.\n"
        "- İyi örnekler: 'Nasıl işsiz kaldım?', 'Diyet yapmak çok zor', '3 plaka neden kalkmadı', '15 dk ATV için bu para mı?', "
        "'Bir hafta yoktuk özlemedin mi'.\n"
        + (f"- Kanal sahibi önceki önerileri şöyle düzeltti, onun tarzını öğren:\n{pairs}\n" if pairs else "")
        + (("- Kanalda en çok izlenenler: " + "; ".join(x.get("title", "") for x in top) + "\n") if top else "") +
        "\nHASHTAG (hashtag): konuyu anlatan TEK, yaygın, bitişik yazılan kelime (örn. işgörüşmesi, nissan350z, kedi, deadlift). # koyma.\n"
        "\nETİKETLER (tags), 6-14 tane (konu darsa az yaz, sayıyı doldurmak için uydurma; gerisini araç tamamlıyor):\n"
        "- Her etiket, bu KONUYU merak eden birinin YouTube arama kutusuna yazacağı bir şey olsun: 1-4 kelimelik isimler "
        "(örn. konu 350Z ise: nissan 350z, 350z, nissan 350z türkiye, spor araba, araba tutkusu; konu iş görüşmesi ise: iş görüşmesi, "
        "iş başvurusu, işsizlik, iş bulmak, mülakat).\n"
        "- Konuşmadan cümle parçası, çekimli fiil, bağlaç, tek başına anlamsız kelime ALMA (YASAK örnekler: 'giderken', 'kendi', "
        "'maaşımı verdim', 'güzeldi sonrasında', 'şöyle', 'kalan'). Yanlış duyulmuş, anlamı olmayan kelimeleri kullanma.\n"
        "- Klipte adı geçen gerçek kişi, marka, film, yer, araç varsa ekle. Konuyla ilgisi olmayan popüler etiket ekleme.\n"
        "- 'vlog', 'shorts', 'keşfet', 'samimi sohbet', 'eğlenceli anlar', 'youtube türkiye' gibi HER videoya uyan genel etiketleri yazma, "
        "onlar ayrıca ekleniyor. Yazım hatası olan etiket yazma.\n"
        + (f"- Kanal sahibinin elle eklediği iyi örnekler: {added}\n" if added else "")
        + (f"- Kanal sahibinin SİLDİĞİ kötü etiketler, benzerlerini yazma: {bad}\n" if bad else ""))
    obj = _ask(settings, prompt, _PACK)
    title = " ".join(str((obj or {}).get("title") or "").split()).strip(" .\"'“”")
    return {"topic": str((obj or {}).get("topic") or "").strip()[:80], "title": title[:70],
            "hashtag": re.sub(r"\W", "", tr_lower(str((obj or {}).get("hashtag") or "")))[:24],
            "tags": clean_tags((obj or {}).get("tags"), ln.get("bad") or ())[:18]}


def tag_list(own, fixed=(), general="", pool="", bad=()):
    """fixed (the channel's usual tags) + this clip's subject + general vlog/Shorts tags, up to YouTube's 500 characters."""
    out, seen = [], set()
    ban = {tr_lower(b) for b in bad}
    for group in (fixed, own, re.split(r"[,\n;]", general or ""), re.split(r"[,\n;]", pool or "")):
        for t in group:
            t = clean_tag(t)
            k = tr_lower(t)
            if t and k not in seen and not (group is own and k in ban) and tags_len(out + [t]) <= LIMIT:
                seen.add(k)
                out.append(t)
    return out


def learn(store, uploads, items):
    """Compare what the tool sent with what is on YouTube now: titles the user rewrote, tags he removed or added.
    store: {"titles": [[ours, his]], "bad": [...], "added": [...]} (changed in place)."""
    now = {v.get("id"): v.get("snippet") or {} for v in items or []}
    titles = {a: b for a, b in store.get("titles") or []}
    bad, added = list(store.get("bad") or []), list(store.get("added") or [])
    for u in uploads:
        sn = now.get(u.get("yt_id"))
        if not sn:
            continue
        his = (sn.get("title") or "").strip()
        if his and tr_lower(his) != tr_lower(u.get("title") or ""):
            titles.pop(u["title"], None)
            titles[u["title"]] = his
        sent, have = [tr_lower(t) for t in u.get("tags") or []], [tr_lower(t) for t in sn.get("tags") or []]
        if sent and have:
            bad += [t for t in sent if t not in have and t not in bad]
            added += [t for t in have if t not in sent and t not in added]
    store["titles"] = [list(x) for x in titles.items()][-40:]
    store["added"] = [t for t in added][-120:]
    store["bad"] = [t for t in bad if t not in set(store["added"])][-300:]
    return store
