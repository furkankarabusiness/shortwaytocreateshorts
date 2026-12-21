# Klip Atölyesi — Claude Code için proje notları

Kullanıcı Türkçe konuşur. **Cevapları kısa, sade Türkçe yaz.** Hata görünce yorulabiliyor; uzun teknik açıklama yerine "ne oldu, ne yaptım, ne yapması gerek" de.

## Bu proje ne?
Uzun yatay vloglardan seri dikey YouTube Shorts klipleri çıkaran, **kişisel kullanım için yerel bir araç**. Kullanıcı Windows PC'de (PowerShell 5.1, **Google Chrome**) çalıştırır. Docker yok. Sürüm: `app/__init__.py` (şu an 0.9.3). Uygulama içi güncelleyici bu depodan çeker ("Yeni sürüm var → Güncelle"), yani ZIP'i tekrar indirmeye gerek yoktur.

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
