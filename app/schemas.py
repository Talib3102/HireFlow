from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator


LeadTier = Literal["Hot", "Warm", "Cold"]
ShortlistDecision = Literal["Shortlist", "Maybe", "Reject"]
EngineSource = Literal["groq", "fallback_heuristic", "demo_heuristic"]


class ExtractedLeadFields(BaseModel):
    name: Optional[str] = None
    company: Optional[str] = None
    role_or_service_needed: Optional[str] = None
    team_size_or_hiring_volume: Optional[str] = None
    budget: Optional[str] = None
    timeline: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None


class LeadChatRequest(BaseModel):
    session_id: str = Field(default="default", min_length=1, max_length=80)
    message: str = Field(..., min_length=1, max_length=3000)
    auto_log: bool = True

    @field_validator("message")
    @classmethod
    def strip_message(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")
        return cleaned


class LeadScoreResult(BaseModel):
    reply: str
    lead_tier: LeadTier
    lead_score: int = Field(ge=0, le=100)
    qualification_complete: bool
    extracted: ExtractedLeadFields
    missing_fields: list[str] = Field(default_factory=list)
    score_breakdown: dict[str, int] = Field(default_factory=dict)
    reasoning: str
    next_action: str
    whatsapp_draft: str
    injection_detected: bool = False
    warnings: list[str] = Field(default_factory=list)


class LeadChatResponse(BaseModel):
    session_id: str
    result: LeadScoreResult
    turn_count: int
    engine: EngineSource
    model: Optional[str] = None
    latency_ms: int = 0
    fallback_reason: Optional[str] = None
    crm_logged: bool = False
    crm_record_id: Optional[str] = None
    webhook_status: Optional[dict[str, Any]] = None


class ResumeScreenRequest(BaseModel):
    job_title: str = Field(default="AI Agent Intern", max_length=150)
    job_description: str = Field(..., min_length=20, max_length=12000)
    candidate_name: Optional[str] = Field(default=None, max_length=120)
    resume_text: Optional[str] = Field(default=None, max_length=25000)
    file_name: Optional[str] = Field(default=None, max_length=200)
    file_base64: Optional[str] = Field(default=None, max_length=6_000_000)
    auto_log: bool = True


class ResumeScreeningResult(BaseModel):
    candidate_name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    match_score: int = Field(ge=0, le=100)
    decision: ShortlistDecision
    summary: str
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    experience_assessment: str
    red_flags: list[str] = Field(default_factory=list)
    interview_questions: list[str] = Field(default_factory=list)
    outreach_whatsapp: str
    injection_detected: bool = False
    warnings: list[str] = Field(default_factory=list)


class ResumeScreenResponse(BaseModel):
    result: ResumeScreeningResult
    extracted_chars: int
    source_type: Literal["text", "pdf", "docx"]
    engine: EngineSource
    model: Optional[str] = None
    latency_ms: int = 0
    fallback_reason: Optional[str] = None
    crm_logged: bool = False
    crm_record_id: Optional[str] = None
    webhook_status: Optional[dict[str, Any]] = None


class ConfigUpdateRequest(BaseModel):
    groq_api_key: Optional[str] = None
    groq_model: Optional[str] = None
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = None
    force_demo_mode: Optional[bool] = None


class WebhookTestRequest(BaseModel):
    webhook_url: Optional[str] = None
    event_type: Literal["lead_qualified", "resume_screened"] = "lead_qualified"
