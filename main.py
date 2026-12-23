from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import INTEGRATIONS_DIR, STATIC_DIR, config
from app.crm_store import CANDIDATES_JSON, LEADS_JSON, crm_store
from app.evaluator import run_reliability_suite
from app.lead_agent import get_session_history, list_sessions, process_lead_message, reset_session
from app.prompts import get_prompt_catalog
from app.resume_agent import screen_resume
from app.schemas import (
    ConfigUpdateRequest,
    LeadChatRequest,
    LeadChatResponse,
    ResumeScreenRequest,
    ResumeScreenResponse,
    WebhookTestRequest,
)
from app.webhook_service import dispatch_webhook

app = FastAPI(
    title="HireFlow AI — Lead Qualifier & Resume Screener Agent",
    description="Staffing automation AI suite: multi-turn Lead Qualifier, structured Resume Screener, Mock CRM, CSV/Sheets export, n8n/Zapier/WhatsApp webhooks, and reliability evals.",
    version="2.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Seed realistic demo rows only on fresh workspace so CRM looks rich immediately
if not LEADS_JSON.exists() and not CANDIDATES_JSON.exists():
    crm_store.seed_demo_data()

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "config": config.public_status(),
        "counts": {
            "leads": len(crm_store.get_leads()),
            "candidates": len(crm_store.get_candidates()),
            "webhook_logs": len(crm_store.get_webhook_logs()),
        },
    }


@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    return config.public_status()


@app.post("/api/config")
async def update_config(payload: ConfigUpdateRequest) -> dict[str, Any]:
    return config.update(
        groq_api_key=payload.groq_api_key,
        groq_model=payload.groq_model,
        webhook_url=payload.webhook_url,
        webhook_secret=payload.webhook_secret,
        force_demo_mode=payload.force_demo_mode,
    )


# ----------------- Lead Qualifier Agent ----------------- #

@app.post("/api/lead/chat", response_model=LeadChatResponse)
async def lead_chat(payload: LeadChatRequest) -> LeadChatResponse:
    return await process_lead_message(
        session_id=payload.session_id,
        message=payload.message,
        auto_log=payload.auto_log,
    )


@app.get("/api/lead/sessions")
async def lead_sessions() -> dict[str, Any]:
    return {"sessions": list_sessions()}


@app.get("/api/lead/history/{session_id}")
async def lead_history(session_id: str) -> dict[str, Any]:
    return {"session_id": session_id, "history": get_session_history(session_id)}


@app.post("/api/lead/reset/{session_id}")
async def lead_reset(session_id: str) -> dict[str, Any]:
    reset_session(session_id)
    return {"status": "reset", "session_id": session_id}


# ----------------- Resume Screener Agent ----------------- #

@app.post("/api/resume/screen", response_model=ResumeScreenResponse)
async def resume_screen(payload: ResumeScreenRequest) -> ResumeScreenResponse:
    try:
        return await screen_resume(
            job_title=payload.job_title,
            job_description=payload.job_description,
            candidate_name=payload.candidate_name,
            resume_text=payload.resume_text,
            file_name=payload.file_name,
            file_base64=payload.file_base64,
            auto_log=payload.auto_log,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Could not parse uploaded resume: {exc}") from exc


@app.get("/api/samples")
async def get_samples() -> dict[str, str]:
    sdir = INTEGRATIONS_DIR / "sample_data"
    def read(name: str) -> str:
        p = sdir / name
        return p.read_text(encoding="utf-8") if p.exists() else ""

    return {
        "sample_jd": read("sample_jd.txt"),
        "sample_resume_strong": read("sample_resume_strong.txt"),
        "sample_resume_weak": read("sample_resume_weak.txt"),
    }


# ----------------- Mock CRM & Exports ----------------- #

@app.get("/api/crm/leads")
async def get_crm_leads() -> dict[str, Any]:
    return {"leads": crm_store.get_leads()}


@app.get("/api/crm/candidates")
async def get_crm_candidates() -> dict[str, Any]:
    return {"candidates": crm_store.get_candidates()}


@app.get("/api/crm/export/leads.csv")
async def export_leads_csv() -> Response:
    csv_text = crm_store.export_leads_csv()
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="hireflow_leads.csv"'},
    )


@app.get("/api/crm/export/candidates.csv")
async def export_candidates_csv() -> Response:
    csv_text = crm_store.export_candidates_csv()
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="hireflow_candidates.csv"'},
    )


@app.post("/api/crm/seed")
async def seed_crm() -> dict[str, Any]:
    return {"status": "seeded", "counts": crm_store.seed_demo_data()}


@app.post("/api/crm/clear")
async def clear_crm() -> dict[str, Any]:
    crm_store.clear_all()
    return {"status": "cleared"}


# ----------------- Webhooks & Integrations ----------------- #

@app.get("/api/webhooks/logs")
async def webhook_logs() -> dict[str, Any]:
    return {"logs": crm_store.get_webhook_logs()}


@app.post("/api/webhooks/test")
async def webhook_test(payload: WebhookTestRequest) -> dict[str, Any]:
    if payload.event_type == "lead_qualified":
        sample_rec = {
            "id": "LD-TEST01",
            "name": "Test Lead",
            "company": "Demo Corp",
            "role_or_service_needed": "AI Lead Qualifier Bot",
            "team_size_or_hiring_volume": "10 hires/month",
            "budget": "₹60,000/month",
            "timeline": "This week",
            "contact_email": "lead@democorp.example",
            "contact_phone": "+91 99999 00001",
            "lead_score": 88,
            "lead_tier": "Hot",
            "next_action": "Call within 2 hours",
            "whatsapp_draft": "Hi Test Lead! Excited to demo our staffing AI agent today.",
        }
    else:
        sample_rec = {
            "id": "CN-TEST01",
            "job_title": "AI Agent Intern",
            "candidate_name": "Sample Candidate",
            "email": "candidate@example.com",
            "phone": "+91 99999 00002",
            "match_score": 86,
            "decision": "Shortlist",
            "matched_skills": ["Python", "FastAPI", "Prompt Engineering", "n8n"],
            "missing_skills": ["WhatsApp Cloud API"],
            "outreach_whatsapp": "Hi Sample Candidate, you are shortlisted for AI Agent Intern!",
        }
    return await dispatch_webhook(
        event_type=payload.event_type,
        record=sample_rec,
        override_url=payload.webhook_url,
    )


@app.get("/api/integrations/n8n")
async def get_n8n_workflow() -> JSONResponse:
    p = INTEGRATIONS_DIR / "n8n_workflow.json"
    if not p.exists():
        raise HTTPException(status_code=404, detail="n8n workflow template missing.")
    return JSONResponse(
        content=__import__("json").loads(p.read_text(encoding="utf-8")),
        headers={"Content-Disposition": 'inline; filename="hireflow_n8n_workflow.json"'},
    )


@app.get("/api/integrations/sheets-script")
async def get_sheets_script() -> PlainTextResponse:
    p = INTEGRATIONS_DIR / "google_sheets_webhook.gs"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Apps Script template missing.")
    return PlainTextResponse(p.read_text(encoding="utf-8"), media_type="text/plain; charset=utf-8")


# ----------------- Prompts & Reliability Evals ----------------- #

@app.get("/api/prompts")
async def prompts_catalog() -> dict[str, Any]:
    return get_prompt_catalog()


@app.post("/api/evals/run")
async def run_evals() -> dict[str, Any]:
    return await run_reliability_suite()
