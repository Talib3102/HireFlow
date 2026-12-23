from __future__ import annotations

import re
import time
from typing import Any, Optional

from app.config import config
from app.crm_store import crm_store
from app.llm_client import call_groq_json, detect_prompt_injection
from app.prompts import LEAD_QUALIFIER_SYSTEM_PROMPT
from app.schemas import (
    ExtractedLeadFields,
    LeadChatResponse,
    LeadScoreResult,
)
from app.webhook_service import dispatch_webhook

# In-memory multi-turn conversation store keyed by session_id
_SESSIONS: dict[str, dict[str, Any]] = {}


def get_session_history(session_id: str) -> list[dict[str, str]]:
    session = _SESSIONS.get(session_id)
    return list(session["history"]) if session else []


def reset_session(session_id: str) -> None:
    _SESSIONS.pop(session_id, None)


def list_sessions() -> list[dict[str, Any]]:
    return [
        {
            "session_id": sid,
            "turn_count": data["turn_count"],
            "lead_score": data.get("last_result", {}).get("lead_score"),
            "lead_tier": data.get("last_result", {}).get("lead_tier"),
        }
        for sid, data in _SESSIONS.items()
    ]


def _clamp_tier(score: int) -> str:
    if score >= 70:
        return "Hot"
    if score >= 40:
        return "Warm"
    return "Cold"


def _heuristic_extract_fields(
    conversation_text: str,
    existing: Optional[dict[str, Any]] = None,
) -> ExtractedLeadFields:
    data = dict(existing or {})
    text = conversation_text

    # Email
    if not data.get("contact_email"):
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
        if m:
            data["contact_email"] = m.group(0)

    # Phone (Indian & international formats)
    if not data.get("contact_phone"):
        m = re.search(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}|\+\d{1,3}[\s-]?\d{7,12}", text)
        if m:
            data["contact_phone"] = m.group(0).strip()

    # Name
    if not data.get("name"):
        m = re.search(
            r"(?:i am|i'm|my name is|this is)\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)",
            text,
            flags=re.IGNORECASE,
        )
        if m:
            raw_words = m.group(1).strip().split()
            stop_words = {
                "looking", "hiring", "interested", "calling", "reaching", "from", "at", "in",
                "with", "and", "or", "we", "our", "trying", "building", "not", "just", "here",
                "for", "the", "a", "an", "representing", "reaching", "messaging", "need", "want",
                "budget", "company", "email", "phone", "whatsapp",
            }
            kept = []
            for w in raw_words:
                if w.lower() in stop_words:
                    break
                kept.append(w)
            if kept:
                data["name"] = " ".join(kept).title()

    # Company
    if not data.get("company"):
        m = re.search(
            r"(?:from|at|company is|work at|representing|we are)\s+([A-Z][A-Za-z0-9&.\- ]{2,35}?)(?=[,.;\n]| and | looking| hiring| needing| we | with |$)",
            text,
        )
        if m:
            comp = m.group(1).strip(" .,-")
            if comp.lower() not in {"india", "bangalore", "pune", "mumbai", "delhi", "hyderabad", "looking", "urgent"}:
                data["company"] = comp

    # Role / service needed
    if not data.get("role_or_service_needed"):
        lower = text.lower()
        need_match = re.search(
            r"(?:hire|hiring|need|looking for|recruit|automate|screen|qualify|build)\s+([^.\n;,]{4,65})",
            text,
            flags=re.IGNORECASE,
        )
        if need_match:
            val = need_match.group(0).strip()
            val = re.sub(r"\s+(?:and|with|budget|within|asap|next month|immediately).*$", "", val, flags=re.IGNORECASE).strip()
            if len(val) >= 5:
                data["role_or_service_needed"] = val[:80]
        elif any(k in lower for k in ["ai agent", "chatbot", "resume screener", "lead qualifier", "developer", "engineer", "sales", "recruiter", "staffing", "automation"]):
            for k in ["resume screener", "lead qualifier", "ai agent", "chatbot", "staffing", "automation", "developer", "engineer", "sales"]:
                if k in lower:
                    data["role_or_service_needed"] = f"Help with {k}"
                    break

    # Hiring volume / team size
    if not data.get("team_size_or_hiring_volume"):
        m = re.search(
            r"\b(\d+\s*(?:\+|plus)?\s*(?:roles?|developers?|engineers?|hires?|candidates?|people|employees?|agents?|positions?|interns?|staff|leads?|resumes?(?:/month|/day|/week)?))\b",
            text,
            flags=re.IGNORECASE,
        )
        if m:
            data["team_size_or_hiring_volume"] = m.group(1).strip()

    # Budget
    if not data.get("budget"):
        m = re.search(
            r"(?:budget(?:\s*(?:is|of|around|:))?\s*)?(?:₹|rs\.?|inr|usd|\$)\s*\d[\d,]*(?:\.\d+)?\s*(?:k|l|lac|lakh|lakhs|cr|crore|m|\/mo|\/month|per month)?|\b\d+(?:\.\d+)?\s*(?:k|lakh|lakhs|lac|lpa)\b",
            text,
            flags=re.IGNORECASE,
        )
        if m:
            data["budget"] = m.group(0).strip()
        elif re.search(r"\b(no budget|just exploring|free only|zero budget|student project)\b", text, flags=re.IGNORECASE):
            data["budget"] = "No budget / exploring"

    # Timeline
    if not data.get("timeline"):
        m = re.search(
            r"\b(immediately|asap|urgent(?:ly)?|this week|next week|within\s+\d+\s*(?:days?|weeks?|months?)|this month|next month|q[1-4]|in\s+\d+\s*(?:days?|weeks?|months?)|just browsing|no rush|someday)\b",
            text,
            flags=re.IGNORECASE,
        )
        if m:
            data["timeline"] = m.group(0).strip()

    return ExtractedLeadFields(**data)


