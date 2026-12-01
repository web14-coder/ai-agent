# Ledgerly Business Manager

Ledgerly is a local business manager with token sign-in, persisted products and POS sales, a React dashboard, and CrewAI Product Manager, Product Reviewer, Sales, and Marketing agents using Google Gemini. Demo products and sales are explicitly marked `TEST`; agent analyses use saved records and do not invent business results.

## Stack

- `ai-service/`: Python 3.13 FastAPI API, SQLite persistence, bearer tokens, and CrewAI + Gemini agents
- `frontend/`: React, TypeScript, Vite

## Run locally

Use Python 3.13, `uv`, and Node.js 20.19 or newer. The backend uses SQLite and does not require PHP, Composer, or MySQL.

1. Configure and start the Python backend:

   ```powershell
   cd ai-service
   copy .env.example .env
   uv sync --python 3.13 --extra test
   python -m app.seed_demo
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
   ```

   Put `GEMINI_API_KEY` in `ai-service/.env`, never in React. The service reads the key when each agent starts. `GEMINI_MODEL` defaults to `gemini-3.8-flash`. Local database records are stored in `ai-service/data/ledgerly.sqlite`.

   The seed command only runs when `APP_ENV=local` and the configured database is SQLite. It prints a generated password only when it creates the local demo owner; the demo product SKU is `TEST-GEMINI-001`.

2. In another terminal, start the React app:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

   Vite proxies `/api` requests to FastAPI on port 8001.

## Authentication

There is no public account-registration endpoint. `POST /api/login` accepts an existing account and returns a bearer token compatible with existing password and token hashes. In the local SQLite demo only, the UI signs itself into the existing `owner@ledgerly.test` account through a loopback-only endpoint; it does not store a password in React. The temporary demo token expires after 12 hours. `DELETE /api/logout` revokes the current token.

## Live product-agent test

1. Open the local UI. It signs in to the seeded demo owner automatically; `python -m app.seed_demo` must have been run once.
2. The Product Manager starts its automatic schedule after sign-in. The dashboard header shows the active agent and current task while it is working.
3. Choose **Ask AI to add TEST product**. The Product Manager drafts one product and the same on-screen cursor enters every form field. The independent Product Reviewer checks the completed draft; only an approved draft is saved as a clearly labeled TEST record in local SQLite. Both agent runs are audited, and this workflow refuses to write outside local SQLite workspaces.
4. Choose **Analyze with Gemini** to review saved inventory. This action remains read-only and returns advice without changing products.
5. If the Gemini key or AI service is unavailable, the UI shows the error and the failed run is recorded instead of showing a fake success. If Gemini rejects the key, create a fresh key in Google AI Studio and replace `GEMINI_API_KEY` in `ai-service/.env`; never paste the key into chat or frontend code. Manual TEST product creation falls back to an explicitly labeled local synthetic draft if Gemini returns a quota/rate-limit response. **Analyze with Gemini** still requires Gemini and shows quota errors.
6. The browser tab remembers its temporary demo session. Automatic TEST product creation starts after sign-in and runs at most once per minute, up to 10 products. Scheduled drafts use the local synthetic generator immediately, so the schedule does not wait on Gemini; the Product Reviewer must approve each draft before it is saved. Manual product creation uses Gemini unless the quota fallback above is needed. The same visible cursor enters and reviews each form. Reviewer checks are local and deterministic. Use **Pause schedule** to stop automatic creation. Other temporary AI/API errors are shown and retried on the next scheduled cycle. Gemini usage may incur API charges for manual creation and analysis.

## Sales and marketing agents

- **Sales Manager** analyzes saved POS transactions and keeps TEST sales identified. The sales summary excludes TEST transactions; no report is generated when there are no saved sales.
- **Marketing Manager** can prepare an unpublished campaign draft from in-stock catalog products and saved sales. The dashboard distinguishes verified non-demo sales from TEST-only sales. Drafts are never published, discounts are never applied, and advertising spend is never initiated.
- WhatsApp, Facebook Messenger, Instagram messaging, ad publishing, refunds, and other external integrations are not connected in this local-test slice. Do not treat campaign drafts as sent or published.

## Local workspace modules

- **Inventory** shows saved stock, creates internal low-stock task drafts, and builds reports from SQLite records. The operations coordinator never places orders or edits products.
- **Customers** stores contacts locally. **Inbox** accepts messages entered by the owner and can prepare a generic reply draft; it does not connect to external inboxes or send messages.
- **Approvals** is the owner review queue for campaign and inbox drafts. **Tasks** holds internal inventory/inbox follow-ups, and **Reports** stores local overview, inventory, and sales snapshots with a per-report PDF download. Agents can create these internal artifacts but cannot edit business records or send/publish anything.
- Local task/report generation uses saved records and deterministic rules. Empty states are shown when the workspace has no matching data; the app does not invent customers, conversations, or sales.
- On **AI agents**, choose **Run full TEST cycle** to visibly create and review one TEST product, record one sale for that product through the normal POS, generate internal follow-up tasks and a saved overview report, then download the overview report as a PDF. It runs only when manually started; the TEST sale decrements only TEST stock and is excluded from real sales totals.
- Choose **Run CMS QA** to execute manual product, POS, customer, inbox/approval, task, report, form-safety, and data-isolation checks against a disposable SQLite database. Only the QA audit and saved QA report are written to the workspace; Gemini and external-channel tests are marked skipped. Open **Reports** to download the QA report as a PDF.

## Verify

```powershell
cd ai-service
.\.venv\Scripts\python.exe -m pytest
```

```powershell
cd frontend
npm run lint
npm run build
```

Python tests use isolated SQLite databases and mock Gemini calls. They cover authentication, every product field, POS inventory updates, customers, local inbox replies and approvals, internal tasks, saved reports, agent audit records, and timeout/configuration errors without making live Gemini calls.
