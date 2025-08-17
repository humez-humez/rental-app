# Rental Settlement Fullstack App

## Start

1. Skonfiguruj `.env` w backend (wstaw App Password z Google do SMTP_PASS).
2. Uruchom backend i bazę:
   ```bash
   docker compose up --build
   ```
   API: http://localhost:8000/docs

3. Frontend:
   ```bash
   cd frontend
   npm install
   export NEXT_PUBLIC_API_BASE=http://localhost:8000
   npm run dev
   ```
   Frontend: http://localhost:3000
