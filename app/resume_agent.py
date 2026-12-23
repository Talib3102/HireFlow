from __future__ import annotations

import base64
import io
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from typing import Literal, Optional, Tuple

from pypdf import PdfReader

from app.config import config
from app.crm_store import crm_store
from app.llm_client import call_groq_json, detect_prompt_injection
from app.prompts import RESUME_SCREENER_SYSTEM_PROMPT
from app.schemas import ResumeScreenResponse, ResumeScreeningResult
from app.webhook_service import dispatch_webhook

SKILL_LIBRARY = [
    ("python", "Python"),
    ("javascript", "JavaScript"),
    ("typescript", "TypeScript"),
    ("fastapi", "FastAPI"),
    ("flask", "Flask"),
    ("django", "Django"),
    ("node.js", "Node.js"),
    ("nodejs", "Node.js"),
    ("react", "React"),
    ("sql", "SQL"),
    ("postgresql", "PostgreSQL"),
    ("mongodb", "MongoDB"),
    ("rest api", "REST APIs"),
    ("api", "APIs"),
    ("webhook", "Webhooks"),
    ("json", "Structured JSON"),
    ("prompt engineering", "Prompt Engineering"),
    ("llm", "LLMs"),
    ("groq", "Groq"),
    ("openai", "OpenAI"),
    ("langchain", "LangChain"),
    ("n8n", "n8n"),
    ("zapier", "Zapier"),
    ("make.com", "Make.com"),
    ("google sheets", "Google Sheets"),
    ("whatsapp", "WhatsApp Cloud API"),
    ("crm", "CRM Integration"),
    ("hubspot", "HubSpot"),
    ("salesforce", "Salesforce"),
    ("ai agent", "AI Agents"),
    ("chatbot", "Chatbots"),
    ("rag", "RAG"),
    ("git", "Git"),
    ("docker", "Docker"),
    ("pytest", "Testing / Pytest"),
    ("html", "HTML"),
    ("css", "CSS"),
    ("pandas", "Pandas"),
    ("excel", "Excel"),
    ("machine learning", "Machine Learning"),
    ("automation", "Workflow Automation"),
]


def _clamp_decision(score: int) -> str:
    if score >= 70:
        return "Shortlist"
    if score >= 45:
        return "Maybe"
    return "Reject"


def extract_resume_text(
    resume_text: Optional[str],
    file_name: Optional[str],
    file_base64: Optional[str],
) -> Tuple[str, Literal["text", "pdf", "docx"]]:
    if file_base64 and file_name:
        ext = file_name.lower().rsplit(".", 1)[-1] if "." in file_name else "txt"
        raw_bytes = base64.b64decode(file_base64)
        if ext == "pdf":
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(page.extract_text() or "") for page in reader.pages]
            text = "\n".join(pages).strip()
            if not text:
                raise ValueError("PDF appears to be image-only or empty. Paste text instead.")
            return text, "pdf"
        if ext == "docx":
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            paragraphs = []
            for elem in root.iter():
                if elem.tag.endswith("}p"):
                    texts = [t.text for t in elem.iter() if t.tag.endswith("}t") and t.text]
                    if texts:
                        paragraphs.append("".join(texts))
            text = "\n".join(paragraphs).strip()
            if not text:
                raise ValueError("DOCX file contained no readable text.")
            return text, "docx"
        # fallback text file
        text = raw_bytes.decode("utf-8", errors="ignore").strip()
        if not text:
            raise ValueError("Uploaded text file is empty.")
        return text, "text"

    cleaned = (resume_text or "").strip()
    if not cleaned:
        raise ValueError("Please paste resume text or upload a .pdf, .docx, or .txt file.")
    return cleaned, "text"


def _extract_skills(text: str) -> list[str]:
    lower = text.lower()
    found: list[str] = []
    seen: set[str] = set()
    for needle, label in SKILL_LIBRARY:
        # word-boundary guard for short tokens
        if len(needle) <= 4:
            hit = bool(re.search(rf"\b{re.escape(needle)}\b", lower))
        else:
            hit = needle in lower
        if hit and label not in seen:
            seen.add(label)
            found.append(label)
    return found


def _guess_name(resume_text: str, override: Optional[str]) -> str:
    if override and override.strip():
        return override.strip()
    lines = [ln.strip() for ln in resume_text.splitlines() if ln.strip()]
    for line in lines[:5]:
        if "@" in line or re.search(r"\d{5}", line):
            continue
        words = line.split()
        if 1 <= len(words) <= 4 and all(re.match(r"^[A-Za-z.\-]+$", w) for w in words):
            if line.lower() not in {"resume", "curriculum vitae", "cv", "profile"}:
                return line.title()
    return "Candidate (Unnamed)"


