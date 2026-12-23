from __future__ import annotations

import csv
import io
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import DATA_DIR
from app.schemas import LeadScoreResult, ResumeScreeningResult

LEADS_JSON = DATA_DIR / "leads.json"
LEADS_CSV = DATA_DIR / "leads.csv"
CANDIDATES_JSON = DATA_DIR / "candidates.json"
CANDIDATES_CSV = DATA_DIR / "candidates.csv"
WEBHOOK_LOGS_JSON = DATA_DIR / "webhook_logs.json"

LEAD_CSV_FIELDS = [
    "id",
    "updated_at",
    "session_id",
    "name",
    "company",
    "role_or_service_needed",
    "team_size_or_hiring_volume",
    "budget",
    "timeline",
    "contact_email",
    "contact_phone",
    "lead_score",
    "lead_tier",
    "qualification_complete",
    "next_action",
    "reasoning",
    "injection_detected",
    "engine",
    "turn_count",
]

CANDIDATE_CSV_FIELDS = [
    "id",
    "screened_at",
    "job_title",
    "candidate_name",
    "email",
    "phone",
    "match_score",
    "decision",
    "matched_skills",
    "missing_skills",
    "red_flags",
    "source_type",
    "injection_detected",
    "engine",
    "summary",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _csv_safe(value: Any) -> str:
    """Prevent CSV / Google Sheets formula injection (DDE attacks)."""
    if value is None:
        return ""
    if isinstance(value, list):
        text = "; ".join(str(x) for x in value)
    else:
        text = str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


class CRMStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        DATA_DIR.mkdir(parents=True, exist_ok=True)

    def _read_json(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _write_json(self, path: Path, rows: list[dict[str, Any]]) -> None:
        path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")

    def _write_csv(self, path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _csv_safe(row.get(k)) for k in fields})
        path.write_text(buf.getvalue(), encoding="utf-8")

    def upsert_lead(
        self,
        session_id: str,
        result: LeadScoreResult,
        engine: str,
        turn_count: int,
    ) -> dict[str, Any]:
        with self._lock:
            rows = self._read_json(LEADS_JSON)
            existing = next((r for r in rows if r.get("session_id") == session_id), None)
            now = _utc_now()
            rec_id = existing["id"] if existing else f"LD-{uuid.uuid4().hex[:6].upper()}"
            ext = result.extracted
            record = {
                "id": rec_id,
                "created_at": existing["created_at"] if existing else now,
                "updated_at": now,
                "session_id": session_id,
                "name": ext.name,
                "company": ext.company,
                "role_or_service_needed": ext.role_or_service_needed,
                "team_size_or_hiring_volume": ext.team_size_or_hiring_volume,
                "budget": ext.budget,
                "timeline": ext.timeline,
                "contact_email": ext.contact_email,
                "contact_phone": ext.contact_phone,
                "lead_score": result.lead_score,
                "lead_tier": result.lead_tier,
                "qualification_complete": result.qualification_complete,
                "score_breakdown": result.score_breakdown,
                "next_action": result.next_action,
                "whatsapp_draft": result.whatsapp_draft,
                "reasoning": result.reasoning,
                "injection_detected": result.injection_detected,
                "engine": engine,
                "turn_count": turn_count,
            }
            if existing:
                idx = rows.index(existing)
                rows[idx] = record
            else:
                rows.insert(0, record)
            self._write_json(LEADS_JSON, rows)
            self._write_csv(LEADS_CSV, LEAD_CSV_FIELDS, rows)
            return record

    def add_candidate(
        self,
        job_title: str,
        source_type: str,
        result: ResumeScreeningResult,
        engine: str,
    ) -> dict[str, Any]:
        with self._lock:
            rows = self._read_json(CANDIDATES_JSON)
            record = {
                "id": f"CN-{uuid.uuid4().hex[:6].upper()}",
                "screened_at": _utc_now(),
                "job_title": job_title,
                "candidate_name": result.candidate_name,
                "email": result.email,
                "phone": result.phone,
                "match_score": result.match_score,
                "decision": result.decision,
                "summary": result.summary,
                "matched_skills": result.matched_skills,
                "missing_skills": result.missing_skills,
                "experience_assessment": result.experience_assessment,
                "red_flags": result.red_flags,
                "interview_questions": result.interview_questions,
                "outreach_whatsapp": result.outreach_whatsapp,
                "source_type": source_type,
                "injection_detected": result.injection_detected,
                "engine": engine,
            }
            rows.insert(0, record)
            self._write_json(CANDIDATES_JSON, rows)
            self._write_csv(CANDIDATES_CSV, CANDIDATE_CSV_FIELDS, rows)
            return record

    def get_leads(self) -> list[dict[str, Any]]:
        return self._read_json(LEADS_JSON)

    def get_candidates(self) -> list[dict[str, Any]]:
        return self._read_json(CANDIDATES_JSON)

    def export_leads_csv(self) -> str:
        rows = self.get_leads()
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=LEAD_CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _csv_safe(row.get(k)) for k in LEAD_CSV_FIELDS})
        return buf.getvalue()

    def export_candidates_csv(self) -> str:
        rows = self.get_candidates()
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=CANDIDATE_CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _csv_safe(row.get(k)) for k in CANDIDATE_CSV_FIELDS})
        return buf.getvalue()

    def log_webhook(self, entry: dict[str, Any]) -> None:
        with self._lock:
            logs = self._read_json(WEBHOOK_LOGS_JSON)
            logs.insert(0, entry)
            self._write_json(WEBHOOK_LOGS_JSON, logs[:50])

    def get_webhook_logs(self) -> list[dict[str, Any]]:
        return self._read_json(WEBHOOK_LOGS_JSON)

    def seed_demo_data(self) -> dict[str, int]:
        """Load clearly marked sample records for quick walk-in demos."""
        with self._lock:
            leads = self._read_json(LEADS_JSON)
            if not any(r.get("id") == "LD-DEMO01" for r in leads):
                leads.extend([
                    {
                        "id": "LD-DEMO01",
                        "created_at": _utc_now(),
                        "updated_at": _utc_now(),
                        "session_id": "demo-seed-1",
                        "name": "Rohan Kulkarni",
                        "company": "FinEdge Staffing",
                        "role_or_service_needed": "AI resume screener & WhatsApp lead bot",
                        "team_size_or_hiring_volume": "25 hires/month",
                        "budget": "₹80,000/month",
                        "timeline": "This week",
                        "contact_email": "rohan@finedge.example",
                        "contact_phone": "+91 98200 11223",
                        "lead_score": 94,
                        "lead_tier": "Hot",
                        "qualification_complete": True,
                        "next_action": "Assign to senior recruiter & call/WhatsApp within 2 hours",
                        "whatsapp_draft": "Hi Rohan! Thanks for reaching out about AI resume screener & WhatsApp lead bot. Can we do a quick 15-min call today at 4 PM IST?",
                        "reasoning": "High hiring volume, explicit budget, urgent timeline, and full contact info.",
                        "injection_detected": False,
                        "engine": "demo_heuristic",
                        "turn_count": 3,
                    },
                    {
                        "id": "LD-DEMO02",
                        "created_at": _utc_now(),
                        "updated_at": _utc_now(),
                        "session_id": "demo-seed-2",
                        "name": "Sneha Nair",
                        "company": "BrightPath HR",
                        "role_or_service_needed": "Chatbot for inbound queries",
                        "team_size_or_hiring_volume": "3 roles",
                        "budget": None,
                        "timeline": "Next month",
                        "contact_email": "sneha@brightpath.example",
                        "contact_phone": None,
                        "lead_score": 56,
                        "lead_tier": "Warm",
                        "qualification_complete": False,
                        "next_action": "Send tailored case study + book 15-min discovery call",
                        "whatsapp_draft": "Hi Sneha, great chatting! Sharing our chatbot demo link — let us know when you'd like a walkthrough next week.",
                        "reasoning": "Clear need and email, moderate volume/timeline, budget still open.",
                        "injection_detected": False,
                        "engine": "demo_heuristic",
                        "turn_count": 2,
                    },
                ])
                self._write_json(LEADS_JSON, leads)
                self._write_csv(LEADS_CSV, LEAD_CSV_FIELDS, leads)

            candidates = self._read_json(CANDIDATES_JSON)
            if not any(r.get("id") == "CN-DEMO01" for r in candidates):
                candidates.extend([
                    {
                        "id": "CN-DEMO01",
                        "screened_at": _utc_now(),
                        "job_title": "AI Agent Intern",
                        "candidate_name": "Aarav Sharma (Sample)",
                        "email": "aarav.sharma@example.com",
                        "phone": "+91 98111 44556",
                        "match_score": 88,
                        "decision": "Shortlist",
                        "summary": "Strong FastAPI + JS + LLM builder with working n8n webhook & Sheets integration demo.",
                        "matched_skills": ["Python", "JavaScript", "FastAPI", "Prompt Engineering", "Structured JSON", "Webhooks", "n8n", "Google Sheets"],
                        "missing_skills": ["WhatsApp Cloud API"],
                        "experience_assessment": "Early-career builder with 2 deployed agent prototypes.",
                        "red_flags": [],
                        "interview_questions": [
                            "How did you validate structured JSON responses from the LLM?",
                            "Walk through how your webhook handles a Google Sheets timeout.",
                            "What edge cases broke your resume screener during testing?",
                        ],
                        "outreach_whatsapp": "Hi Aarav, congrats! You're shortlisted for AI Agent Intern. Can we meet tomorrow at 11:00 AM with your live demo?",
                        "source_type": "text",
                        "injection_detected": False,
                        "engine": "demo_heuristic",
                    }
                ])
                self._write_json(CANDIDATES_JSON, candidates)
                self._write_csv(CANDIDATES_CSV, CANDIDATE_CSV_FIELDS, candidates)

            return {"leads": len(leads), "candidates": len(candidates)}

    def clear_all(self) -> None:
        with self._lock:
            for p in (LEADS_JSON, LEADS_CSV, CANDIDATES_JSON, CANDIDATES_CSV, WEBHOOK_LOGS_JSON):
                if p.exists():
                    p.unlink()


crm_store = CRMStore()
