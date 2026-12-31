# trace-beacon

[English Documentation](README.md)

[![CI](https://github.com/MahmudGURPINAR/trace-beacon/actions/workflows/ci.yml/badge.svg)](https://github.com/MahmudGURPINAR/trace-beacon/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

`trace-beacon`, Python ve JavaScript uygulamalarının çalışma zamanında ürettiği istisnaları HTTP üzerinden toplayan, hassas verileri diske yazmadan önce maskeleyen, tekrarlı hataları deterministik parmak izleriyle gruplayan, yeniden açılmaları ve ani hata sıçramalarını algılayıp Server-Sent Events (SSE) ile web paneline canlı aktaran hafif ve kendi sunucunuzda barındırabileceğiniz bir hata izleme platformudur. Harici veritabanı veya mesaj kuyruğu gerektirmez; tüm durum SQLite WAL üzerinde yönetilir.

![trace-beacon canlı hata akışı paneli](docs/images/dashboard.png)

## Temel Özellikler

- **Hash'li Doğrulama ve Sınırlı Hız Sınırlandırma (`POST /api/v1/ingest`):** İndekslenmiş 12 karakterli ön ek (`api_key_prefix`) ve SHA-256 `api_key_hash` üzerinden sabit zamanlı (`secrets.compare_digest`) `X-API-Key` doğrulaması, katı Pydantic v2 şema denetimi (`extra="forbid"`, `extra` + `request_context` toplam 64 KB UTF-8 JSON boyut sınırı) ve süresi dolan anahtarları periyodik temizleyen `max_keys` tavanlı kayan pencereli Rate Limiter (varsayılan: proje başına 60 olay/dk, IP başına 120 istek/dk; aşımda `429 Too Many Requests` + `Retry-After`).
- **Deterministik Parmak İzi (Fingerprinting):** Python yığın izlerinde en içteki çerçeveyi, V8/Node, Firefox ve Safari izlerinde ise en üstteki çerçeveyi ayıklar; tam dosya yolları ile satır/sütun numaralarını temizleyip `error_type | filename | function_name` bileşiminden SHA-256 parmak izi üretir. Çerçevesiz hatalarda sayısal ve onaltılık değerleri normalize ederek gruplama yapar.
- **Luhn Kontrollü Sunucu Taraflı PII Maskeleme:** Olaylar SQLite'a yazılmadan önce iç içe sözlük, liste ve metinlerdeki `password`, `passwd`, `pwd`, `token`, `access_token`, `refresh_token`, `secret`, `authorization`, `api_key`, `apikey`, `x_api_key`, `credit_card`, `card_number`, `cvv`, `cookie`, `set_cookie`, `session`, `session_id`, `jwt`, `private_key` anahtarları ile e-posta, Bearer belirteçleri, satır içi `anahtar=değer` sırları ve Luhn doğrulamasından geçen kredi kartı numaraları (13 haneli Unix milisaniye zaman damgaları ve sıradan sipariş numaraları bozulmadan) `"[MASKED]"` olarak sansürlenir.
- **Otomatik Yeniden Açılma (Regression) ve Güvenli Arama:** `Çözüldü` (`resolved`) işaretlenen bir hata aynı parmak iziyle yeniden geldiğinde otomatik olarak `Yeniden Açıldı` (`reopened`) durumuna geçer ve listenin en üstüne taşınır (`last_seen DESC`). `Yoksayıldı` (`ignored`) durumundaki hatalar sessizce korunur. Metin araması SQL `LIKE` joker karakterlerini (`\`, `%`, `_`) kaçırarak güvenli çalışır.
- **Kayan Pencereli Sıçrama Uyarısı ve Çok Sekmeli SSE Senkronizasyonu:** Proje bazlı kayan pencerede (varsayılan: 5 dakikada 10+ olay, 5 dakika soğuma süresi) ani artışları yakalar, veritabanına aktif uyarı kaydı yazar, `spike_alert` olayıyla anında bildirir ve uyarı kapatıldığında açık sekmeleri `alert_acknowledged` SSE olayıyla senkronize eder.
- **Sıfır Bağımlılıklı ve Fail-Safe SDK'lar:**
  - **Python SDK** (`sdks/python/trace_beacon.py`): Yalnızca standart kütüphane (Python 3.9+), sınırlı kuyruklu arka plan iş parçacığı, isteğe bağlı `sys.excepthook` zincirleme ve katı HTTP/HTTPS şema kontrolü; sunucu kapalıyken uygulamayı engellemez.
  - **JavaScript SDK** (`sdks/js/trace-beacon.js`): Yerleşik `fetch` kullanan ESM modülü; tarayıcılarda `window.onerror` + `unhandledrejection` dinleyicilerini otomatik bağlar, Node.js 20+ uyumludur ve ağ hatalarında sessizce düşer.
- **Gerçek Zamanlı Web Paneli:** 60/30 nötr koyu ve açık tema mimarisi, `#FF5A1F` Sinyal Turuncusu vurgusu, `Barlow Condensed` / `DM Sans` / `JetBrains Mono` tipografisi, canlı SSE bağlantı göstergesi, gerçek son 24 saatlik yoğunluk grafiği, tek genişlikli (monospace) Stack Trace ve vurgulu `[MASKED]` alanlarıyla hata detayı görünümü, tek seferlik API Key oluşturma kutusu ve yerleşik canlı SDK test ekranı sunar. İlk açılışta sıfır sahte hata üretir; yalnızca kullanıma hazır bir varsayılan proje oluşturur.

## Sistem Tasarımı ve Veri Akışı

```mermaid
flowchart LR
    A["Python / JS SDK"] --> B["Veri Toplama API & Rate Limiter"]
    B --> C["PII Maskeleme (Luhn)"]
    C --> D["Deterministik Parmak İzi"]
    D --> E["SQLite (WAL)"]
    E --> F["Yeniden Açılma & Sıçrama Motoru"]
    F --> G["SSE Akışı"]
    G --> H["Web Paneli"]
```

### Teknik Tasarım Kararları

- **SQLite WAL ve `BEGIN IMMEDIATE` İşlemleri:** Yerel geliştirme ve tek sunuculu kurulumlarda PostgreSQL veya Redis bağımlılığını ortadan kaldırırken, aynı yeni parmak izine eşzamanlı gelen isteklerde `IntegrityError` yarış koşullarını önler.
- **Hash'li API Anahtarları ve Veri Kayıpsız Migrasyon:** SQLite'da yalnızca indekslenmiş 12 karakterli `api_key_prefix` ve SHA-256 `api_key_hash` saklanır. Eski düz metin şemalı veritabanları açılışta mevcut `issues`, `events` ve `spike_alerts` kayıtlarını kaybetmeden otomatik dönüştürülür.
- **Süreç İçi SSE Dağıtıcısı:** Her abone için sınırlı kuyruk ve 15 saniyelik canlı tutma (heartbeat) sinyali kullanır; yavaş istemciler veri alımını yavaşlatmaz, kapanan sekmeler anında temizlenir.
- **Sıfır Bağımlılıklı SDK'lar:** Uygulamanıza ek üçüncü parti paket çatışması getirmeden tek bir dosya kopyalayarak veya yerel paket kurulumuyla saniyeler içinde entegre edilebilir.

## Yerel Demo Güvenlik Sınırı

`trace-beacon` öncelikli olarak yerel geliştirme ve güvenilir tek sunuculu iç ağ kullanımları için tasarlanmıştır. Güvenlik sınırı şeffaf biçimde tanımlıdır:

- **Hash'li Anahtar Saklama ve Tek Seferlik Gösterim:** Proje API anahtarları SQLite'da asla düz metin saklanmaz ve `GET /api/v1/projects` yanıtında dışarı verilmez (yalnızca maskelenmiş 12 karakterli `api_key_prefix` döner). Tam `api_key` yalnızca `POST /api/v1/projects` oluşturma yanıtında bir kez gösterilir.
- **Opsiyonel Yönetim Belirteci (`TRACE_BEACON_ADMIN_TOKEN`):** `TRACE_BEACON_ADMIN_TOKEN` boş bırakıldığında yerel demo modu sürtünmesiz kullanım için açıktır. Dolu olduğunda tüm değişiklik yapan yönetim uçları (`POST/DELETE /api/v1/projects`, `DELETE /api/v1/projects/{id}/events`, `PATCH /api/v1/issues/{id}/status`, `PATCH /api/v1/alerts/{id}/acknowledge`, `POST /api/v1/lab/trigger`, `POST /api/v1/lab/demo-session`) `X-Admin-Token` başlığını `secrets.compare_digest` ile doğrular (eksik/hatalıysa `401 Unauthorized`).
- **Kısıtlı Geçici Test Lab Oturumu:** Test Laboratuvarı tarayıcı JS SDK tetikleyicileri `POST /api/v1/lab/demo-session` ucunu kullanır; bu uç yalnızca yerleşik `"Varsayılan Demo Projesi"` için 60 saniye ömürlü, RAM içi geçici `tb_lab_` anahtarı üretir. Kullanıcıların oluşturduğu projelerin tam anahtarları hiçbir `GET` ucundan dışarı sızmaz.
- **Localhost Dışına Açarken:** Okuma uçları (`GET /api/v1/issues`, `/projects`, `/alerts`, `/stats/hourly`, `/stream`) çok kullanıcılı RBAC veya TLS sonlandırma içermez. `127.0.0.1` dışına açacaksanız kimlik doğrulamalı ve TLS sonlandırmalı bir ters vekil (reverse proxy) arkasına yerleştirin, `TRACE_BEACON_ADMIN_TOKEN` tanımlayın, `TRACE_BEACON_CORS_ORIGINS` listesini daraltın ve `TRACE_BEACON_FORWARDED_ALLOW_IPS` değerini yalnızca güvendiğiniz proxy CIDR aralıklarıyla sınırlayın (asla `*` kullanmayın).
- **Non-Root Konteyner Çalışma Zamanı:** Docker imajı backend servisini `appuser` ile (`--proxy-headers` ve özel ağ varsayılanlı `--forwarded-allow-ips` ile), frontend servisini ise yetkisiz `5174` portunda `nginxinc/nginx-unprivileged:1.27-alpine` ile çalıştırır.

## Görsel İnceleme

### Hata Detayı ve Sunucu Taraflı PII Maskeleme

Gelen her hata mesajı, yığın izi, istek bağlamı ve ek veri paketi veritabanına yazılmadan önce sunucu tarafında temizlenir. Maskelenen alanlar hata detay görünümünde Stack Trace ve SHA-256 parmak iziyle birlikte belirgin biçimde vurgulanır:

![Stack Trace ve maskelenmiş PII alanlarını gösteren hata detayı görünümü](docs/images/pii-masking.png)

### Canlı Sıçrama Uyarısı Şeridi

Bir proje kayan pencere eşiğini aştığında `trace-beacon` sıçrama uyarısı üretir ve SSE üzerinden hata akışının en üstünde `3px` kritik kenarlıklı, kapatılabilir bir uyarı şeridi gösterir:

![24 saatlik grafik ve hata akışı üzerinde aktif sıçrama uyarısı şeridi](docs/images/spike-alert.png)

### Tek Tıkla Açık Tema

Web paneli yüksek kontrastlı koyu temayla (`#0A0A0A` / `#111111`) açılır ve üst çubuktan tek tıkla WCAG AA uyumlu açık temaya (`#FFFFFF` / `#FAFAFA`) geçer:

![trace-beacon açık tema hata akışı paneli](docs/images/dashboard-light.png)

## Hızlı Başlangıç ve Kurulum

### 1. Docker ile Hızlı Başlangıç (Önerilen)

Docker ve Docker Compose kuruluysa tek komutla tüm sistemi başlatabilirsiniz:

```bash
docker compose up --build
```

- **Web Paneli:** `http://localhost:5174` (non-root `nginxinc/nginx-unprivileged` üretim derlemesini sunar; `/api/` ve SSE `/api/v1/stream` isteklerini backend servisine yönlendirir)
- **Backend API:** `http://localhost:8010` (`/health` sağlık kontrolü ucu)
- **Kalıcı Depolama:** SQLite veritabanı ve WAL dosyaları `trace_beacon_data` Docker birimi (`/app/data/trace_beacon.db`) üzerinde saklanır.

Konteynerleri durdurmak için `docker compose down` komutunu kullanabilirsiniz (kalıcı veriyi de silmek için `-v` ekleyin).

### 2. Manuel Kurulum

**Gereksinimler:** Python 3.11+ (3.13 üzerinde test edildi) ve Node.js 20+ (22 üzerinde test edildi).

#### Linux / macOS

```bash
# Terminal 1 — Backend (http://127.0.0.1:8010)
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010

# Terminal 2 — Frontend (http://localhost:5174)
cd frontend
npm ci
npm run dev
```

#### Windows (PowerShell)

```powershell
# Terminal 1 — Backend (http://127.0.0.1:8010)
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010

# Terminal 2 — Frontend (http://localhost:5174)
npm --prefix frontend ci
npm --prefix frontend run dev
```

Tarayıcıda `http://localhost:5174` adresini açın. Paneldeki yerleşik canlı SDK test ekranından gerçek Python ve tarayıcı JavaScript hatalarını anında tetikleyebilirsiniz.

### 3. 3 Satırda SDK Entegrasyonu

Paneldeki **Projeler & SDK** sekmesinden yeni bir proje oluşturup tek seferlik gösterilen `API Key` değerini kopyalayın.

#### Python SDK (Sıfır Bağımlılık)

`sdks/python/trace_beacon.py` dosyasını projenize ekleyebilir veya yerel paket olarak kurabilirsiniz (`pip install -e sdks/python`):

```python
import trace_beacon

trace_beacon.init("http://127.0.0.1:8010", "tb_live_PROJE_API_KEY", environment="production")
trace_beacon.capture_exception(ZeroDivisionError("division by zero"), extra={"order_id": 42})
```

#### JavaScript SDK (Tarayıcı ve Node.js 20+)

`sdks/js/trace-beacon.js` dosyasını ES modülü olarak içe aktarabilirsiniz (tarayıcıda `window.onerror` ve `unhandledrejection` otomatik bağlanır):

```javascript
import traceBeacon from "./sdks/js/trace-beacon.js";

traceBeacon.init("http://127.0.0.1:8010", "tb_live_PROJE_API_KEY", { environment: "production" });
traceBeacon.captureException(new TypeError("Sepet toplami okunamadi"), { extra: { route: "/checkout" } });
```

### 4. Testler ve Güvenlik Taramaları

#### Linux / macOS

```bash
pip install -r backend/requirements-dev.txt
ruff check .
pytest backend/tests -v
bandit -c pyproject.toml -r backend sdks/python

cd frontend && npx tsc --noEmit && npm run build
```

#### Windows (PowerShell)

```powershell
.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m pytest backend\tests -v
.venv\Scripts\python.exe -m bandit -c pyproject.toml -r backend sdks/python

Push-Location frontend; npx tsc --noEmit; npm run build; Pop-Location
```

> **Opsiyonel Windows kısayolu:** Windows kullanıcıları depo kökündeki `Baslat.bat` dosyasını çalıştırarak `.venv`/`node_modules` kurulumunu, yerel sunucuların (`8010` + `5174`) başlatılmasını ve tarayıcının açılmasını tek adımda gerçekleştirebilir.

## Yapılandırma

Tüm çalışma zamanı parametreleri ortam değişkenleriyle özelleştirilebilir:

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `TRACE_BEACON_DB_PATH` | `backend/data/trace_beacon.db` | SQLite veritabanı dosya yolu |
| `TRACE_BEACON_HOST` | `127.0.0.1` | Backend dinleme adresi |
| `TRACE_BEACON_PORT` | `8010` | Backend HTTP portu |
| `TRACE_BEACON_ADMIN_TOKEN` | *(boş)* | Doluysa değişiklik yapan yönetim uçlarını `X-Admin-Token` (`secrets.compare_digest`) ile korur; boşsa yerel demo modu açık kalır |
| `TRACE_BEACON_FORWARDED_ALLOW_IPS` | `127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` | Docker içinde uvicorn `--forwarded-allow-ips` parametresine aktarılan güvenilir proxy IP/CIDR listesi (asla `*` yapmayın) |
| `TRACE_BEACON_CORS_ORIGINS` | `http://localhost:5174,http://127.0.0.1:5174` | Virgülle ayrılmış ek izinli CORS kaynakları |
| `TRACE_BEACON_LAB_INGEST_BASE_URL` | *(otomatik; Docker: `http://127.0.0.1:8010`)* | `/api/v1/lab/trigger` ucunun canlı Python SDK olaylarını gönderdiği taban adres (boşsa loopback istek adresinden veya wildcard host'ta `http://127.0.0.1:<port>` değerinden çözümlenir) |
| `TRACE_BEACON_RATE_LIMIT_WINDOW_SECONDS` | `60` | Hız sınırlayıcı kayan pencere süresi (saniye) |
| `TRACE_BEACON_RATE_LIMIT_PROJECT` | `60` | Pencere başına proje olay üst sınırı |
| `TRACE_BEACON_RATE_LIMIT_IP` | `120` | Pencere başına istemci IP istek üst sınırı |
| `TRACE_BEACON_SPIKE_WINDOW_MINUTES` | `5` | Sıçrama uyarısı değerlendirme penceresi (dakika) |
| `TRACE_BEACON_SPIKE_THRESHOLD` | `10` | Sıçrama uyarısını tetikleyen olay eşiği |
| `TRACE_BEACON_SPIKE_COOLDOWN_MINUTES` | `5` | Aynı proje için iki uyarı arasındaki bekleme süresi |
| `VITE_API_BASE_URL` | `http://127.0.0.1:8010` | Frontend API taban adresi (Nginx proxy arkasında `/` kullanılır) |
| `VITE_ADMIN_TOKEN` | *(boş)* | `TRACE_BEACON_ADMIN_TOKEN` etkinse frontend yönetim isteklerine eklenen opsiyonel `X-Admin-Token` değeri |

## API Özeti

| Metot | Uç | Açıklama |
|---|---|---|
| `GET` | `/health` | Sağlık kontrolü (`{"status": "ok"}`) |
| `POST` | `/api/v1/ingest` | Hata olayı gönderimi (`X-API-Key` başlığı zorunlu; `extra` + `request_context` toplam 64 KB sınırı) |
| `GET` | `/api/v1/projects` | Projeleri maskelenmiş `api_key_prefix` ile listeler (ham `api_key` döndürmez) |
| `POST` | `/api/v1/projects` | Yeni proje oluşturur ve tam `api_key` değerini yalnızca bir kez döndürür (opsiyonel `X-Admin-Token`) |
| `DELETE` | `/api/v1/projects/{id}/events` | Projenin tüm hata, olay ve uyarı kayıtlarını temizler (opsiyonel `X-Admin-Token`) |
| `DELETE` | `/api/v1/projects/{id}` | Projeyi ve bağlı tüm kayıtları siler (opsiyonel `X-Admin-Token`) |
| `GET` | `/api/v1/issues` | Kaçışlı `LIKE` aramasıyla gruplanmış hata listesi (`project_id`, `status`, `q`, `limit`, `offset`) |
| `GET` | `/api/v1/issues/{id}` | Hata detayı, Stack Trace, maskelenmiş Payload ve son olaylar |
| `PATCH` | `/api/v1/issues/{id}/status` | Durum güncelleme (`open`, `reopened`, `resolved`, `ignored`) (opsiyonel `X-Admin-Token`) |
| `GET` | `/api/v1/stats/hourly` | Son 24 saatlik gerçek UTC saatlik olay sayıları |
| `GET` | `/api/v1/alerts` | Sıçrama uyarılarını listeleme (`project_id`, `active_only`) |
| `PATCH` | `/api/v1/alerts/{id}/acknowledge` | Aktif sıçrama uyarısını kapatır ve SSE `alert_acknowledged` yayınlar (opsiyonel `X-Admin-Token`) |
| `GET` | `/api/v1/stream` | Canlı Server-Sent Events (SSE) akışı (`event_ingested`, `issue_updated`, `spike_alert`, `alert_acknowledged`, `project_cleared`, `project_deleted`) |
| `POST` | `/api/v1/lab/trigger` | Gerçek Python SDK istisnaları gönderen yerleşik canlı SDK test ucu (opsiyonel `X-Admin-Token`) |
| `POST` | `/api/v1/lab/demo-session` | Yalnızca varsayılan demo projesi için 60 sn ömürlü, RAM içi geçici `tb_lab_` anahtarı üretir (opsiyonel `X-Admin-Token`) |

## Klasör Yapısı

```text
trace-beacon/
├── Dockerfile                  # Non-root backend (FastAPI) ve frontend (Vite + nginx-unprivileged) hedefleri
├── docker-compose.yml          # Kalıcı SQLite birimli ve sağlık kontrollü tek komutluk kurulum
├── pyproject.toml              # Sıkı Ruff (E/F/I/UP/B), Bandit ve Pytest yapılandırması
├── .github/workflows/ci.yml    # Otomatik Ruff, Pytest, Bandit, TypeScript ve Vite derleme CI akışı
├── backend/
│   ├── requirements.txt        # Sabitlenmiş çalışma zamanı bağımlılıkları
│   ├── requirements-dev.txt    # Sabitlenmiş lint, test ve statik güvenlik araçları
│   ├── app/                    # FastAPI yönlendiricileri, auth, SQLite WAL, maskeleme, parmak izi, SSE
│   └── tests/                  # Birim, güvenlik, migrasyon, eşzamanlılık ve canlı Python/JS SDK testleri
├── sdks/
│   ├── python/                 # Sıfır bağımlılıklı Python SDK + pyproject.toml
│   └── js/                     # Tarayıcı ve Node.js 20+ uyumlu sıfır bağımlılıklı ESM SDK
├── frontend/                   # React 19 + TypeScript + Vite + Tailwind CSS v4 web paneli
├── docs/images/                # Koyu ve açık tema ekran görüntüleri (1440x900)
└── LICENSE                     # MIT Lisansı
```

## Lisans

[MIT Lisansı](LICENSE) altında yayımlanmıştır.