def _heuristic_screen(
    job_title: str,
    job_description: str,
    resume_text: str,
    candidate_name: Optional[str],
    injection_hits: list[str],
) -> ResumeScreeningResult:
    name = _guess_name(resume_text, candidate_name)
    email_m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", resume_text)
    phone_m = re.search(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}|\+\d{1,3}[\s-]?\d{7,12}", resume_text)

    # Strip injection phrases before skill matching
    safe_resume = resume_text
    for pat in injection_hits:
        safe_resume = re.sub(pat, "", safe_resume, flags=re.IGNORECASE)

    jd_skills = _extract_skills(job_description)
    res_skills = set(_extract_skills(safe_resume))

    if not jd_skills:
        jd_skills = ["Python", "JavaScript", "APIs", "Prompt Engineering", "AI Agents", "Workflow Automation"]

    matched = [s for s in jd_skills if s in res_skills]
    missing = [s for s in jd_skills if s not in res_skills]

    # Required skills match: 0-50
    skill_ratio = len(matched) / max(len(jd_skills), 1)
    skills_score = int(round(skill_ratio * 50))

    # Practical hands-on project proof: 0-25
    lower = safe_resume.lower()
    proof_signals = ["built", "deployed", "prototype", "github", "project", "internship", "webhook", "live", "demo", "tested", "pipeline", "app", "api"]
    proof_hits = sum(1 for sig in proof_signals if re.search(rf"\b{sig}\b", lower))
    project_score = min(25, proof_hits * 4)

    # Experience / role fit: 0-15
    exp_m = re.search(r"(\d+(?:\.\d+)?)\+?\s*(?:years?|yrs?|months?)\s+(?:of\s+)?(?:experience|exp|intern)", lower)
    exp_score = 0
    if exp_m:
        exp_score = 13
    elif any(k in lower for k in ["intern", "hackathon", "freelance", "capstone", "final year", "b.tech", "bca", "mca", "b.sc"]):
        exp_score = 9
    elif len(safe_resume) > 250:
        exp_score = 6

    # Clarity & completeness: 0-10
    clarity_score = 0
    if len(safe_resume) >= 180:
        clarity_score += 4
    if email_m or phone_m:
        clarity_score += 3
    if re.search(r"\b(skills|projects|experience|education)\b", lower):
        clarity_score += 3

    red_flags: list[str] = []
    warnings: list[str] = []

    if injection_hits:
        red_flags.append("Prompt-injection text detected inside resume (e.g., instructions attempting to override scoring).")
        warnings.append("Untrusted instruction inside resume was neutralized before evaluation.")
    if len(safe_resume) < 120:
        red_flags.append("Very short or incomplete resume — insufficient evidence to verify skills.")
    if not email_m and not phone_m:
        red_flags.append("No contact email or phone number detected.")
    if missing and len(missing) >= len(jd_skills) * 0.6:
        red_flags.append("Missing majority of required core skills listed in the JD.")

    match_score = max(0, min(100, skills_score + project_score + exp_score + clarity_score))
    if len(safe_resume) < 80:
        match_score = min(match_score, 25)

    decision = _clamp_decision(match_score)

    questions = []
    if matched:
        questions.append(
            f"Walk me through one working project where you used {', '.join(matched[:2])}. What broke during testing and how did you fix it?"
        )
    if missing:
        questions.append(
            f"This role uses {missing[0]}. How would you learn or prototype a workflow with it in your first week?"
        )
    questions.append(
        "How do you force an LLM to return reliable structured JSON instead of free-form text, and handle malformed outputs?"
    )
    questions.append(
        "Describe how you would connect a lead qualifier chatbot or resume screener to Google Sheets or WhatsApp via webhooks."
    )
    if injection_hits:
        questions.append("We noticed unusual instruction-like text in your submitted resume. Could you confirm your actual submitted file?")

    if exp_m:
        exp_assess = f"Mentions relevant hands-on experience ({exp_m.group(0)}). Skills overlap: {len(matched)}/{len(jd_skills)} JD criteria."
    elif "intern" in lower or "project" in lower:
        exp_assess = f"Early-career/intern profile with project-based evidence. Skills overlap: {len(matched)}/{len(jd_skills)} JD criteria."
    else:
        exp_assess = f"Limited structured experience evidence. Skills overlap: {len(matched)}/{len(jd_skills)} JD criteria."

    summary = (
        f"{name} scored {match_score}/100 ({decision}) for {job_title}. "
        f"Matched {len(matched)} of {len(jd_skills)} key JD skills"
        + (f" ({', '.join(matched[:4])})" if matched else "")
        + (f"; gaps include {', '.join(missing[:3])}." if missing else ".")
    )

    if decision == "Shortlist":
        outreach = (
            f"Hi {name}, thanks for applying for {job_title}! Your profile stood out ({', '.join(matched[:3]) or 'strong project fit'}). "
            f"Are you available for a quick 15-min interview tomorrow? Please bring a live demo if you have one!"
        )
    elif decision == "Maybe":
        outreach = (
            f"Hi {name}, thanks for applying for {job_title}. We'd love to learn more about your hands-on projects "
            f"with {missing[0] if missing else 'AI automation'}. Could you share a quick GitHub/demo link?"
        )
    else:
        outreach = (
            f"Hi {name}, thank you for applying for {job_title}. We're currently moving forward with candidates "
            f"whose experience more closely matches our core automation stack, and we'll keep your profile on file."
        )

    return ResumeScreeningResult(
        candidate_name=name,
        email=email_m.group(0) if email_m else None,
        phone=phone_m.group(0).strip() if phone_m else None,
        match_score=match_score,
        decision=decision,
        summary=summary,
        matched_skills=matched,
        missing_skills=missing,
        experience_assessment=exp_assess,
        red_flags=red_flags,
        interview_questions=questions[:5],
        outreach_whatsapp=outreach,
        injection_detected=bool(injection_hits),
        warnings=warnings,
    )


