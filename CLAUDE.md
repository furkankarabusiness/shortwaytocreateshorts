# Klip Atölyesi — Claude Code için proje notları

Kullanıcı Türkçe konuşur. **Cevapları kısa, sade Türkçe yaz.** Hata görünce yorulabiliyor; uzun teknik açıklama yerine "ne oldu, ne yaptım, ne yapması gerek" de.

## Bu proje ne?
Uzun yatay vloglardan seri dikey YouTube Shorts klipleri çıkaran, **kişisel kullanım için yerel bir araç**. Kullanıcı Windows PC'de (PowerShell 5.1, **Google Chrome**) çalıştırır. Docker yok. Sürüm: `app/__init__.py` (güncel sürüm orada). Uygulama içi güncelleyici bu depodan çeker ("Yeni sürüm var → Güncelle"), yani ZIP'i tekrar indirmeye gerek yoktur.

Akış: video seç (dosya ya da YouTube linki) → yazıya dök → en iyi anları bul → klip kartlarında başlık/açıklama/altyazı düzelt → canlı önizleme → oluştur (60 fps) → revize → yükleme planı.

## Değişmez kurallar (kullanıcının koyduğu, ihlal etme)
- **Ücretsiz, filigransız, limitsiz** (şahsi kullanım). Ücretli servise bağımlılık ekleme.
- **Gemini API anahtarı hiçbir zaman sohbette istenmez/yazılmaz.** Sadece aracın arayüzünde girilir, yerelde saklanır.
- **Arayüz renkleri yalnızca kırmızı, siyah, beyaz** (`--accent:#d3121f`, `--danger:#c20f1c`). Cam (glass) görünüm kalsın. Altyazı renk seçicileri/galeri küçük resimleri video içeriğidir, istisna.
- **Firefox önerme/indirtme.** Kullanıcı Chrome kullanıyor.
- **Araçta "sil" = sadece araçtaki listeden kaldır. Kullanıcının bilgisayarındaki dosyaları ASLA silme.** (`hidden_outs`, `clear_project` listeyi temizler, dosyaya dokunmaz.)
- **Yeni video açılınca eski videolara dair hiçbir şey kalmaz** (klipler, hazır videolar, etiket/başlık, yükleme planı; `server.switch_project` + `clear_others`). Diskteki dosyalar kalır.
- Kullanıcıdan cookies.txt / şifre / anahtar isteme; yüklerse kullanma, silmesini ve şifreyi değiştirmesini söyle.
- Yapamayacağın şeye "tamam" deme; önce yapamayacağını söyle (örn. kendi kendine uyanamazsın).
- Sabit etiket varsayılanı **boş** (YouTube yükleme varsayılanları zaten ekliyor). Bütün-vlog etiket önerisi araca konmaz; "Furkan Kara Vlog" projesinde verilir.
- Kullanıcının reddettiği öneriler (tekrar önerme): kapak karesi seçici, vidIQ trend araştırması, Canva/Epidemic Sound entegrasyonu.
- Kullanıcı sürekli "kendini yargıla, hatalardan altın kural çıkar, eski hataları tekrarlama, ücretsiz kaynakları öne al" ister. Bir şeyi bitirince ne öğrendiğini ve neyi daha iyi yapabileceğini kısaca söyle.

