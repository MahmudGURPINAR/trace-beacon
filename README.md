# trace-beacon

`trace-beacon`, Python ve JavaScript projelerinin çalışma anında ürettiği istisnaları yakalayan, parmak iziyle gruplayan, hassas verileri maskeleyen, yeniden açılmaları ve ani hata sıçramalarını tespit eden hafif ve yerel bir hata izleme platformudur (Mini-Sentry).

## Özellikler

- **Veri Toplama API'si (`POST /api/v1/ingest`):** `X-API-Key` ile proje bazlı doğrulama, Pydantic v2 şema kontrolü ve proje + IP bazlı kayan pencereli Rate Limit (`429 Too Many Requests` + `Retry-After`).
- **Deterministik Gruplama (Fingerprinting):** Hata sınıfı ve ana Stack Trace çerçevesinden (dosya adı + fonksiyon adı + hata sınıfı; Python, V8/Chrome/Node ve Firefox/Safari uyumlu) SHA-256 parmak izi üreterek tekrarlı olayları tek hata altında birleştirir.
- **Otomatik Yeniden Açılma (Regression Detection):** `Çözüldü` (`resolved`) durumundaki bir hata aynı parmak iziyle tekrar gelirse otomatik `Yeniden Açıldı` (`reopened`) durumuna geçirilir ve listenin üstüne çıkarılır.
- **Sunucu Taraflı PII Maskeleme:** Olay SQLite'a yazılmadan önce iç içe sözlük, liste ve metinlerdeki `password`, `passwd`, `pwd`, `token`, `access_token`, `refresh_token`, `secret`, `authorization`, `api_key`, `apikey`, `credit_card`, `card_number`, `cvv` anahtarları ile e-posta, kredi kartı ve Bearer kalıpları `"[MASKED]"` olarak sansürlenir.
- **Hata Sıçrama Uyarısı (Spike Alert):** Proje bazlı kayan pencerede (varsayılan: son 5 dakikada 10+ olay) soğuma (cooldown) kontrollü `spike_alerts` kaydı üretir ve panelde canlı gösterir.
- **Sıfır Bağımlılıklı ve Fail-Safe SDK'lar:**
  - Python SDK (`sdks/python/trace_beacon.py` + `pyproject.toml`): Yalnızca standart kütüphane, arka plan thread + kuyruk, sunucu kapalıyken uygulamayı çökertmez.
  - JavaScript SDK (`sdks/js/trace-beacon.js`): Yalnızca yerleşik `fetch`, tarayıcıda `window.onerror` + `unhandledrejection` ve Node 24 uyumlu, fail-safe.
- **Canlı Akış (SSE) ve Vercel / Geist Arayüzü:** Varsayılan koyu tema + tek tıkla açık/koyu tema geçişi, son 24 saat gerçek yoğunluk çubuk grafiği, Hata Detayı (Stack Trace + `[MASKED]` Payload), Projeler & 3 satırlık SDK Kurulumu ve gerçek SDK'lar üzerinden çalışan Test Laboratuvarı.
- **Sıfır Sahte Veri:** İlk açılışta veritabanında sahte hata kaydı bulunmaz; yalnızca kullanıma hazır `"Varsayılan Demo Projesi"` ve API Key otomatik oluşturulur.

## Gereksinimler

- Windows 10/11 (PowerShell)
- Python 3.11+
- Node.js 20+ ve npm

## Kurulum ve Çalıştırma

### 1. Tek Tıkla Başlatma (Önerilen)

Proje kök dizinindeki `Baslat.bat` dosyasını çalıştırın:

```bat
Baslat.bat
```

`Baslat.bat` eksikse `.venv` ve `frontend/node_modules` kurulumunu yapar, Backend'i `http://127.0.0.1:8010`, Frontend'i `http://localhost:5174` portunda başlatır ve her iki sunucu hazır olduğunda tarayıcıyı otomatik açar.

### 2. Manuel Kurulum ve Başlatma

```powershell
# Backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010

# Frontend (ikinci bir terminalde)
npm --prefix frontend install
npm --prefix frontend run dev
```

Tarayıcıda `http://localhost:5174` adresini açın.

## SDK Hızlı Başlangıç