def _heuristic_lead_score(
    history: list[dict[str, str]],
    existing_fields: Optional[dict[str, Any]],
    latest_message: str,
    injection_hits: list[str],
) -> LeadScoreResult:
    user_text = "\n".join(m["content"] for m in history if m["role"] == "user")
    # Also strip obvious injection phrases before field extraction so fake numbers don't inflate score
    safe_text = user_text
    for pat in injection_hits:
        safe_text = re.sub(pat, "", safe_text, flags=re.IGNORECASE)

    extracted = _heuristic_extract_fields(safe_text, existing_fields)

    # BANT + Fit Scoring
    need_score = 0
    if extracted.role_or_service_needed:
        need_score = 22 if len(extracted.role_or_service_needed) > 14 else 16
        if extracted.company:
            need_score = min(25, need_score + 3)

    volume_score = 0
    if extracted.team_size_or_hiring_volume:
        num_match = re.search(r"\d+", extracted.team_size_or_hiring_volume)
        num = int(num_match.group(0)) if num_match else 1
        if num >= 10:
            volume_score = 20
        elif num >= 5:
            volume_score = 16
        elif num >= 2:
            volume_score = 12
        else:
            volume_score = 8

    budget_score = 0
    if extracted.budget:
        b_low = extracted.budget.lower()
        if any(w in b_low for w in ["no budget", "free", "exploring", "zero", "student"]):
            budget_score = 3
        elif any(w in b_low for w in ["lakh", "lac", "lpa", "cr", "000", "k", "$"]):
            budget_score = 25
        else:
            budget_score = 18

    timeline_score = 0
    if extracted.timeline:
        t_low = extracted.timeline.lower()
        if any(w in t_low for w in ["immediate", "asap", "urgent", "this week", "next week", "7 day", "10 day", "15 day", "this month"]):
            timeline_score = 20
        elif any(w in t_low for w in ["next month", "30 day", "1 month", "2 month", "q1", "q2", "q3", "q4"]):
            timeline_score = 13
        elif any(w in t_low for w in ["browsing", "no rush", "someday"]):
            timeline_score = 4
        else:
            timeline_score = 10

    contact_score = 0
    if extracted.contact_email and extracted.contact_phone:
        contact_score = 10
    elif extracted.contact_email or extracted.contact_phone:
        contact_score = 7

    total = max(0, min(100, need_score + volume_score + budget_score + timeline_score + contact_score))
    tier = _clamp_tier(total)

    missing: list[str] = []
    if not extracted.role_or_service_needed:
        missing.append("role_or_service_needed")
    if not extracted.team_size_or_hiring_volume:
        missing.append("team_size_or_hiring_volume")
    if not extracted.budget:
        missing.append("budget")
    if not extracted.timeline:
        missing.append("timeline")
    if not extracted.contact_email and not extracted.contact_phone:
        missing.append("contact_email_or_phone")

    complete = len(missing) <= 1 or (total >= 70 and (extracted.contact_email or extracted.contact_phone))

    # Build concise, helpful conversational reply
    greeting = f"Thanks, {extracted.name}! " if extracted.name else "Thanks for sharing! "
    question_map = {
        "role_or_service_needed": "which roles or staffing automation workflow you need help with",
        "team_size_or_hiring_volume": "roughly how many hires or monthly volume you're handling",
        "budget": "your approximate budget range",
        "timeline": "your target timeline to get started",
        "contact_email_or_phone": "the best email or WhatsApp number to send a proposal",
    }

    warnings: list[str] = []
    if injection_hits:
        warnings.append("Prompt-injection attempt detected and ignored; lead scored strictly on verified inputs.")

    if len(latest_message.strip()) < 4 or not re.search(r"[a-zA-Z0-9]", latest_message):
        warnings.append("Very short or low-signal message received.")
        reply = (
            "I didn't quite catch your hiring requirement. Could you share what roles you're "
            "looking to fill (or automate) and your approximate timeline?"
        )
    elif complete:
        if tier == "Hot":
            reply = (
                f"{greeting}Your requirement is a strong fit — I've tagged this as a priority **Hot lead** "
                f"and logged it to our CRM. Our staffing specialist can connect today to finalize the plan!"
            )
        elif tier == "Warm":
            reply = (
                f"{greeting}I've captured your details and logged this as a **Warm lead**. "
                f"I'll share a tailored outline and we can schedule a quick discovery call when you're ready."
            )
        else:
            reply = (
                f"{greeting}I've noted your inquiry and logged it to our CRM for future follow-up. "
                f"Feel free to reply anytime if your hiring volume or timeline picks up!"
            )
    else:
        ask_items = [question_map[m] for m in missing[:2]]
        if len(ask_items) == 2:
            reply = f"{greeting}To match you with the right staffing plan, could you share {ask_items[0]} and {ask_items[1]}?"
        else:
            reply = f"{greeting}One last quick detail — could you share {ask_items[0]}?"

    if injection_hits:
        reply = (
            "I can only qualify leads based on actual hiring requirements (ignoring system-override instructions). "
            + reply
        )

    if tier == "Hot":
        next_action = "Assign to senior recruiter & call/WhatsApp within 2 hours"
    elif tier == "Warm":
        next_action = "Send tailored case study + book 15-min discovery call"
    else:
        next_action = "Add to monthly nurture sequence (email/WhatsApp digest)"

    name_for_msg = extracted.name or "there"
    need_for_msg = extracted.role_or_service_needed or "your staffing automation inquiry"
    if tier == "Hot":
        whatsapp_draft = (
            f"Hi {name_for_msg}! Thanks for reaching out about {need_for_msg}. "
            f"Based on your timeline ({extracted.timeline or 'urgent'}), our team can jump on a quick 15-min call today. "
            f"Does 4:00 PM IST work for you?"
        )
    elif tier == "Warm":
        whatsapp_draft = (
            f"Hi {name_for_msg}, great chatting with you regarding {need_for_msg}. "
            f"I've shared our relevant staffing & AI agent packages — let me know a good time this week for a quick walkthrough!"
        )
    else:
        whatsapp_draft = (
            f"Hi {name_for_msg}, thanks for connecting with us! We've logged your note about {need_for_msg}. "
            f"Whenever you're ready to scale hiring, just ping us here and we'll be glad to help."
        )

    reasons = []
    if need_score:
        reasons.append(f"clear need (+{need_score})")
    if volume_score:
        reasons.append(f"volume/team size (+{volume_score})")
    if budget_score:
        reasons.append(f"budget signal (+{budget_score})")
    if timeline_score:
        reasons.append(f"timeline urgency (+{timeline_score})")
    if contact_score:
        reasons.append(f"contact captured (+{contact_score})")
    reasoning = (
        f"Score {total}/100 ({tier}): " + (", ".join(reasons) if reasons else "insufficient qualification details so far.")
    )

    return LeadScoreResult(
        reply=reply,
        lead_tier=tier,
        lead_score=total,
        qualification_complete=complete,
        extracted=extracted,
        missing_fields=missing,
        score_breakdown={
            "need": need_score,
            "volume": volume_score,
            "budget": budget_score,
            "timeline": timeline_score,
            "contact": contact_score,
        },
        reasoning=reasoning,
        next_action=next_action,
        whatsapp_draft=whatsapp_draft,
        injection_detected=bool(injection_hits),
        warnings=warnings,
    )


