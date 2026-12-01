@echo off
REM Sentra one-click setup (Windows). See docs\RUN_LOCAL.md for the full guide.
REM No secrets are stored in this file; values go into .env only.
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ===============================================
echo   Sentra AI Gateway - one-click setup
echo ===============================================

REM 1. Docker must be installed and running
where docker >nul 2>nul
if errorlevel 1 (
  echo ERROR: Docker is not installed. Install Docker Desktop first: https://www.docker.com/products/docker-desktop
  pause
  exit /b 1
)
docker info >nul 2>nul
if errorlevel 1 (
  echo ERROR: Docker is not running. Start Docker Desktop, wait until it says running, then run this file again.
  pause
  exit /b 1
)
echo [ok] Docker is running

REM 2. Create .env from the template if missing
if not exist .env (
  copy .env.example .env >nul
  echo [ok] Created .env from .env.example
) else (
  echo [ok] .env already exists
)

REM 3. Keyless demo mode
findstr /b /c:"MOCK_LLM=" .env >nul 2>nul
if errorlevel 1 (
  echo MOCK_LLM=true>>.env
) else (
  powershell -NoProfile -Command "(Get-Content .env) -replace '^MOCK_LLM=.*', 'MOCK_LLM=true' | Set-Content .env" >nul 2>nul
)
echo [ok] MOCK_LLM=true (demo works without an LLM key; add OPENAI_API_KEY later for real answers)

REM 4. Supabase values: reuse existing, else read sentra-keys.txt if present, else ask
echo.
echo -- Supabase configuration (free project at https://supabase.com, see docs\RUN_LOCAL.md step 2) --
call :need NEXT_PUBLIC_SUPABASE_URL "Settings -^> API -^> Project URL"
call :need NEXT_PUBLIC_SUPABASE_ANON_KEY "Settings -^> API -^> anon public key"
call :need SUPABASE_SERVICE_ROLE_KEY "Settings -^> API -^> service_role key (click Reveal)"
call :need SUPABASE_JWT_SECRET "Settings -^> API -^> JWT Secret"
call :need DATABASE_URL "Settings -^> Database -^> Connection string (Session pooler, port 6543), starting with postgresql+asyncpg://"

REM 5. Download the AI security model (~68 MB) when Python is available
where python >nul 2>nul
if not errorlevel 1 (
  if not exist backend\app\security\weights\transformer\model-int8.onnx (
    echo.
    echo -- Downloading the multilingual security model (~68 MB, one time) --
    python backend\benchmarks\fetch_transformer_model.py
    if errorlevel 1 echo   (download failed - the built-in fallback model will be used instead)
  ) else (
    echo [ok] Transformer model already downloaded
  )
) else (
  echo [note] python not found - skipping the model download; the built-in fallback model will be used
)

REM 6. Build and start
set PORT=3100
for /f "tokens=1,* delims==" %%A in ('findstr /b /c:"FRONTEND_PORT=" .env 2^>nul') do set PORT=%%B

echo.
echo -- Building and starting Sentra (first time takes 5-15 minutes) --
docker compose -f infrastructure\docker-compose.yml --env-file .env up --build -d
if errorlevel 1 (
  echo ERROR: docker compose failed. Read the messages above, fix, and re-run this file.
  pause
  exit /b 1
)

echo.
echo ===============================================
echo   Sentra is starting. Open: http://localhost:%PORT%
echo   First time? Sign up in the app, then make yourself
echo   admin with one SQL line - see docs\RUN_LOCAL.md step 7.
echo   Logs: docker compose -f infrastructure\docker-compose.yml logs -f
echo   Stop: docker compose -f infrastructure\docker-compose.yml down
echo ===============================================
pause
exit /b 0


REM ---- helper: fill one Supabase value ----
:need
set "KEY=%~1"
set "HINT=%~2"
set "CUR="
for /f "tokens=1,* delims==" %%A in ('findstr /b /c:"%KEY%=" .env 2^>nul') do set "CUR=%%B"
if not defined CUR goto fill
echo %CUR% | findstr /c:"your-" /c:"xxxxx" /c:"changeme" >nul
if not errorlevel 1 goto fill
echo [ok] %KEY% already set
goto :eof

:fill
set "VAL="
if exist sentra-keys.txt (
  for /f "tokens=1,* delims==" %%A in ('findstr /b /c:"%KEY%=" sentra-keys.txt 2^>nul') do set "VAL=%%B"
)
if not defined VAL (
  echo.
  echo Needed: %KEY%
  echo   ^(%HINT%^)
  set /p "VAL=  Paste the value and press Enter: "
)
findstr /b /c:"%KEY%=" .env >nul 2>nul
if errorlevel 1 (
  echo %KEY%=!VAL!>>.env
) else (
  powershell -NoProfile -Command "(Get-Content .env) -replace '^%KEY%=.*', '%KEY%=!VAL!' | Set-Content .env"
)
echo [ok] %KEY% saved to .env
goto :eof
