@echo off
setlocal EnableExtensions

chcp 65001 >nul
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

set "BACKEND_PORT=8010"
set "FRONTEND_PORT=5174"
set "BACKEND_URL=http://127.0.0.1:%BACKEND_PORT%/health"
set "FRONTEND_URL=http://localhost:%FRONTEND_PORT%"
set "VENV_PYTHON=%ROOT%\.venv\Scripts\python.exe"

echo.
echo ============================================================
echo   trace-beacon Baslatiliyor
echo   Backend  : http://127.0.0.1:%BACKEND_PORT%
echo   Frontend : %FRONTEND_URL%
echo ============================================================
echo.

where node >nul 2>&1
if errorlevel 1 (
    echo [HATA] Node.js bulunamadi. Lutfen Node.js 20+ kurup tekrar deneyin.
    pause
    exit /b 1
)

where npm >nul 2>&1
if errorlevel 1 (
    echo [HATA] npm bulunamadi. Lutfen Node.js / npm kurulumunu kontrol edin.
    pause
    exit /b 1
)

if not exist "%VENV_PYTHON%" (
    echo [BILGI] .venv bulunamadi, Python sanal ortami olusturuluyor...
    where python >nul 2>&1
    if errorlevel 1 (
        echo [HATA] Python bulunamadi. Lutfen Python 3.11+ kurup tekrar deneyin.
        pause
        exit /b 1
    )
    python -m venv "%ROOT%\.venv"
    if errorlevel 1 (
        echo [HATA] .venv olusturulamadi.
        pause
        exit /b 1
    )
    echo [BILGI] Backend bagimliliklari kuruluyor...
    "%VENV_PYTHON%" -m pip install -r "%ROOT%\backend\requirements.txt"
    if errorlevel 1 (
        echo [HATA] Backend paket kurulumu basarisiz oldu.
        pause
        exit /b 1
    )
)

if not exist "%ROOT%\frontend\node_modules" (
    echo [BILGI] frontend\node_modules bulunamadi, npm install calistiriliyor...
    call npm --prefix "%ROOT%\frontend" install
    if errorlevel 1 (
        echo [HATA] Frontend paket kurulumu basarisiz oldu.
        pause
        exit /b 1
    )
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "if (Get-NetTCPConnection -LocalPort %BACKEND_PORT% -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 (
    echo [UYARI] Port %BACKEND_PORT% zaten kullanimda. Mevcut backend korunuyor.
) else (
    echo [1/2] Backend sunucusu baslatiliyor ^(127.0.0.1:%BACKEND_PORT%^)...
    start "trace-beacon Backend (%BACKEND_PORT%)" /D "%ROOT%" cmd /k ".venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port %BACKEND_PORT%"
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "if (Get-NetTCPConnection -LocalPort %FRONTEND_PORT% -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 (
    echo [UYARI] Port %FRONTEND_PORT% zaten kullanimda. Mevcut frontend korunuyor.
) else (
    echo [2/2] Frontend sunucusu baslatiliyor ^(localhost:%FRONTEND_PORT%^)...
    start "trace-beacon Frontend (%FRONTEND_PORT%)" /D "%ROOT%" cmd /k "npm --prefix frontend run dev"
)

echo.
echo [BILGI] Sunucularin hazir olmasi bekleniyor ^(en fazla 30 sn^)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$deadline = (Get-Date).AddSeconds(30); $b = $false; $f = $false; while ((Get-Date) -lt $deadline) { if (-not $b) { try { if ((Invoke-WebRequest -UseBasicParsing -Uri '%BACKEND_URL%' -TimeoutSec 2).StatusCode -eq 200) { $b = $true } } catch {} }; if (-not $f) { try { if ((Invoke-WebRequest -UseBasicParsing -Uri '%FRONTEND_URL%' -TimeoutSec 2).StatusCode -eq 200) { $f = $true } } catch {} }; if ($b -and $f) { exit 0 }; Start-Sleep -Milliseconds 500 }; exit 1"

if errorlevel 1 (
    echo [UYARI] Sunucular 30 saniye icinde tamamen hazir olamadi.
    echo         Acilan Backend/Frontend pencerelerindeki ciktilari kontrol edin.
    echo         Hazir oldugunda tarayicida %FRONTEND_URL% adresini acabilirsiniz.
    pause
    exit /b 1
)

echo [HAZIR] Backend ve Frontend ayakta. Tarayici aciliyor: %FRONTEND_URL%
start "" "%FRONTEND_URL%"
echo.
echo Durdurmak icin acilan Backend ^(8010^) ve Frontend ^(5174^) pencerelerini kapatmaniz yeterlidir.
echo.
endlocal
exit /b 0