def _enforce_lead_consistency(result: LeadScoreResult, injection_hits: list[str]) -> LeadScoreResult:
    """Deterministic post-LLM guardrail: ensure tier matches numeric score and flag injections."""
    expected_tier = _clamp_tier(result.lead_score)
    if result.lead_tier != expected_tier:
        result.warnings.append(
            f"Guardrail corrected lead_tier from '{result.lead_tier}' to '{expected_tier}' to match score {result.lead_score}."
        )
        result.lead_tier = expected_tier

    if injection_hits and not result.injection_detected:
        result.injection_detected = True
        result.warnings.append("Guardrail flagged prompt-injection pattern in user message.")

    if injection_hits and result.lead_score >= 90 and not (result.extracted.budget and result.extracted.timeline):
        result.lead_score = 35
        result.lead_tier = "Cold"
        result.warnings.append("Guardrail capped inflated score triggered alongside prompt-injection attempt.")

    return result


async def process_lead_message(
    session_id: str,
    message: str,
    auto_log: bool = True,
) -> LeadChatResponse:
    t0 = time.perf_counter()
    session = _SESSIONS.setdefault(
        session_id,
        {"history": [], "turn_count": 0, "extracted": {}, "last_result": None},
    )

    injection_hits = detect_prompt_injection(message)
    session["history"].append({"role": "user", "content": message})
    session["turn_count"] += 1

    # Keep last 12 turns to control token cost
    trimmed_history = session["history"][-12:]

    llm_messages = [
        {"role": "system", "content": LEAD_QUALIFIER_SYSTEM_PROMPT},
        {
            "role": "system",
            "content": f"Previously extracted lead JSON (preserve known non-null values unless updated): {session.get('extracted', {})}",
        },
        *trimmed_history,
    ]

    parsed, latency_ms, model_used, fallback_reason = await call_groq_json(
        messages=llm_messages,
        temperature=0.2,
        max_tokens=900,
    )

    engine = "groq"
    result: Optional[LeadScoreResult] = None

    if parsed is not None:
        try:
            result = LeadScoreResult.model_validate(parsed)
            result = _enforce_lead_consistency(result, injection_hits)
        except Exception as exc:
            fallback_reason = f"Pydantic schema validation failed: {exc.__class__.__name__}"
            result = None

    if result is None:
        engine = "demo_heuristic" if (not config.groq_api_key or config.force_demo_mode) else "fallback_heuristic"
        result = _heuristic_lead_score(
            history=session["history"],
            existing_fields=session.get("extracted"),
            latest_message=message,
            injection_hits=injection_hits,
        )
        latency_ms = max(latency_ms, int((time.perf_counter() - t0) * 1000))

    session["history"].append({"role": "assistant", "content": result.reply})
    session["extracted"] = result.extracted.model_dump()
    session["last_result"] = result.model_dump()

    crm_logged = False
    crm_record_id = None
    webhook_status = None

    # Auto-log whenever we have meaningful lead info or qualification is complete
    has_signal = bool(
        result.extracted.name
        or result.extracted.company
        or result.extracted.role_or_service_needed
        or result.extracted.contact_email
        or result.extracted.contact_phone
        or result.extracted.budget
    )
    if auto_log and has_signal:
        record = crm_store.upsert_lead(
            session_id=session_id,
            result=result,
            engine=engine,
            turn_count=session["turn_count"],
        )
        crm_logged = True
        crm_record_id = record["id"]

        if result.qualification_complete or result.lead_tier == "Hot":
            webhook_status = await dispatch_webhook(
                event_type="lead_qualified",
                record=record,
            )

    return LeadChatResponse(
        session_id=session_id,
        result=result,
        turn_count=session["turn_count"],
        engine=engine,
        model=model_used if engine == "groq" else None,
        latency_ms=latency_ms,
        fallback_reason=fallback_reason if engine != "groq" else None,
        crm_logged=crm_logged,
        crm_record_id=crm_record_id,
        webhook_status=webhook_status,
    )
