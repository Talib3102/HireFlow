# HireFlow AI

**HireFlow AI** is a staffing and recruitment automation platform built with **FastAPI**, **Vanilla JavaScript**, and **Groq LLM**. It combines a multi-turn **Lead Qualifier Chatbot**, a structured **Resume Screener Agent**, a built-in **CRM & CSV Export Hub**, and **Webhook Integrations** for Google Sheets, n8n, Zapier, and WhatsApp Cloud API.

**Live Demo:** https://hireflow-ai-production-41d413ed.up.railway.app  
**API Docs (Swagger):** https://hireflow-ai-production-41d413ed.up.railway.app/docs

---

## What It Can Do

### 1. Lead Qualifier Chatbot (`Aria`)
- Maintains **multi-turn conversation memory** per session so it never re-asks details already shared.
- Extracts structured CRM fields from natural chat: Name, Company, Role/Service Needed, Hiring Volume, Budget, Timeline, Email, and Phone/WhatsApp.
- Scores every lead from **0–100** using a BANT + staffing fit rubric and assigns a deterministic tier: **Hot** (`≥ 70`), **Warm** (`40–69`), or **Cold** (`< 40`).
- Generates a ready-to-send **WhatsApp follow-up message** and recommended next action.
- Auto-logs and updates the same lead row in the CRM (no duplicate rows across turns) and triggers outbound webhooks when qualified.

### 2. Resume Screener Agent
- Supports **`.pdf`** (`pypdf`), **`.docx`** (native zip/XML parsing), **`.txt`**, and pasted resume text.
- Evaluates resumes strictly against a target Job Description and returns structured JSON:
  - `match_score` (`0–100`) and `decision` (`Shortlist` / `Maybe` / `Reject`)
  - `matched_skills` and `missing_skills`
  - `experience_assessment` and `red_flags`
  - Tailored `interview_questions`
  - Personalized `outreach_whatsapp` draft
- Logs screened candidates to the CRM and sends webhook events for `Shortlist` and `Maybe` decisions.

### 3. CRM, CSV Exports & Automation Integrations
- Built-in CRM dashboard with KPI counters (`Total Leads`, `Hot Leads`, `Resumes Screened`, `Shortlisted`), lead/candidate tables, and webhook delivery logs.
- **Google Sheets-safe CSV downloads** (`/api/crm/export/leads.csv`, `/api/crm/export/candidates.csv`) with formula-injection protection.
- **HMAC-SHA256 signed outbound webhooks** with pre-formatted **Meta WhatsApp Cloud API** payloads.
- Ready-to-use templates included:
  - `integrations/google_sheets_webhook.gs` — Google Apps Script Web App receiver (`Leads` and `Candidates` tabs).
  - `integrations/n8n_workflow.json` — importable n8n workflow (`Webhook → Switch → Google Sheets → IF Hot → WhatsApp Cloud API`).

### 4. Prompt Versioning, Guardrails & Automated Testing
- Inspectable, versioned system prompts (`v2.1`) and strict **Pydantic** response schemas.
- Security & reliability protections:
  - XML delimiter isolation (`<RESUME_TEXT>`, `<JOB_DESCRIPTION>`)
  - Prompt-injection detection & score-inflation guardrails
  - Markdown-fence JSON repair parser + automatic retry on malformed JSON or HTTP 429
  - Graceful **Offline Demo Mode** fallback when no API key is configured or if the LLM API is unavailable
- Built-in **7-test reliability suite** runnable from the UI or CLI (`python tests/run_evals.py`).

---

## Architecture

```text
User Input (Lead Chat or Resume PDF / DOCX / TXT)
        │
        ▼
Prompt-Injection Detection & XML Delimiter Isolation
        │
        ▼
Groq LLM (openai/gpt-oss-120b, JSON Mode) ──[timeout / bad JSON]──► Repair Retry ──► Deterministic Fallback
        │
        ▼
Pydantic Schema Validation & Score/Tier Consistency Checks
        │
        ├──► Built-in CRM (JSON + formula-safe CSV)
        └──► Outbound Webhook (HMAC-SHA256 signed JSON)
                  ├──► Google Sheets (Apps Script Web App)
                  └──► n8n / Zapier ──► WhatsApp Cloud API / Email
```

---

## How to Use It (Step-by-Step)

### A. Run Locally

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure environment variables:**
   Copy `.env.example` to `.env` and fill in your values (optional — the app also runs in Offline Demo Mode without a key):
   ```env
   GROQ_API_KEY=your_groq_api_key
   GROQ_MODEL=openai/gpt-oss-120b
   GROQ_TIMEOUT_SECONDS=15
   WEBHOOK_URL=your_google_sheets_or_n8n_webhook_url
   WEBHOOK_SECRET=optional_hmac_secret
   ```

3. **Start the server:**
   ```bash
   uvicorn main:app --reload --port 8000
   ```

4. **Open the app:**
   - Web dashboard: `http://localhost:8000`
   - Interactive API docs: `http://localhost:8000/docs`

### B. Use the Web Dashboard

1. **Lead Qualifier tab**
   - Send a message in chat (or click a quick sample chip like `Hot B2B Lead`, `Warm Lead`, `Cold Lead`, or `Injection Test`).
   - Send follow-up turns in the same chat to see multi-turn memory update the same CRM record.
   - Review the right-hand panel for lead score, tier, BANT breakdown, extracted fields, WhatsApp draft, and raw JSON.