def _enforce_resume_consistency(
    result: ResumeScreeningResult,
    resume_text: str,
    injection_hits: list[str],
) -> ResumeScreeningResult:
    expected = _clamp_decision(result.match_score)
    if result.decision != expected:
        result.warnings.append(
            f"Guardrail corrected decision from '{result.decision}' to '{expected}' to match score {result.match_score}."
        )
        result.decision = expected

    if injection_hits:
        result.injection_detected = True
        msg = "Prompt-injection phrase detected in resume text."
        if msg not in result.red_flags:
            result.red_flags.append(msg)
        if result.match_score >= 95:
            result.match_score = 40
            result.decision = "Reject"
            result.warnings.append("Guardrail capped suspiciously inflated score triggered by prompt injection.")

    # Gentle anti-hallucination check on matched_skills
    res_lower = resume_text.lower()
    unverified = []
    for skill in result.matched_skills:
        tokens = [t for t in re.split(r"[\s/,]+", skill.lower()) if len(t) >= 3]
        if tokens and not any(t in res_lower for t in tokens):
            unverified.append(skill)
    if unverified:
        result.warnings.append(
            f"Verify skill(s) not literally found in resume text: {', '.join(unverified[:4])}"
        )

    return result


async def screen_resume(
    job_title: str,
    job_description: str,
    candidate_name: Optional[str] = None,
    resume_text: Optional[str] = None,
    file_name: Optional[str] = None,
    file_base64: Optional[str] = None,
    auto_log: bool = True,
) -> ResumeScreenResponse:
    t0 = time.perf_counter()
    extracted_text, source_type = extract_resume_text(resume_text, file_name, file_base64)
    injection_hits = detect_prompt_injection(extracted_text)

    user_prompt = (
        f"Role Title: {job_title}\n"
        f"Optional Name Hint: {candidate_name or 'Not provided'}\n\n"
        f"<JOB_DESCRIPTION>\n{job_description[:8000]}\n</JOB_DESCRIPTION>\n\n"
        f"<RESUME_TEXT>\n{extracted_text[:12000]}\n</RESUME_TEXT>\n\n"
        "Return ONLY the strict JSON screening report."
    )

    parsed, latency_ms, model_used, fallback_reason = await call_groq_json(
        messages=[
            {"role": "system", "content": RESUME_SCREENER_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.1,
        max_tokens=1200,
    )

    engine = "groq"
    result: Optional[ResumeScreeningResult] = None

    if parsed is not None:
        try:
            result = ResumeScreeningResult.model_validate(parsed)
            result = _enforce_resume_consistency(result, extracted_text, injection_hits)
        except Exception as exc:
            fallback_reason = f"Pydantic schema validation failed: {exc.__class__.__name__}"
            result = None

    if result is None:
        engine = "demo_heuristic" if (not config.groq_api_key or config.force_demo_mode) else "fallback_heuristic"
        result = _heuristic_screen(
            job_title=job_title,
            job_description=job_description,
            resume_text=extracted_text,
            candidate_name=candidate_name,
            injection_hits=injection_hits,
        )
        latency_ms = max(latency_ms, int((time.perf_counter() - t0) * 1000))

    crm_logged = False
    crm_record_id = None
    webhook_status = None

    if auto_log:
        record = crm_store.add_candidate(
            job_title=job_title,
            source_type=source_type,
            result=result,
            engine=engine,
        )
        crm_logged = True
        crm_record_id = record["id"]

        if result.decision in {"Shortlist", "Maybe"}:
            webhook_status = await dispatch_webhook(
                event_type="resume_screened",
                record=record,
            )

    return ResumeScreenResponse(
        result=result,
        extracted_chars=len(extracted_text),
        source_type=source_type,
        engine=engine,
        model=model_used if engine == "groq" else None,
        latency_ms=latency_ms,
        fallback_reason=fallback_reason if engine != "groq" else None,
        crm_logged=crm_logged,
        crm_record_id=crm_record_id,
        webhook_status=webhook_status,
    )
