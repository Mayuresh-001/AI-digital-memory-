# Production Deployment Architecture — AI Digital Memory for Students

This project keeps the **GitHub Pages static frontend** (`https://mayuresh-001.github.io/AI-digital-memory-/`) cleanly decoupled from the **FastAPI + MySQL + OCR + Gemini backend**.

## 1. Provision a Managed MySQL 8+ Database
Use any managed MySQL provider (e.g., Aiven, PlanetScale, Railway MySQL, AWS RDS, or local MySQL Server 8.0):
```env
DATABASE_URL=mysql+pymysql://USERNAME:PASSWORD@HOST:3306/ai_digital_memory?charset=utf8mb4
```

## 2. Run Alembic Migrations & Migrate Existing SQLite Data
```bash
# Create all MySQL tables cleanly via Alembic
python -m alembic upgrade head

# (Optional) Migrate existing rows from data/digital_memory.db without losing IDs or user data
python scripts/migrate_sqlite_to_mysql.py --dry-run
python scripts/migrate_sqlite_to_mysql.py
```

## 3. Deploy the FastAPI Backend (with Tesseract OCR)
The included `Dockerfile` installs **Tesseract OCR**, runs `alembic upgrade head`, and starts `uvicorn backend.main:app`.
- **Render:** Connect the repo and deploy using `render.yaml`.
- **Railway / Fly.io:** Deploy using `Dockerfile` (or `Procfile`).
- Set these **backend-only** environment variables:
  - `DATABASE_URL` — your MySQL connection string
  - `JWT_SECRET_KEY` — long random string
  - `ACCESS_TOKEN_EXPIRE_HOURS` — default `168` (7 days)
  - `GEMINI_API_KEY` — *(optional)* enables Gemini Vision OCR, LLM summaries, grounded RAG answers & study recommendations
  - `GOOGLE_CLIENT_ID` — your Google OAuth 2.0 Web Client ID
  - `CORS_ORIGINS` — `https://mayuresh-001.github.io,http://127.0.0.1:8000`

Verify deployment health at: `GET https://<your-backend>/api/health` (never leaks secrets).

## 4. Point GitHub Pages Frontend at Your Hosted FastAPI Backend
In `static/js/app.js`, set:
```js
const DEFAULT_API_BASE = "https://<your-backend-host>/api";
```
Commit & push to `main`. GitHub Pages continues hosting the frontend while all API requests, JWT sessions, OCR, MySQL persistence, and Gemini RAG run securely on the backend.