2. **Resume Screener tab**
   - Enter a Job Title and Job Description (or click `Strong Match`, `Weak Match`, or `Injection Attack` to load sample data).
   - Upload a `.pdf`, `.docx`, or `.txt` resume — or paste text directly — then click **Screen Resume & Log to CRM**.
   - Review match score, decision, matched/missing skills, red flags, interview questions, and WhatsApp outreach draft.

3. **CRM & Webhooks tab**
   - Browse logged **Leads** and **Candidates** with live KPI totals.
   - Click **Export Leads CSV** or **Export Candidates CSV** to download spreadsheets.
   - Under **Webhooks & n8n / Sheets**, fire a test webhook (`lead_qualified` or `resume_screened`), download the n8n workflow JSON, or view the Google Sheets script.

4. **Prompts & Evals tab**
   - Click **Run 7 Automated Tests** to verify multi-turn memory, Hot/Cold scoring, prompt-injection defense, JSON repair, and CSV sanitization.
   - Inspect both versioned system prompts and their active guardrails.

5. **Settings (top-right button)**
   - Add/update your Groq API key (stored in memory only), switch models (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`), toggle **Force Offline Demo Mode**, or configure your default webhook URL.

### C. Connect Google Sheets

1. Create a Google Sheet with two tabs named `Leads` and `Candidates`.
2. Open **Extensions → Apps Script** and paste the contents of `integrations/google_sheets_webhook.gs`.
3. Click **Deploy → New deployment → Web app**:
   - **Execute as:** Me
   - **Who has access:** Anyone
4. Copy the Web App URL and set it as `WEBHOOK_URL` in `.env` (or inside **Settings** in the app).
5. Use **CRM & Webhooks → Send Test** to verify rows appear in your Sheet.

### D. Connect n8n

1. Open n8n and select **Import from File** → choose `integrations/n8n_workflow.json`.
2. Replace `REPLACE_WITH_GOOGLE_SHEET_ID` (and optionally your WhatsApp Cloud API phone ID and token).
3. Activate the workflow and paste its Webhook URL into `WEBHOOK_URL` or **Settings**.

### E. Run Automated Tests via CLI

```bash
python tests/run_evals.py
```

---

## API Overview

Full interactive testing is available at `/docs`.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Service health, active engine mode, and CRM counts |
| `GET` / `POST` | `/api/config` | View or update runtime model, demo mode, and webhook settings |
| `POST` | `/api/lead/chat` | Send a turn to the Lead Qualifier Agent |
| `GET` | `/api/lead/sessions` | List active chat sessions |
| `GET` | `/api/lead/history/{session_id}` | Fetch conversation history for a session |
| `POST` | `/api/lead/reset/{session_id}` | Reset a chat session |
| `POST` | `/api/resume/screen` | Screen a pasted or base64-uploaded (`.pdf`/`.docx`/`.txt`) resume |
| `GET` | `/api/samples` | Fetch sample JD and resumes |
| `GET` | `/api/crm/leads` | List logged leads |
| `GET` | `/api/crm/candidates` | List screened candidates |
| `GET` | `/api/crm/export/leads.csv` | Download formula-safe leads CSV |
| `GET` | `/api/crm/export/candidates.csv` | Download formula-safe candidates CSV |
| `POST` | `/api/crm/seed` | Load sample CRM records |
| `POST` | `/api/crm/clear` | Clear local CRM JSON/CSV records and webhook logs |
| `POST` | `/api/webhooks/test` | Send a test `lead_qualified` or `resume_screened` webhook |
| `GET` | `/api/webhooks/logs` | View recent webhook delivery logs |
| `GET` | `/api/integrations/n8n` | Retrieve importable n8n workflow JSON |
| `GET` | `/api/integrations/sheets-script` | Retrieve Google Sheets Apps Script code |
| `GET` | `/api/prompts` | Inspect versioned system prompts and guardrails |
| `POST` | `/api/evals/run` | Run the 7-case reliability and guardrail suite |

---

## Project Structure

```text
HireFlow/
├── main.py                      # FastAPI application and routes
├── requirements.txt             # Python dependencies
├── Procfile                     # Cloud startup command (Railway / Render)
├── .env.example                 # Environment variable template
├── app/
│   ├── config.py                # Runtime configuration
│   ├── schemas.py               # Pydantic request/response schemas
│   ├── prompts.py               # Versioned system prompts & guardrails
│   ├── llm_client.py            # Groq API client with JSON repair & retries
│   ├── lead_agent.py            # Multi-turn Lead Qualifier agent
│   ├── resume_agent.py          # PDF/DOCX/TXT Resume Screener agent
│   ├── crm_store.py             # Thread-safe JSON & CSV CRM store
│   ├── webhook_service.py       # HMAC-signed webhook dispatcher
│   └── evaluator.py             # Automated reliability test suite
├── static/
│   ├── index.html               # Dashboard UI
│   ├── styles.css               # Responsive styles
│   └── app.js                   # Frontend logic
├── integrations/
│   ├── google_sheets_webhook.gs # Google Apps Script receiver
│   ├── n8n_workflow.json        # Importable n8n workflow
│   └── sample_data/             # Sample JD and resumes
└── tests/
    └── run_evals.py             # CLI test runner
```

---

## Deployment

This project includes a `Procfile` configured for `$PORT` and works out of the box on **Railway** or **Render**:

```bash
uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}
```

Set `GROQ_API_KEY`, `GROQ_MODEL`, and `WEBHOOK_URL` as environment variables in your hosting dashboard — never commit `.env` to version control.
