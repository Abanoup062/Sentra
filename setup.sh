#!/usr/bin/env bash
# Sentra one-click setup (macOS / Linux). See docs/RUN_LOCAL.md for the full guide.
# No secrets are stored in this file; values go into .env only.
set -e
cd "$(dirname "$0")"

echo "==============================================="
echo "  Sentra AI Gateway - one-click setup"
echo "==============================================="

# 1. Docker must be installed and running
if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: Docker is not installed. Install Docker Desktop first: https://www.docker.com/products/docker-desktop"
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "ERROR: Docker is not running. Start Docker Desktop, wait until it says 'running', then run this script again."
  exit 1
fi
echo "[ok] Docker is running"

# 2. Create .env from the template if missing
if [ ! -f .env ]; then
  cp .env.example .env
  echo "[ok] Created .env from .env.example"
else
  echo "[ok] .env already exists"
fi

# Helper: replace the value of KEY=... in .env (or append the line if absent)
set_env() {
  key="$1"; val="$2"
  if grep -q "^${key}=" .env; then
    sed -i.bak "s|^${key}=.*|${key}=${val}|" .env && rm -f .env.bak
  else
    printf '%s=%s\n' "$key" "$val" >> .env
  fi
}

# 3. Keyless demo mode (answers come from a built-in mock; all security features still work)
set_env MOCK_LLM true
echo "[ok] MOCK_LLM=true (demo works without an LLM key; add OPENAI_API_KEY later for real answers)"

# 4. Supabase values: reuse existing, else read sentra-keys.txt if present, else ask
KEYS_FILE="sentra-keys.txt"
need_value() {
  key="$1"; hint="$2"
  cur=$(grep "^${key}=" .env | cut -d= -f2- || true)
  case "$cur" in
    ""|*your-*|*xxxxx*|*changeme*)
      val=""
      if [ -f "$KEYS_FILE" ]; then
        val=$(grep "^${key}=" "$KEYS_FILE" | cut -d= -f2- || true)
      fi
      if [ -z "$val" ]; then
        echo ""
        echo "Needed: $key"
        echo "  ($hint)"
        read -r -p "  Paste the value and press Enter: " val
      fi
      set_env "$key" "$val"
      echo "[ok] $key saved to .env"
      ;;
    *)
      echo "[ok] $key already set"
      ;;
  esac
}

echo ""
echo "-- Supabase configuration (free project at https://supabase.com, see docs/RUN_LOCAL.md step 2) --"
need_value NEXT_PUBLIC_SUPABASE_URL "Supabase Dashboard -> Settings -> API -> Project URL"
need_value NEXT_PUBLIC_SUPABASE_ANON_KEY "Settings -> API -> anon public key"
need_value SUPABASE_SERVICE_ROLE_KEY "Settings -> API -> service_role key (click Reveal)"
need_value SUPABASE_JWT_SECRET "Settings -> API -> JWT Secret"
need_value DATABASE_URL "Settings -> Database -> Connection string (Session pooler, port 6543), starting with postgresql+asyncpg://"

# 5. Download the AI security model (~68 MB) when Python is available
if command -v python3 >/dev/null 2>&1; then
  if [ ! -f backend/app/security/weights/transformer/model-int8.onnx ]; then
    echo ""
    echo "-- Downloading the multilingual security model (~68 MB, one time) --"
    python3 backend/benchmarks/fetch_transformer_model.py || echo "  (download failed - the built-in fallback model will be used instead)"
  else
    echo "[ok] Transformer model already downloaded"
  fi
else
  echo "[note] python3 not found - skipping the model download; the built-in fallback model will be used"
fi

# 6. Build and start
PORT=$(grep "^FRONTEND_PORT=" .env | cut -d= -f2- || true)
PORT=${PORT:-3100}
echo ""
echo "-- Building and starting Sentra (first time takes 5-15 minutes) --"
docker compose -f infrastructure/docker-compose.yml --env-file .env up --build -d

echo ""
echo "==============================================="
echo "  Sentra is starting. Open: http://localhost:${PORT}"
echo "  First time? Sign up in the app, then make yourself"
echo "  admin with one SQL line - see docs/RUN_LOCAL.md step 7."
echo "  Logs: docker compose -f infrastructure/docker-compose.yml logs -f"
echo "  Stop: docker compose -f infrastructure/docker-compose.yml down"
echo "==============================================="
