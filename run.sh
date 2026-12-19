#!/usr/bin/env bash
# Start RankScope on http://localhost:8000 (creates a virtualenv on first run)
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
# after an update: install any newly required packages
.venv/bin/python -c "import cryptography" 2>/dev/null || .venv/bin/pip install -q -r requirements.txt
# stronger password storage needs cryptography 44+; if this update fails (no internet) RankScope still starts
.venv/bin/python -c "from cryptography.hazmat.primitives.kdf.argon2 import Argon2id" 2>/dev/null || .venv/bin/pip install -q "cryptography>=44" tzdata 2>/dev/null || true
[ -f .env ] || cp .env.example .env
echo "RankScope running at http://localhost:8000"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
