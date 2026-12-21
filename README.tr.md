# VoxoraStudio — yerel çok dilli seslendirme stüdyosu

> English: [README.md](./README.md)

**Metni yaz, sesi seç, dinle. Hiçbir şey makineden çıkmaz.**

VoxoraStudio tamamen kendi bilgisayarında çalışan bir PyQt6 ses stüdyosudur: metinden sese, sesten yazıya ve çevrimdışı FFmpeg medya araçları tek pencerede. Kurulumla **EMA Lightning** gelir — Türkçe, tek ses, 48 kHz, CPU'da bile hızlı. **Chatterbox Multilingual V3** (23 dil ve ses klonlama), **VoxCPM2** (30 dil ve ses tasarımı) ve **Trendyol-TTS** (VoxCPM2 tabanlı Türkçe uzman model, aynı çalışma zamanını paylaşır) ile yedi sesten yazıya modeli yalnız istersen uygulama içinden indirilir. İstersen diskteki mevcut modelleri tarayıp yeniden indirmeden bağlayabilirsin.

![VoxoraStudio · Üretim](./docs/screenshots/01-production.png)

---

## İçindekiler

- [Ne yapar](#ne-yapar)
- [Ekranlar, tek tek](#ekranlar-tek-tek)
  - [1. Üretim](#1-üretim)
  - [2. Arşiv](#2-arşiv)
  - [3. Araçlar](#3-araçlar)
  - [4. Modeller](#4-modeller)
  - [5. Ayarlar](#5-ayarlar)
- [Kurulum](#kurulum)
- [Motorlar](#motorlar)
- [Sesten yazıya](#sesten-yazıya)
- [Dosyalar nerede](#dosyalar-nerede)
- [Kaynaktan derleme](#kaynaktan-derleme)
- [Bilinmesi gereken sınırlar](#bilinmesi-gereken-sınırlar)
- [Lisans](#lisans)

---

## Ne yapar

| Yetenek | Ayrıntı |
|---|---|
| **Dört ses motoru, seçim senin** | EMA uygulamayla gelir; Chatterbox V3, VoxCPM2 ve Trendyol-TTS (VoxCPM2 pip çalışma zamanını paylaşır) Modeller sekmesinden indirilir. Arka planda hiçbir şey inmez |
| **Sesten yazıya (STT)** | Üretim içindeki `TTS ⇄ STT` geçişinin ardında yedi yerel model; dosya seç veya mikrofondan kaydet |
| **Çevrimdışı medya araçları** | Araçlar Stüdyosu'nda sekiz gömülü FFmpeg aracı: Opus sıkıştırma, Video → Ses, Biçim Dönüştürücü, Kırp & Böl, Birleştir, Sesi İyileştir, Hız & Tempo ve Dublaj & Altyazı |
| **Yerel model yeniden kullanımı** | `Modelleri Bul` Hugging Face önbelleğini ve yerel klasörleri tarayarak mevcut TTS/STT ağırlıklarını yeniden indirmeden bağlar |
| **Altyazı dışa aktarma** | Tek dökümden TXT, SRT, VTT ve JSON; zaman damgası modelin yeteneğine göre üretilir, model üretemiyorsa seçenek kendini kilitler |
| **Ses klonlama** | 5–20 saniyelik referans örnek; Chatterbox V3, VoxCPM2 ve Trendyol-TTS |
| **Ses tasarımı** | referans ses olmadan, yazılı tarifle yeni ses (VoxCPM2, Trendyol-TTS) |
| **Donanım kapısı** | CUDA isteyen motorlar (VoxCPM2, Trendyol-TTS, Qwen3-ASR) diğer makinelerde kapalı kalır ve kart nedeni yazar |
| **İnce ayar** | dil, hız, ifade, netlik, yaratıcılık, tekrar azaltma ve hazır ayarlar |
| **Uzun metin parçalama** | parçalara böl, parça başına işle, başlamadan süre tahmini |
| **WAV + MP3 + OPUS** | ffmpeg üzerinden biçime göre kalite seçimi |
| **Üretim arşivi** | otomatik kayıt, yeniden çal, kaynak metni geri al, klasörde göster, Geri Dönüşüm'e sil; birleşik `Tümü / TTS / STT` süzgeci |
| **Toplu kuyruk** | çok satırı yapıştır veya metin dosyası yükle, hepsini üret |
| **Koyu stüdyo teması** | Arduvaz paleti (`#1C1F26` / `#252932` / `#8B7CF8` vurgu) ve tek renk mor logo |
| **13 arayüz dili** | Yeniden başlatmadan canlı dil geçişi; motor ve STT etiketleri de izler |
| **Kurulumlu sürüm** | Windows kurulumu, kendi kendine güncelleme, ayarlar ve modeller korunur |
| **Taşınabilir sürüm** | Kendi kendine yeten `VoxoraStudio-<sürüm>-portable.zip` (`portable.flag` tüm veriyi `.\data\` içinde tutar) |

---

## Ekranlar, tek tek

### 1. Üretim

![Üretim](./docs/screenshots/01-production.png)

Varsayılan çalışma alanı, üç sütuna bölünmüş.

Sayfanın üstünde `Ses Üretimi (TTS) ⇄ Sesten Yazıya (STT)` geçişi durur; önce TTS çalışma alanı görünür.

**Sol — metin**
- Metin kutusu ve canlı sayaç: karakter, kelime, parça, tahmini süre.
- `Yapıştır` ve `Temizle`.
- Kutunun altındaki etkin yapılandırma şeridi: motor, dil, hız (`0.90x`), duraklama (`0.35 sn`), ses modu (`Tek ses`).

**Sağ — ses profili ve sonuç**
- **Ses Profili** — etkin motor kartı (`EMA Lightning`, *sabit ses, referans gerekmez*), `Seç`, `Dinle`, `Kaldır`, `Rehber` ile.
- **Sonuç** — üretimden sonra dalga formu burada görünür; `Oynat`, `Durdur`, `WAV`, `MP3`.

**Alt — toplu üretim kuyruğu**
- `+ Metin Ekle`, `Dosyadan Yükle`, `Tümünü Üret`, `Temizle`.
- Kuyruktaki her satır sırayla üretilir; kuyruk yeniden başlatmadan sağ çıkar.

Sağ üstteki `Ses Üret` çalıştırmayı başlatır. Alt durum çubuğu her zaman motoru ve kullandığı aygıtı gösterir — `HAZIR · Hazır · EMA Lightning (cpu)`.

Başlıkta ayrıca bir toplam sayaç (`Toplam: 0 üretim`) durur; Arşiv'i açmadan ne kadar ürettiğini bilirsin.

**Geçişin Sesten Yazıya tarafı**

- **Ses Kaynağı** — `Dosya Seç` (WAV, MP3, FLAC, OGG, OPUS, M4A, MP4, MKV, WebM) veya canlı kayıt için `Mikrofondan Kaydet`; kayıt sırasında sayaç işler.
- Konuşma dili (`Otomatik algıla` ve dokuz dil) ile zaman damgası durum rozeti.
- **Çıktı Metni** — döküm burada görünür; `Kopyala` ve `TXT`, `SRT`, `VTT`, `JSON` kaydetme düğmeleri. Zaman damgası üretmeyen modelde SRT ve VTT kapalı kalır.

### 2. Arşiv

![Arşiv](./docs/screenshots/02-archive.png)

Her üretim, en yenisi üstte; `Tümü / TTS / STT` süzgeci ses üretimlerini dökümlerden ayırır.

- Arama kutusu ve dosya listesi.
- Sağda **Kayıt Ayrıntısı**: seçili üretimin özeti ve eylemleri.
- `Yeniden Üret` — saklanan metinden yeniden üretir.
- `Metni Geri Al` — özgün metni Üretim kutusuna geri koyar.
- `Çal`, `Klasörde Göster`, `Sil`, `Toplu Sil`.

Silmek dosyaları yok etmek yerine Geri Dönüşüm Kutusu'na taşır. Her kayıt kaynak metnini saklar; yeniden üretilen kayıt özgünü üreten metnin tam kendisini kullanır.

### 3. Araçlar

Paketteki `ffmpeg.exe` / `ffprobe.exe` ile tamamen çevrimdışı çalışan gruplanmış bir **Araçlar Stüdyosu** — yükleme yok, ek Python bağımlılığı yok ve hiçbir dosya makineden çıkmaz. Dosyayı herhangi bir panelin bırakma alanına sürükle, ayarları düzenle ve sağ üstteki eylem düğmesine bas. 1–7. araçlarda biten ses çıktıları için Sonuçlar çubuğunda **Dinle** ve **Klasörde Göster** (Video → Ses aracında ayrıca **STT'ye Gönder**) doğrudan hazırdır.

| Grup | Araç | Desteklenen girdiler | Çıktı biçimleri |
|---|---|---|---|
| **Ses Dönüştürme** | Sıkıştır (Opus) | `.wav`, `.mp3`, `.flac`, `.ogg`, `.opus`, `.m4a`, `.aac`, `.wma` | Opus (32 / 48 / 64 / 96 kbps) |
| **Ses Dönüştürme** | Video → Ses | `.mp4`, `.mkv`, `.mov`, `.webm`, `.avi`, `.m4v`, `.ts` | MP3, WAV, Opus, FLAC |
| **Ses Dönüştürme** | Biçim Dönüştür | `.wav`, `.mp3`, `.opus`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.wma` | MP3, WAV, Opus, FLAC, M4A |
| **Düzenleme & Kalite** | Kırp & Böl | `.wav`, `.mp3`, `.opus`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.wma` | WAV, MP3, Opus, FLAC |
| **Düzenleme & Kalite** | Birleştir | `.wav`, `.mp3`, `.opus`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.wma` | WAV, MP3, Opus, FLAC |
| **Düzenleme & Kalite** | Ses İyileştir | `.wav`, `.mp3`, `.opus`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.wma` | WAV, MP3, Opus, FLAC |
| **Düzenleme & Kalite** | Hız & Tempo | `.wav`, `.mp3`, `.opus`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.wma` | MP3, WAV, Opus, FLAC |
| **Video** | Dublaj & Altyazı | `.mp4`, `.mkv`, `.mov`, `.webm`, `.avi`, `.m4v`, `.ts` (+ isteğe bağlı ses / `.srt` / `.vtt`) | MP4 veya MKV (`_muxed`) |

---

#### Ses Dönüştürme

**Sıkıştır (Opus)** — büyük ses kayıtlarını ve arşiv dosyalarını toplu hâlde konuşmaya uygun, küçük Opus dosyalarına dönüştürür. Dört bit hızı hazır ayarı sunar: `Düşük (32 kbps)`, `Normal (48 kbps, varsayılan)`, `Yüksek (64 kbps)` ve `Çok yüksek (96 kbps)`.

![Sıkıştır (Opus)](./docs/screenshots/03-tools.png)

**Video → Ses** — video dosyalarından (`MP4`, `MKV`, `MOV`, `WebM`, `AVI`, `M4V`, `TS`) toplu olarak ses izini çıkarır. Çıktı biçimi (`MP3`, `WAV`, `Opus`, `FLAC`), örnekleme hızı (`16 kHz (STT)`, `44.1 kHz`, `48 kHz`), kanal (`Mono` / `Stereo`) ve isteğe bağlı çıktı klasörü seçilir. **Bitince ilk sesi STT'ye aktar** seçeneğiyle çıkarılan ses doğrudan yazıya döküm ekranına gönderilir.

![Video → Ses](./docs/screenshots/03-tools-video-to-audio.png)

**Biçim Dönüştür** — ses dosyalarını toplu olarak `MP3`, `WAV`, `Opus`, `FLAC` ve `M4A` arasında dönüştürür. Örnekleme hızı (`16 kHz (STT)`, `44.1 kHz`, `48 kHz`), kanal (`Mono` / `Stereo`), bitrate (`64k` – `320k`, varsayılan `192k`) ve hedef klasör ayarlanabilir (boşsa kaynak dosyanın yanına kaydeder).

![Biçim Dönüştür](./docs/screenshots/03-tools-convert.png)

#### Düzenleme & Kalite

**Kırp & Böl** — tek bir ses dosyası üzerinde iki kipte çalışır:
- **Aralık Kırp:** kesin `[başlangıç, bitiş]` saniye aralığını keser. Ses klonlama referans örnekleri için tek tıkla **15 sn Klonlama Kesiti** (`0.0 sn → 15.0 sn`) hazır ayarını içerir.
- **Parçalara Böl:** uzun kaydı eşit uzunluklu parçalara (`5–3600 sn`, varsayılan `300 sn`) böler ve `<ad>_part_000`, `001`, … biçiminde kaydeder.

![Kırp & Böl](./docs/screenshots/03-tools-trim-split.png)

**Birleştir** — iki veya daha fazla ses dosyasını listedeki sırayla tek dosyada birleştirir; sıra **Yukarı** / **Aşağı** düğmeleriyle değiştirilir. Farklı biçimler ve örnekleme hızları otomatik eşitlenir (`48 kHz`), parçalar arasına sessizlik boşluğu (`0.0–5.0 sn`, varsayılan `0.3 sn`) eklenebilir.

![Birleştir](./docs/screenshots/03-tools-merge.png)

**Ses İyileştir** — üç FFmpeg konuşma temizleme filtresinden istenen bileşimi toplu olarak uygular:
- **Seviye Dengele (EBU R128):** tutarlı konuşma düzeyi için `-16 LUFS` (`TP -1.5 dB`, `LRA 11`) hedefler.
- **Dip Gürültüsü Azalt:** `80 Hz` yüksek geçiren filtre ile FFT gürültü azaltma (`afftdn`) uygular.
- **Uzun Sessizlikleri Kısalt:** `-42 dB` altındaki `0.6 sn`'den uzun duraklamaları temizler.

![Ses İyileştir](./docs/screenshots/03-tools-enhance.png)

**Hız & Tempo** — FFmpeg `atempo` zinciriyle ses tonu bozulmadan kayıtları `0.5×` – `2.0×` aralığında hızlandırır veya yavaşlatır. Hızlı seçim düğmeleri (`0.75×`, `1×`, `1.25×`, `1.5×`, `2×`) ve `0.05×` hassas adım ayarı bulunur.

![Hız & Tempo](./docs/screenshots/03-tools-speed.png)

#### Video

**Dublaj & Altyazı** — videoyu yeniden kodlamadan (`-c:v copy`) yeni ses izi (dublaj) ve/veya yumuşak altyazı (`.srt` veya `.vtt`) gömer. **Mevcut video sesini değiştir** işaretliyse eski ses yerine yenisi yazılır; kaldırılırsa iki ses izi birbirine karıştırılır. MKV girdilerinde `.mkv` (`srt` altyazı), diğer video kaplarında `.mp4` (`mov_text` altyazı) üretir.

![Dublaj & Altyazı](./docs/screenshots/03-tools-dubbing-subtitles.png)

### 4. Modeller

![Modeller](./docs/screenshots/04-models.png)

İki sütunlu kompakt kart ızgarası: üstünde `Ses Üretim · TTS (4) / Sesten Yazıya · STT (7)` kategori geçişi ve `Tümü / Türkçe / İngilizce` dil süzgeci durur. Her kartta dil, kalite, donanım ve hız rozetleri ile bir durum rozeti var.

**Ses motorları**

| Motor | Boyut | Diller | Durum |
|---|---|---|---|
| **EMA Lightning** | 44 MB | 1 (Türkçe) | uygulamayla kurulu |
| **Chatterbox Multilingual V3** | 3,5 GB | 23, ses klonlama dahil | indirilmedi |
| **VoxCPM2** | 5,2 GB | 30, ses tasarımı dahil | indirilmedi (CUDA gerekir; `voxcpm>=2.0` pip çalışma zamanı) |
| **Trendyol-TTS** | 5,2 GB | 2 (Türkçe + İngilizce), ses klonlama ve tasarım | indirilmedi (CUDA gerekir; VoxCPM2 çalışma zamanını paylaşır) |

**Sesten yazıya modelleri**

| Model | Boyut | Diller | Zaman damgası | Donanım |
|---|---|---|---|---|
| **balbal-v2** | 55 MB | Türkçe | yok | CPU |
| **balbal-v2-manas** | 353 MB | Türkçe + İngilizce | yok | CPU |
| **Whisper large-v3-turbo** | 1,5 GB | 30 çekirdek dil | var | CPU / AMD / CUDA |
| **Parakeet TDT 0.6B v2** | 650 MB | İngilizce | var | CPU / CUDA |
| **Parakeet TDT 0.6B v3** | 650 MB | 25 Avrupa dili (Türkçe yok) | var | CPU / CUDA |
| **Qwen3-ASR 1.7B** | 3,4 GB | 30 | var (hizalayıcı) | yalnız CUDA |
| **Cohere Transcribe 03-2026** | 2,4 GB | 14 (Türkçe yok) | var (10 ms) | GPU / ONNX, HF onaylı |

Her kartta durum rozeti — `Kurulu (programla gelir)`, `İndirilmedi` — ve `İndir` / `Kaldır` düğmeleri, STT kartlarında ayrıca `Seç` düğmesi var. NVIDIA kart isteyen STT modelinde durumun yerini `CUDA gerekir` alır.

Yalnız CUDA'lı motorlar donanıma bağlı: *"Yalnız NVIDIA ekran kartı olan bilgisayarlarda çalışır. Bu bilgisayarda NVIDIA ekran kartı / CUDA bulunamadı."* Kart, çalışmayacak bir indirme sunmak yerine bunu açıkça söyler. Cohere Transcribe Hugging Face hesap onayı ister; ortamda `HF_TOKEN` tanımlıysa uygulama anahtarı yalnız `huggingface.co` adresine gönderir, dosyaya hiç yazmaz.

**Model klasörü** alt şeridi ağırlıkların nerede durduğunu, ne kadar yer tuttuğunu (`Kullanılan: 33 MB`) ve boş alanı gösterir; `Klasörü aç`, `Modelleri Bul` ve `Yenile` ile. `Modelleri Bul` Hugging Face önbelleğini ve yaygın yerel klasörleri tarayarak önceden indirilmiş TTS/STT modellerini kopyalamadan veya yeniden indirmeden yerinde bağlar. Kurulum ve kaldırma bu klasöre dokunmaz, yani indirilen motorlar güncellemelerden sağ çıkar.

### 5. Ayarlar

![Ayarlar](./docs/screenshots/05-settings.png)

Solda yedi bölüm, her birinin kendi paneli; sağ üstte tüm değişiklikleri kalıcı yazan tek `Kaydet` düğmesi ve onay şeridi var.

**Ses**
- Motor, hazır ayar, dil ve ayarlar: ifade, yaratıcılık, duraklama, hız, netlik, tekrar azaltma.
- `Uygula` hazır ayarı uygular. Hazır ayarlar (`Anlatıcı` ve diğerleri) sıfırdan ayar yapmak zorunda kalmadan bilinen iyi bir bileşim kurar.

**Sesten Yazıya**
- Varsayılan STT modeli, konuşma dili ve varsayılan çıktı biçimi.
- `Zaman damgalı çıktı (SRT / VTT / [00:00])` yalnız zaman damgası üreten modelde işaretlenebilir; diğerlerinde kilitlenir ve not nedeni yazar.

**Çıktı** — biçim, kalite, çıktı klasörü.

**Görünüm** — tema (Koyu arduvaz, Açık, Sistem) ve arayüz dili (13 dil, canlı geçiş).

**Güncelleme** — güncelleme denetimi; SHA-256 doğrulanır ve program yerinde değiştirilir, ayarlar, çıktılar ve modeller korunur.

**Sıfırla** — ayarları varsayılana döndürür. Bu tercihleri sıfırlar, üretimlerini değil.

**Sistem Bilgisi** — motor kullanılabilirliği, etkin aygıt ve motoru açmadan önce denetlenen donanım bilgileri.

---

## Kurulum

`VoxoraStudio-<sürüm>.exe` dosyasını çalıştır (~140 MB).

| Ne | Nerede | Güncelleme siler mi? |
|---|---|---|
| Program (EXE + kütüphaneler + ffmpeg + EMA modeli) | `C:\Program Files\VoxoraStudio` | Evet — yerine yenisi yazılır |
| Ayarlar, geçmiş, çıktılar, loglar | `%LOCALAPPDATA%\VoxoraStudio` | **Hayır** |
| İndirilen motorlar ve modeller | `%LOCALAPPDATA%\VoxoraStudio\engines` ve `\models` | **Hayır** |

Kurulum masaüstü ve Başlat Menüsü kısayolları oluşturur. Kaldırmada ayarlar, çıktılar ve indirilmiş modeller korunur.

## Motorlar

| Motor | Diller | Ses klonlama | Ses tasarımı | Donanım |
|---|---|---|---|---|
| **EMA Lightning** | Türkçe | yok (tek sabit ses) | yok | CPU, uygulamayla gelir |
| **Chatterbox Multilingual V3** | 23 | var | yok | CPU çalışır; uzun metinde yavaş |
| **VoxCPM2** | 30 | var | var | NVIDIA/CUDA gerekir (`voxcpm>=2.0` pip çalışma zamanı) |
| **Trendyol-TTS** | Türkçe + İngilizce | var | var | NVIDIA/CUDA gerekir (VoxCPM2 çalışma zamanını paylaşır) |

Hiçbiri `İndir` düğmesine basmadan inmez. Her kart indirme başlamadan boyutu ve gereksinimi yazar.

## Sesten yazıya

Aynı Modeller sayfasında `STT Modelleri (7)` kategorisi durur. Her model yereldir; hiçbir şey yüklenmez.

| Model | Diller | Zaman damgası | Donanım | Not |
|---|---|---|---|---|
| **balbal-v2** | Türkçe | yok | CPU | 236× gerçek zaman, en hafif Türkçe model |
| **balbal-v2-manas** | Türkçe + İngilizce | yok | CPU | doğal Türkçede en yüksek doğruluk |
| **Whisper large-v3-turbo** | 30 çekirdek dil | var | CPU / AMD / CUDA | model kartı 99 dil der, Vulkan ve CUDA |
| **Parakeet TDT 0.6B v2** | İngilizce | var | CPU / CUDA | CPU'da çok hızlı |
| **Parakeet TDT 0.6B v3** | 25 Avrupa dili | var | CPU / CUDA | Türkçe yok |
| **Qwen3-ASR 1.7B** | 30 | var (hizalayıcı) | yalnız CUDA | açık ağırlık İngilizce zirvesi |
| **Cohere Transcribe 03-2026** | 14 | var (10 ms) | GPU / ONNX | Hugging Face hesap onayı (`HF_TOKEN`) |

Onaylı modeli indirmeden önce ortamda `HF_TOKEN` (veya `HUGGING_FACE_HUB_TOKEN`) tanımla; anahtar yalnız `huggingface.co` adresine gider, hiçbir dosyaya yazılmaz.

## Dosyalar nerede

| Ne | Nerede |
|---|---|
| Program | `C:\Program Files\VoxoraStudio` |
| Ayarlar, geçmiş, çıktılar, loglar | `%LOCALAPPDATA%\VoxoraStudio` |
| Motorlar | `%LOCALAPPDATA%\VoxoraStudio\engines` |
| Modeller | `%LOCALAPPDATA%\VoxoraStudio\models` |
| Güncellemeler | `%LOCALAPPDATA%\VoxoraStudio\updates` |

Ayrım şundan: kurulum program klasörünü tepeden tırnağa değiştirir. Dışarıdaki kullanıcı verisi her güncellemeden sağ çıkar.

## Ortam değişkenleri

| Değişken | Etkisi |
|---|---|
| `VOXORA_SHOW_CONSOLE` | başlatıcı açılırken konsol penceresini görünür tutar |
| `VOXORA_HIDDEN` | görünür pencere olmadan, gizli başlatır |

`run.bat` ayrıca adlandırma değişikliğinden önceki `TXTOTTS_SHOW_CONSOLE` ve `TXTOTTS_HIDDEN` adlarını takma ad olarak kabul eder; eski başlatıcıya göre yazılmış betikler çalışmaya devam eder. İkisi de tanımlıysa yeni `VOXORA_*` adları kazanır.

## Kaynaktan derleme

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Duman testi ve paketleme:

```powershell
.\.venv\Scripts\python.exe smoke_test.py
```

`smoke_test.py` birim testlerini, kritik ve yerel içe aktarma denetimlerini, ortam denetimini ve isteğe bağlı entegrasyon çalıştırmasını koşar. Paketleme, projenin derleme betikleriyle kurulum dosyasını üretir; sürüm `app/version.py` içinde yaşar.

## Bilinmesi gereken sınırlar

- EMA Lightning yalnız Türkçe ve tek ses. Amaç zaten bu — hızlı ve her zaman hazır yol.
- VoxCPM2 ve Trendyol-TTS AMD veya Intel GPU'da kullanılamaz; kartlar, aksini iddia etmek yerine indirmeyi kapatır. Qwen3-ASR da CUDA ister. `voxcpm>=2.0` pip çalışma zamanı kurulumu şu an Python 3.10–3.12 kaynak kurulumlarına yöneliktir (paketlenmiş/frozen derlemelerde çalışma zamanı pip kurulumu engellenir).
- balbal-v2 ve balbal-v2-manas zaman damgası üretmez; bu modellerde SRT ve VTT dışa aktarımı kapalı kalır.
- Parakeet v3 ve Cohere Transcribe Türkçeyi kapsamaz; her kartın dil rozeti bunu yazar.
- Chatterbox CPU'da uzun metinde yavaştır; başlamadan parça ilerlemesi ve süre tahmini gösterilir.
- Cohere Transcribe Hugging Face'te onaylıdır; `HF_TOKEN` yoksa indirme yeniden denemek yerine açık bir hatayla durur.
- Arşivden silmek dosyaları Geri Dönüşüm'e taşır; disk alanı ancak kutu boşaltıldığında geri kazanılır.

## Lisans

MIT — bkz. [LICENSE](./LICENSE).
