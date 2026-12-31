"""Optional Gemini helper.

The whole tool works without it (free, offline, no limits). Gemini is only a bonus, so every problem here
(quota used up, model removed, bad key, no internet) is turned into a short Turkish message and the caller
falls back to the local method. Free-tier quotas are per model, so on "quota" we try the next model; when
all are used up Gemini is paused for a while instead of being hammered.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

PREFERRED = ["gemini-flash-latest", "gemini-flash-lite-latest"]
LEGACY = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
PAUSE_QUOTA = 30 * 60
PAUSE_GONE = 10 * 60


def classify(code, msg):
    low = (msg or "").lower()
    if code == 429 or "quota" in low or "resource_exhausted" in low or "rate limit" in low:
        return "quota"
    if code in (401, 403) or "api key" in low or "api_key" in low or "permission denied" in low:
        return "key"
    if code == 404 or "no longer available" in low or "is not found" in low or "not supported" in low:
        return "gone"
    if code in (500, 502, 503, 504):
        return "server"
    if code == 0 and "bağlanılamadı" in low:
        return "net"
    return "other"


class GeminiError(Exception):
    def __init__(self, code, msg, kind=None):
        super().__init__(msg)
        self.code = code
        self.kind = kind or classify(code, str(msg))


_ST = {"until": 0.0, "why": "", "key": "", "models": None, "models_t": 0.0, "bad": set()}


def _base():
    return os.environ.get("KLIP_GEMINI_BASE") or "https://generativelanguage.googleapis.com/v1beta/models"


def _sync_key(key):
    if _ST["key"] != key:                       # a new key starts clean
        _ST.update(until=0.0, why="", key=key, models=None, models_t=0.0, bad=set())


def pause(seconds, why):
    _ST["until"] = time.time() + seconds
    _ST["why"] = why


def ai_ready(settings):
    """True when Gemini may be used right now."""
    if not settings.get("use_ai", True):
        return False
    key = (settings.get("gemini_key") or "").strip()
    if not key:
        return False
    _sync_key(key)
    return time.time() >= _ST["until"]


def ai_status(settings):
    key = (settings.get("gemini_key") or "").strip()
    if not settings.get("use_ai", True):
        return {"state": "off", "text": "Gemini kapalı: her şey sadece bu bilgisayarda, ücretsiz çalışıyor."}
    if not key:
        return {"state": "nokey", "text": "Gemini yok: her şey bu bilgisayarda, ücretsiz çalışıyor."}
    _sync_key(key)
    if time.time() < _ST["until"]:
        return {"state": "paused", "text": "Gemini şu an kullanılamıyor (" + _ST["why"] +
                "). Ücretsiz yerel yöntem kullanılıyor; Gemini bir süre sonra kendiliğinden tekrar denenir."}
    return {"state": "ok", "text": "Gemini hazır. Hakkı dolarsa kendiliğinden ücretsiz yerel yönteme geçilir."}


def explain(e):
    k = getattr(e, "kind", "other")
    if k == "quota":
        return "Gemini'nin ücretsiz kullanım hakkı şu an dolmuş (genelde ertesi gün yenilenir)"
    if k == "key":
        return "Gemini anahtarı geçersiz ya da reddedildi"
    if k == "gone":
        return "Gemini'de kullanılabilir model bulunamadı"
    if k == "net":
        return "Gemini'ye bağlanılamadı"
    if k == "off":
        return "Gemini kapalı"
    return "Gemini yanıt vermedi: " + str(e)[:120]


def _http(url, body, key, timeout):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise GeminiError(e.code, msg or f"HTTP {e.code}")
    except urllib.error.URLError as e:
        raise GeminiError(0, f"Gemini'ye bağlanılamadı: {e.reason}", "net")
    except TimeoutError:
        raise GeminiError(0, "Gemini çok yavaş, yanıt gelmedi.", "slow")
    except OSError as e:
        raise GeminiError(0, f"Gemini'ye bağlanılamadı: {e}", "net")


def _discover(key):
    """Names of the stable Gemini flash models this key may use, best first (cached)."""
    if _ST["models"] is not None and time.time() - _ST["models_t"] < 1800:
        return _ST["models"]
    names = []
    try:
        data = _http(_base() + "?pageSize=200", None, key, 20)
        for m in data.get("models", []):
            n = str(m.get("name", "")).split("/", 1)[-1]
            if "generateContent" not in (m.get("supportedGenerationMethods") or ["generateContent"]):
                continue
            mt = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-flash(-lite)?", n)
            if mt:
                names.append((bool(mt.group(2)), -float(mt.group(1)), n))
        names = [n for _, _, n in sorted(names)]       # flash before flash-lite, newest first
    except GeminiError:
        names = []
    _ST["models"], _ST["models_t"] = names, time.time()
    return names


def _candidates(key, settings):
    found = _discover(key)
    pref = []
    mine = (settings.get("gemini_model") or "").strip()
    for m in [mine] + PREFERRED + found[:3] + [n for n in found if "lite" in n][:2] + LEGACY:
        if not m or m in pref or m in _ST["bad"]:
            continue
        if found and not m.endswith("-latest") and m not in found:
            continue                                   # known to be gone
        pref.append(m)
    return pref[:6]


def _text_of(data):
    cands = data.get("candidates") or []
    if not cands:
        raise ValueError("Gemini boş yanıt verdi.")
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", text)


def ask_json(settings, prompt, schema, timeout=90, parts=None, low_res=False):
    """Structured call. Returns (parsed json, model). Raises GeminiError (kind: quota/key/gone/net/off/other)."""
    if not ai_ready(settings):
        raise GeminiError(0, "Gemini kapalı ya da şu an duraklatıldı.", "off")
    key = settings["gemini_key"].strip()
    quota = gone = slow = 0
    last = None
    for m in _candidates(key, settings):
        for use_schema in (True, False):
            cfg = {"temperature": 0.4, "responseMimeType": "application/json"}
            if use_schema:
                cfg["responseSchema"] = schema
            if low_res:                                    # enough to see what happens, a third of the free allowance
                cfg["mediaResolution"] = "MEDIA_RESOLUTION_LOW"
            body = {"contents": [{"role": "user", "parts": [*(parts or []), {"text": prompt}]}], "generationConfig": cfg}
            try:
                data = _http(f"{_base()}/{m}:generateContent", body, key, timeout)
                return json.loads(_text_of(data)), m
            except GeminiError as e:
                last = e
                low = str(e).lower()
                if e.kind == "key":
                    pause(24 * 3600, "anahtar geçersiz")
                    raise
                if e.kind == "net":
                    raise
                if e.kind == "slow":                       # this model is busy: try the next one, but not for ever
                    slow += 1
                    if slow >= 3:
                        raise
                    break
                if e.kind == "quota":
                    quota += 1
                    break                                  # other models have their own quota
                if e.kind == "gone":
                    gone += 1
                    _ST["bad"].add(m)
                    break
                if e.code == 400 and use_schema and "schema" in low:
                    continue
                if e.kind == "server":
                    time.sleep(1.5)
                    continue
                break
            except (ValueError, KeyError) as e:
                last = GeminiError(0, f"Gemini yanıtı okunamadı: {e}", "other")
                continue
    if quota:
        pause(PAUSE_QUOTA, "ücretsiz hak dolmuş")
        raise GeminiError(429, "Gemini ücretsiz kullanım hakkı doldu.", "quota")
    if gone and not last.kind == "other":
        pause(PAUSE_GONE, "model bulunamadı")
        raise GeminiError(404, "Kullanılabilir Gemini modeli bulunamadı.", "gone")
    raise last or GeminiError(0, "Gemini yanıt vermedi.", "other")