Paneldeki **Projeler & SDK** sekmesinden seçili projenin `API Key` değerini kopyalayabilirsiniz.

### Python SDK (Sıfır Bağımlılık)

`sdks/python/trace_beacon.py` dosyasını projenize kopyalayabilir veya yerel paket olarak kurabilirsiniz:

```powershell
.venv\Scripts\python.exe -m pip install -e sdks\python
```

```python
import trace_beacon

trace_beacon.init("http://127.0.0.1:8010", "tb_live_PROJE_API_KEY", environment="development")

try:
    1 / 0
except Exception as err:
    trace_beacon.capture_exception(err, extra={"order_id": 42})
```

### JavaScript SDK (Tarayıcı & Node 24)

`sdks/js/trace-beacon.js` dosyasını doğrudan import edebilirsiniz:

```javascript
import traceBeacon from "./sdks/js/trace-beacon.js";

traceBeacon.init("http://127.0.0.1:8010", "tb_live_PROJE_API_KEY", { environment: "development" });
// window.onerror ve unhandledrejection otomatik yakalanır; manuel çağrı:
traceBeacon.captureException(new Error("Beklenmeyen istemci hatası"), { extra: { page: "/checkout" } });
```

## API Özeti

| Metot | Uç | Açıklama |
|---|---|---|
| `GET` | `/health` | Sağlık kontrolü |
| `POST` | `/api/v1/ingest` | Hata olayı gönderimi (`X-API-Key` zorunlu) |
| `GET` / `POST` | `/api/v1/projects` | Proje listeleme ve yeni proje oluşturma |
| `DELETE` | `/api/v1/projects/{id}/events` | Projenin tüm hata/olay/uyarı kayıtlarını temizleme |
| `DELETE` | `/api/v1/projects/{id}` | Projeyi ve bağlı tüm kayıtları silme |
| `GET` | `/api/v1/issues` | Hata listesi (`project_id`, `status`, `q`, `limit`, `offset`) |
| `GET` | `/api/v1/issues/{id}` | Hata detayı, Stack Trace ve maskelenmiş Payload |
| `PATCH` | `/api/v1/issues/{id}/status` | Durum güncelleme (`open`, `reopened`, `resolved`, `ignored`) |
| `GET` | `/api/v1/stats/hourly` | Son 24 saat gerçek saatlik hata yoğunluğu |
| `GET` | `/api/v1/alerts` | Aktif sıçrama uyarıları |
| `PATCH` | `/api/v1/alerts/{id}/acknowledge` | Sıçrama uyarısını kapatma |
| `GET` | `/api/v1/stream` | Canlı Server-Sent Events (SSE) akışı |
| `POST` | `/api/v1/lab/trigger` | Gerçek Python SDK üzerinden canlı Test Laboratuvarı tetikleyici |

## Klasör Yapısı

```text
trace-beacon/
├── Baslat.bat                  # Tek tıkla yerel başlatıcı (8010 + 5174)
├── backend/
│   ├── requirements.txt        # Çalışma zamanı bağımlılıkları
│   ├── requirements-dev.txt    # Test ve güvenlik tarama araçları
│   ├── app/                    # FastAPI, SQLite WAL, scrubber, fingerprint, rate limit, spike, SSE
│   └── tests/                  # Pytest birim ve canlı 8010 + Node 24 entegrasyon testleri
├── sdks/
│   ├── python/                 # Sıfır bağımlılıklı Python SDK + pyproject.toml
│   └── js/                     # Sıfır bağımlılıklı tarayıcı + Node 24 JS SDK
└── frontend/                   # Vite + React + TypeScript + Tailwind v4 web paneli (5174)
```

## Test ve Güvenlik Doğrulaması

```powershell
# Geliştirme/test araçları (henüz kurulu değilse)
.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt

# Backend birim + canlı 8010 + Python/JS SDK entegrasyon testleri
.venv\Scripts\python.exe -m pytest backend\tests -v

# Python statik güvenlik taraması
.venv\Scripts\bandit.exe -r backend\app sdks\python

# Frontend tip kontrolü, üretim derlemesi ve paket güvenlik denetimi
npm --prefix frontend run typecheck
npm --prefix frontend run build
npm --prefix frontend audit
```
