"""YouTube Data API, only what the automatic mode needs: sign in once (stays on this computer), upload a video as PRIVATE.

No Google libraries: plain urllib. The OAuth client file (client.json, type "Desktop app") is made by the user in Google Cloud
(free, see OTOMATIK-KURULUM.txt) and kept in veri/youtube/. Tokens are stored next to it and never leave the computer.
"""
import base64
import hashlib
import http.server
import json
import re
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from . import config
from .common import read_json, write_json

SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
def _chunk():
    return int(os.environ.get("KLIP_YT_CHUNK") or 8 * 1024 * 1024)      # multiple of 256 KB, as the resumable protocol wants


class AuthError(RuntimeError):
    """Sign-in is missing or expired: the user must press "YouTube'a bağlan" again."""


class UploadLimit(RuntimeError):
    """YouTube's daily upload limit: stop now, send the rest another day."""


def _limit(code, text):
    return code in (400, 403, 429) and any(k in text.lower() for k in ("quota", "uploadlimit", "upload limit", "exceeded"))


def _dir():
    d = config.DATA / "youtube"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _base():
    return os.environ.get("KLIP_YT_BASE", "https://www.googleapis.com").rstrip("/")


def _token_url():
    return os.environ.get("KLIP_YT_TOKEN_URL", "https://oauth2.googleapis.com/token")


def client():
    d = read_json(_dir() / "client.json")
    c = (d or {}).get("installed") or (d or {}).get("web") or {}
    if not c.get("client_id") or not c.get("client_secret"):
        raise AuthError("YouTube bağlantı dosyası yok. Araçta Otomatik bölümünde 1. adımı yap (client.json dosyasını seç).")
    return c


def _post_form(url, data):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
        except ValueError:
            body = {}
        if body.get("error") == "invalid_grant":
            raise AuthError("YouTube girişin süresi dolmuş ya da iptal edilmiş. Araçta Otomatik bölümünden 'YouTube'a bağlan' düğmesine tekrar bas.")
        raise RuntimeError(f"Google girişi reddetti ({e.code}): {body.get('error_description') or body.get('error') or ''}")