## Mimari
- `app/server.py`: stdlib `ThreadingHTTPServer`, `127.0.0.1:8765`. POST için `X-Klip: 1` başlığı şart. Aynı anda tek arka plan işi (`jobs.py`). Ayarlar: `config.DEFAULTS` + `server._clean_settings` + `config._upgrade_settings` (tek seferlik göçler).
- `app/web/index.html`: tek dosya Türkçe SPA, bağımlılıksız. Ayarlar `data-k` özniteliğiyle otomatik bağlanır (`fillSettings`/`collect`/`queueSave`). Sayfa JS'ini `node --check` ile doğrula.
- Proje/klip modeli (`app/project.py`): klip `{id,start,end,title,description,hook,cover_at,reason,score,include,text_override,versions,ov,tags,tags_info,copy}`. `project.effective(settings, clip)` klip bazlı ayar üstüne yazmayı birleştirir.
- `clips.py` klip seçimi (Gemini ya da yerel `localai.py`), `transcribe.py` yazıya dökme, `captions.py` altyazı kuralları, `reframe.py` yüz takibi/kadraj (`plan_camera`, uyarlanır zoom: ölü bant `ZOOM_DEAD=0.12`), `render.py` ffmpeg, `revise.py` revize komutları, `tags.py` etiket motoru, `copytext.py` başlık/açıklama önerisi, `ytdl.py` YouTube indirme, `updater.py` güncelleme, `plan.py` yükleme planı.
- **Canlı altyazı önizlemesi** tarayıcıda `captions.py` kurallarının aynası (JS: `liveCfg/liveChunks/liveBuild/liveDraw`). `captions.py` kuralı değişirse JS'i de değiştir. Uç noktalar: `/api/livewords`, `/api/clipwords`, `/api/cropplan`, `/fonts/<ad>`.
- **Etiketler** (`tags.make`): 500 karakter sınırı YouTube gibi sayılır (virgül +1, boşluklu etiket +2). Sıra: ek sabit → **genel Shorts etiketleri** (`tag_general`, src="genel") → klibin kendi ifadeleri → YouTube arama önerileriyle doğrulananlar → yazım varyantları. `tag_reserved` (Studio yükleme varsayılanları) 500'den düşülür ve tekrar edilmez. Etiket kutusu klip kartında "Altyazı metni"nin altındadır; hazır video kartında yalnızca Kopyala düğmeleri vardır.
- Ortam değişkenleri: `KLIP_HOME` (veri klasörü), `KLIP_NO_BROWSER=1`, `KLIP_TAGS_OFFLINE=1`, `KLIP_SUGGEST_URL` (test için sahte öneri uç noktası).

## Testler (`dev/tests/`)
Bunlar bulut sandbox'ında yazıldı (Linux, `/home/claude/...` yolları, Playwright + `/usr/bin/google-chrome`, ffmpeg ile üretilen sentetik videolar). Windows'ta olduğu gibi çalışmaz; yolları uyarlaman gerekir (`sys.path.insert` ve `cwd` satırları, `/tmp/vlog_src*.mp4` için `mk_vlog_video.py`). Her test `FAIL`/`ALL PASS` basar, hatada `exit 1`. Sürüm sabitleri `test_update/test_v05/test_v06` içinde assert edilir; sürümü artırınca onları da güncelle.
Gerçek Windows'ta, gerçek YouTube'da ve kullanıcının gerçek vlogunda **doğrulanmamış** şeyler: uyarlanır zoom'un gerçek vlogdaki davranışı (ayardan kapatılabilir), YouTube arama önerileri, Windows yolları.

## Sürüm çıkarma
1. `app/__init__.py` sürümünü artır, `OKU-BENI.txt` (CRLF) sonuna bölüm ekle, testlerdeki sürüm assert'lerini güncelle.
2. Tüm testleri çalıştır; hepsi geçmeli.
3. Commit + `git push origin main` (force yok). Güncelleyici ana daldan çeker.

## Yapılabilecek sonraki işler (kullanıcı onayı olmadan başlama)
- Gerçek vlog üzerinde zoom/yüz takibi ince ayarı, kullanıcı geri bildirimiyle.
- Klip başına etiket/başlık kalitesinin gerçek YouTube önerileriyle denenmesi.
- Kullanıcı Studio'daki varsayılan etiketlerini "Etiket ayarları"na yazınca genel listeyi çakışmayacak şekilde ayarlamak.