def login(open_browser=True, timeout=300):
    """One-time browser sign-in on this computer. Returns the channel title (so the user can see it is the right channel)."""
    c = client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    box = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            box["code"], box["error"] = (q.get("code") or [None])[0], (q.get("error") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<meta charset=utf-8><h2>Tamam, giriş alındı. Bu sekmeyi kapatabilirsin.</h2>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent", "code_challenge": challenge, "code_challenge_method": "S256"})
    print("Tarayıcıda Google girişi açılıyor. Videoları yüklemek istediğin KANALIN hesabını seç.")
    print("Açılmazsa bu adresi tarayıcıya yapıştır:\n" + url)
    if open_browser:
        webbrowser.open(url)
    srv.timeout = timeout
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    t.join(timeout)
    srv.server_close()
    if not box.get("code"):
        raise RuntimeError("Giriş tamamlanmadı" + (f" ({box['error']})." if box.get("error") else " (zaman aşımı)."))
    tok = _post_form(_token_url(), {"code": box["code"], "client_id": c["client_id"], "client_secret": c["client_secret"],
                                    "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier})
    if not tok.get("refresh_token"):
        raise RuntimeError("Google yenileme anahtarı vermedi. Hesabın Google Cloud'da 'test kullanıcısı' olarak ekli olduğundan emin ol ve tekrar dene.")
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    write_json(_dir() / "token.json", tok)
    try:
        info = channel_info()
        tok.update(channel=info["title"], handle=info["handle"], channel_id=info["id"])
        write_json(_dir() / "token.json", tok)
        return tok["channel"]
    except Exception:
        return ""


def status():
    """For the UI: is the client file there, is the user signed in, which channel."""
    try:
        client()
        ok = True
    except AuthError:
        ok = False
    tok = read_json(_dir() / "token.json") or {}
    return {"client": ok, "signed_in": ok and bool(tok.get("refresh_token")), "channel": tok.get("channel", ""),
            "handle": tok.get("handle", "")}


def wrong_channel(wanted, info):
    """True only when we KNOW the signed-in channel differs from the channel link in the settings."""
    w = urllib.parse.unquote(wanted or "")
    m = re.search(r"(UC[\w-]{22})", w)
    if m:
        return bool(info.get("channel_id")) and info["channel_id"] != m.group(1)
    m = re.search(r"@([\w.\-]+)", w)
    have = (info.get("handle") or "").lstrip("@")
    return bool(m and have) and m.group(1).casefold() != have.casefold()


def check_channel(wanted):
    """Refuse to upload to a different channel than the one the shorts are cut from."""
    tok = read_json(_dir() / "token.json") or {}
    if not tok.get("handle"):                      # signed in with an older version: ask YouTube once
        try:
            info = channel_info()
        except Exception:
            return
        tok = read_json(_dir() / "token.json") or {}
        tok.update(channel=info["title"], handle=info["handle"], channel_id=info["id"])
        write_json(_dir() / "token.json", tok)
    if wrong_channel(wanted, tok):
        m = re.search(r"@[\w.\-]+", urllib.parse.unquote(wanted))
        raise AuthError(f"Yanlış kanal bağlı: {tok.get('channel', '')} {tok.get('handle', '')}. Klipler {m.group(0) if m else wanted} "
                        "kanalına gitmeli. 'YouTube'a bağlan'a tekrar bas ve o kanalın SAHİBİ olan e-postayı seç "
                        "(yalnızca 'Yönetici' olan hesapla yüklenemez).")


def save_client(text):
    """Store the OAuth client file the user picked in the UI."""
    try:
        d = json.loads(text)
        c = d.get("installed") or {}
    except (ValueError, AttributeError):
        c = {}
    if not c.get("client_id") or not c.get("client_secret"):
        raise ValueError("Bu dosya doğru değil. Google'dan 'Masaüstü uygulaması' türünde indirdiğin client_secret_... .json dosyasını seç.")
    write_json(_dir() / "client.json", {"installed": c})


def access_token():
    tok = read_json(_dir() / "token.json")
    if not tok or not tok.get("refresh_token"):
        raise AuthError("YouTube'a henüz giriş yapılmamış. Araçta Otomatik bölümünden 'YouTube'a bağlan' düğmesine bas.")
    if tok.get("access_token") and tok.get("expires_at", 0) > time.time():
        return tok["access_token"]
    c = client()
    new = _post_form(_token_url(), {"refresh_token": tok["refresh_token"], "client_id": c["client_id"],
                                    "client_secret": c["client_secret"], "grant_type": "refresh_token"})
    tok.update(access_token=new["access_token"], expires_at=time.time() + int(new.get("expires_in", 3600)) - 60)
    write_json(_dir() / "token.json", tok)
    return tok["access_token"]


def _api(method, url, body=None, headers=None, raw=False, timeout=120):
    h = {"Authorization": "Bearer " + access_token()}
    h.update(headers or {})
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    if data is not None and "Content-Type" not in h:
        h["Content-Type"] = "application/json; charset=UTF-8"
    return urllib.request.urlopen(urllib.request.Request(url, data, h, method=method), timeout=timeout)


def channel_info():
    with _api("GET", _base() + "/youtube/v3/channels?part=snippet&mine=true") as r:
        items = json.load(r).get("items") or []
    it = items[0] if items else {}
    sn = it.get("snippet") or {}
    return {"title": sn.get("title", ""), "handle": sn.get("customUrl", ""), "id": it.get("id", "")}


def _err_text(e):
    try:
        return json.loads(e.read() or b"{}").get("error", {}).get("message") or str(e)
    except Exception:
        return str(e)


def recent_uploads(limit=50):
    """The channel's newest uploads with their text, tags, views and planned publish time (read only)."""
    def get(q):
        with _api("GET", _base() + "/youtube/v3/" + q) as r:
            return json.load(r).get("items") or []
    ch = get("channels?part=contentDetails&mine=true")
    playlist = (((ch[0] if ch else {}).get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
    if not playlist:
        return []
    ids, page = [], ""
    while len(ids) < limit:
        with _api("GET", _base() + f"/youtube/v3/playlistItems?part=contentDetails&maxResults={min(50, limit - len(ids))}"
                                   f"&playlistId={playlist}" + (f"&pageToken={page}" if page else "")) as r:
            d = json.load(r)
        ids += [x["contentDetails"]["videoId"] for x in d.get("items") or []]
        page = d.get("nextPageToken")
        if not page or not d.get("items"):
            break
    ids, out = list(dict.fromkeys(ids)), []            # a page may repeat the last one of the page before
    for k in range(0, len(ids), 50):
        out += get("videos?part=snippet,status,statistics,contentDetails&id=" + ",".join(ids[k:k + 50]))
    return out


def upload(path, title, description, tags, privacy="private", progress=None, publish_at=None):
    """Resumable upload. Returns the new video id. The video is always uploaded PRIVATE; with publish_at (UTC, RFC 3339)
    YouTube itself makes it public at that time."""
    size = os.path.getsize(path)
    meta = {"snippet": {"title": (title or "Klip")[:100], "description": (description or "")[:5000], "tags": list(tags or []),
                        "categoryId": "22", "defaultLanguage": "tr", "defaultAudioLanguage": "tr"},
            "status": {"privacyStatus": "private" if privacy != "unlisted" else "unlisted", "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": False},       # "altered or AI content": no
            "paidProductPlacementDetails": {"hasPaidProductPlacement": False}}
    if publish_at:
        meta["status"].update(privacyStatus="private", publishAt=publish_at)
    def start(parts):
        return _api("POST", _base() + "/upload/youtube/v3/videos?uploadType=resumable&part=" + parts,
                    {k: v for k, v in meta.items() if k in parts.split(",")},
                    {"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)})
    try:
        try:
            r = start("snippet,status,paidProductPlacementDetails")
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            r = start("snippet,status")                     # the paid-promotion answer must never block an upload
    except urllib.error.HTTPError as e:
        text = _err_text(e)
        if _limit(e.code, text):
            raise UploadLimit(f"YouTube günlük yükleme sınırı doldu ({text})")
        raise RuntimeError(f"YouTube yüklemeyi başlatmadı ({e.code}): {text}")
    loc = r.headers.get("Location")
    if not loc:
        raise RuntimeError("YouTube yükleme adresi vermedi.")
    sent, fails = 0, 0
    with open(path, "rb") as f:
        while True:
            f.seek(sent)
            chunk = f.read(_chunk())
            end = sent + len(chunk) - 1
            try:
                req = urllib.request.Request(loc, chunk, {"Content-Length": str(len(chunk)), "Content-Type": "video/mp4",
                                             "Content-Range": f"bytes {sent}-{end}/{size}"}, method="PUT")
                with urllib.request.urlopen(req, timeout=300) as resp:
                    vid = json.load(resp).get("id")
                    if not vid:
                        raise RuntimeError("Yükleme bitti ama video numarası gelmedi.")
                    if progress:
                        progress(1.0)
                    return vid
            except urllib.error.HTTPError as e:
                if e.code == 308:                                   # chunk accepted, send the next one
                    rng = e.headers.get("Range", "")
                    sent = int(rng.split("-")[-1]) + 1 if "-" in rng else sent + len(chunk)
                    if progress:
                        progress(min(0.99, sent / size))
                    continue
                if e.code >= 500 and fails < 5:
                    fails += 1
                    time.sleep(2 * fails)
                    continue
                text = _err_text(e)
                if _limit(e.code, text):
                    raise UploadLimit(f"YouTube günlük yükleme sınırı doldu ({text})")
                raise RuntimeError(f"YouTube yüklemeyi reddetti ({e.code}): {text}")
            except (urllib.error.URLError, OSError):
                fails += 1
                if fails > 5:
                    raise RuntimeError("Yükleme sırasında internet koptu.")
                time.sleep(3 * fails)