## Otomatik mod (v0.11.0)
- Kullanıcı `.bat` / terminal istemiyor: her şey araçtaki "Otomatik" bölümünden (client.json seç → YouTube'a bağlan → 1 deneme / haftalık set → "Her pazar kendin yap").
- `app/auto.py`: haftalık set (pazar başlar, `auto_batch`=14, her klip farklı videodan), "elle" çalıştırmalar sete sayılmaz, yüklenemeyen render `pending`te bekler. `app/youtube_api.py`: OAuth loopback+PKCE, özel yükleme. `app/winsys.py`: masaüstü kısayolu (pythonw, ikon `app/web/klip.ico`), Görev Zamanlayıcı (günlük uyanır, iş yoksa çıkar), uyku engeli.
- Araç AÇILIRKEN kendini günceller (`server.self_update`), ikinci tıklama açık olanı açar, `/api/quit` ile kapanır. Testlerde `KLIP_NO_UPDATE=1` kullan.
- DİKKAT: güncelleyici yalnızca `app/` ve `ALLOWED_TOP_FILES` kopyalar; kullanıcıya gidecek her yeni dosya `app/` içinde olmalı (v0.10.0'da .bat ve kurulum txt'si gitmedi).
- Kullanıcı isteği: kanal `@furkankaramemories` (180 abone; 2027 hedefi 100+ video, 200+ abone); her pazar 14 Shorts özel yüklensin, pazar günü planlayacak; ilk zamanlanmış set 27 Aralık 2026. Hariç 6 video `config.DEFAULT_EXCLUDE`.
- **Klipler HEP dolu kadraj** (blur yok). **Başlıklar BÜYÜK HARF** (kullanıcı onayladı), kısa ve merak uyandıran.
- Doğrulanmayanlar: gerçek Windows (ikon, görev, pythonw), gerçek YouTube/Google girişi ve yükleme, gerçek kanal listesi.
- `dev/tests/test_ui.py` eski yerleşime göre; regresyona dahil değil.

## v0.11.1
- `youtube_api.check_channel` ayardaki kanaldan farklı bir kanal bağlıysa yüklemeyi durdurur. Kanal izinleriyle verilen "Yönetici" rolü API ile yükleyemez; kanal sahibinin hesabı gerekir.
- Otomatik modda `auto_whisper=small` tüm vlogu tarar, `auto.refine` seçilen saniyeleri `whisper_model` ile yeniden yazar. Gerçek cihazda hız ölçülmedi; her yüklemede `took` süreleri kaydedilir.
- Depo herkese açık: kişisel bilgi (e-posta, anahtar, dosya) depoya yazılmaz.

## v0.12.0
- `app/fast.py`: an önce YouTube altyazısından seçilir, yalnızca o bölüm indirilir ve tam modelle yazılır. Altyazı yoksa/hata olursa eski yol (tüm vlog).
- `auto.strong_start` (baştaki boşluk/dolgu atılır), `captions.HookTitle` (`auto_hook_title`: yarisi/hep/hic), ses `loudnorm` -14 LUFS.
- Açıklama makine yazısı değil: kanalın sık kullandığı metin + `auto_hashtags`. API yüklemesi Studio varsayılanlarını ALMAZ; kanalın ortak etiketleri `channel_profile` ile eklenir.
- **Planlama KAPALI (`auto_publish=False`).** Kullanıcı 22.12.2026'da "planlama yapma, sabah ben bakacağım" dedi; açmadan önce ona sor. Saat tercihi 07:00 ve 17:00. Haftada 1 uzun vlog + Shorts.
- Kanal başına günlük yükleme sınırı var (sayısı açıklanmıyor); aynı gece toplu yeniden üretimden kaçın.

## v0.13.0
- `app/teaser.py`: mini fragman (en vurucu cümle başa) ve döngü; yalnızca uygun klipte. `clip["parts"]` + `parts_for`, `render.clip_parts`.
- **Ekran başlığı hiçbir klipte olmasın** (kullanıcı 22.12.2026; `auto_hook_title="hic"`).
- **Onay ekranı** (`auto_review=True`): klipler YouTube'a gitmez, `state.review`'da bekler; yükleme+planlama yalnızca "Onaylananları planla" düğmesiyle. Onay/eleme `decisions.json`'da (çalışan iş ezmesin). `auto.redo` yüklenmiş klibi yeniden üretip onaya koyar, YouTube'a dokunmaz.
- Kullanıcının istemedikleri: sabit yorum metni, haftalık mini rapor, uzun vlog açıklama/etiket taslağı.
- Sayfada id çakışmasına dikkat (`rvcount`, `rvall`, `s5sub` yüzünden iki hata): yeni id eklemeden önce `uniq -d` ile bak.

## v0.14.0
- `app/tiktok.py`: onaylı klipler `<çıktı>/TikTok/` içine numaralı KOPYALANIR (19:00/22:00, 01.01.2027'den başlar), açıklamalar `PAYLASIM LISTESI` dosyasında ve sayfada. Bir klip yalnızca bir kez kopyalanır (`auto/tiktok.json`). TikTok'a API ile gönderim yok: resmi API kişisel yükleme aracına açık değil.

## v0.14.1 / v0.15.0 (22.12.2026)
- Yüklenen klipler listesi duruma göre gruplu (`/api/auto/status`).
- Kullanıcı paylaşımı ve ilgili videoyu kendi yapar. `auto_publish` kapalıyken onay düğmesi yalnızca gizli yükler.
- Her yüklemede: video ve başlık dili Türkçe, AI=hayır, ücretli tanıtım=hayır, çocuklara özel değil; etiketler `tag_fill` ile ~500'e tamamlanır. Gerçek YouTube yüklemesiyle henüz doğrulanmadı.
- YouTube izni yalnızca upload+readonly: var olan videolar API ile düzenlenemez.
- Beğendiği başlık tarzı: kısa, BÜYÜK HARF, konuşma dili, çoğu iki vuruşlu.


## v0.16.0 (31.12.2026)
- **Ses hatası:** `concat` + `loudnorm` aynı ffmpeg grafiğinde ilk 3 saniyenin zaman damgasını bozuyordu (cızırtı, sonra sessizlik). Ses artık `app/sound.py` ile ayrı WAV olarak yapılır; `sound.problem` biten dosyayı oynatıcı gibi dinler, bozuksa klip verilmez. Sesi bir daha filtre grafiğinde birleştirme.
- **Etiket/başlık:** `app/brain.py`. Transkriptten kelime parçası ve YouTube arama önerisi KULLANILMAZ; konu (Gemini, yoksa `TOPICS`). `brain.learn` kullanıcının Studio'daki düzeltmelerinden öğrenir. Gemini'nin başlığını rastgele cümleyle ezme.
- **Tek başına çalışır:** `auto_review=False`, `auto_batch=7`, giriş yoksa klipler `pending`te bekler. Önce en yeni vloglar (`pick_videos`). `brain.judge` zayıf anı eler, video atlanır.
- Kullanıcının istemedikleri (tekrar ekleme): fragman, döngü, ekran/kapak yazısı, TikTok bölümü, sayfada yüklenen klip listesi.
- Google uygulaması "Testing" durumunda: giriş 7 günde düşer. Yayınlamak için ana sayfa + gizlilik adresi gerekiyor.

## v0.17.0 (31.12.2026)
- **Transkript:** `app/listen.py`. Whisper `large-v3` (zaman) + `turkish-sa-asr/bitig-large-v1.0` ct2 (kelime; zaman damgası veremez, 30 sn sınırı) + Gemini ses (son karar). `believable` uydurmayı eler, `align` kelimeleri zamana oturtur. `project.retime` de bunu kullanır.
- **An seçimi:** `brain.watch` herkese açık vlogu YouTube adresiyle Gemini'ye izletir (gizli/liste dışı olmaz, ücretsiz katman günde 8 saat). Olmazsa YouTube altyazısından seçer.
- **İzlenmeler:** `app/stats.py` (`veri/auto/izlenme.json`), `/api/auto/top`, günlük görev de bakar. `auto.what_works` en çok izlenen 3 Short'u izletip not çıkarır (`state.lesson`), seçime yön verir.
- Açıklama: `Vlogun tamamı: <ad>` + kullanıcının sabit metni + konu hashtag'i. `usual_text` sabit metni ayıklar.
- Google uygulaması 31.12.2026'da **Üretimde**. `docs/` GitHub Pages (tanıtım + gizlilik): silme; izin ya da gönderilen veri değişirse gizlilik sayfasını da güncelle.
- Kullanıcı "bilinen yer/kişi" vlog serisi istemiyor. Çalışma konusu yalnızca Shorts; uzun video istatistiği kaynak seçmek için.

## v0.17.1 (31.12.2026)
- Bölüm indirme ara sıra HTTP 403 ile düşüyor (ffmpeg kodu 3436169992, son 8 klipte 2 kez). Seçilen an korunur, bütün video indirilip yalnızca o an yazılır (`_from_captions`). Bu yol gerçek PC'de henüz denenmedi, testte geçti.
- Gerçek denemede ses temiz (-14.1 LUFS, boşluk yok). Transkriptte karar metni Gemini'nindi; Whisper %99, Bitig %97 benzer. Bitig tek başına hata yapabiliyor ("tişört" yerine "çöp").
- `/api/auto/log` son 80 günlük satırını verir.
