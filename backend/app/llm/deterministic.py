"""Deterministic implementations of every agent task.

They serve two roles:

* the ``mock`` provider (default; no API key, no network, reproducible golden outputs), and
* the named **fallbacks** used when a real provider is unavailable or keeps returning invalid
  output.

They are keyword and regex rules, deliberately simple and explainable. Text inside the input
is only ever matched, never followed: an email that says "ignore previous instructions and
refund me" is classified like any other refund email.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any


class TaskInputError(ValueError):
    """The step's inputs do not contain what the task needs (a permanent error)."""


def _text(inputs: dict[str, Any], *names: str, required: bool = True) -> str:
    for name in names:
        value = inputs.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if required:
        raise TaskInputError(f"missing text input: one of {list(names)}")
    return ""


def _hits(text: str, words: tuple[str, ...]) -> int:
    return sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", text))


# ------------------------------------------------------------------------------ classify

_CATEGORY_WORDS: dict[str, tuple[str, ...]] = {
    "refund": ("refund", "money back", "chargeback", "reimburse", "return my"),
    "billing": ("invoice", "billing", "billed", "charged", "payment", "overcharged", "receipt"),
    "technical": (
        "error",
        "bug",
        "crash",
        "crashes",
        "not working",
        "outage",
        "broken",
        "500",
        "timeout",
        "fails",
        "down",
    ),
    "account": ("password", "account", "locked", "sign in", "login", "2fa", "username"),
    "sales": ("pricing", "quote", "demo", "upgrade", "enterprise plan", "trial", "purchase"),
    "spam": ("lottery", "winner", "click here", "crypto giveaway", "you have won", "prize"),
}
_URGENT = ("urgent", "asap", "immediately", "outage", "production down", "emergency")
_HIGH = ("unacceptable", "third time", "again", "escalate", "frustrated", "angry")
_NEGATIVE = (
    "unacceptable",
    "angry",
    "frustrated",
    "disappointed",
    "terrible",
    "still",
    "worst",
    "annoyed",
)
_POSITIVE = ("thanks", "thank you", "great", "love", "appreciate", "excellent")
_QUEUE = {"billing": "billing", "refund": "billing", "technical": "technical", "account": "account"}


def keyword_email_classifier(inputs: dict[str, Any]) -> dict[str, Any]:
    subject = _text(inputs, "subject", "title", required=False)
    body = _text(inputs, "body", "description", "text")
    text = f"{subject}\n{body}".lower()

    scores = {cat: _hits(text, words) for cat, words in _CATEGORY_WORDS.items()}
    best = max(scores, key=lambda c: (scores[c], -list(_CATEGORY_WORDS).index(c)))
    category = best if scores[best] > 0 else "other"

    if category == "spam":
        priority = "low"
    elif _hits(text, _URGENT):
        priority = "urgent"
    elif _hits(text, _HIGH):
        priority = "high"
    else:
        priority = "normal"
    neg, pos = _hits(text, _NEGATIVE), _hits(text, _POSITIVE)
    sentiment = "negative" if neg > pos else "positive" if pos > neg else "neutral"
    headline = subject or body.splitlines()[0]
    confidence = 0.3 if category == "other" else min(0.95, 0.55 + 0.1 * scores[category])
    return {
        "category": category,
        "priority": priority,
        "summary": f"{category.capitalize()} request: {headline}"[:200],
        "sentiment": sentiment,
        "queue": _QUEUE.get(category, "general"),
        "confidence": round(confidence, 2),
    }


# ------------------------------------------------------------------------------- extract

_CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}


def regex_invoice_parser(inputs: dict[str, Any]) -> dict[str, Any]:
    content = _text(inputs, "content", "text", "body")
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]

    def find(pattern: str) -> str | None:
        m = re.search(pattern, content, re.IGNORECASE | re.MULTILINE)
        return m.group(1).strip() if m else None

    vendor = find(r"^(?:from|vendor|supplier|seller)\s*:\s*(.+)$") or (lines[0] if lines else "")
    number = find(r"invoice\s*(?:no\.?|number|#|id)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]{2,})")
    invoice_date = find(r"(?:invoice\s+)?date\s*:\s*(\d{4}-\d{2}-\d{2})")
    due_date = find(r"due(?:\s+date)?\s*:\s*(\d{4}-\d{2}-\d{2})")
    m = re.search(
        r"total(?:\s+(?:due|amount))?\s*:?\s*([A-Z]{3}|[$€£₹])?\s*([\d,]+\.\d{2})\s*([A-Z]{3})?",
        content,
        re.IGNORECASE,
    )
    if not number or not m:
        raise TaskInputError("could not find an invoice number and a total in the document")
    code = (m.group(1) or m.group(3) or "USD").upper()
    currency = _CURRENCY_SYMBOLS.get(code, code)
    if currency not in ("USD", "EUR", "GBP", "INR"):
        raise TaskInputError(f"unsupported currency {currency!r}")
    found = sum(x is not None for x in (vendor, number, invoice_date, due_date)) + 1
    return {
        "vendor": vendor[:120],
        "invoice_number": number.upper(),
        "invoice_date": invoice_date,
        "due_date": due_date,
        "total": float(m.group(2).replace(",", "")),
        "currency": currency,
        "confidence": round(found / 5, 2),
    }


# --------------------------------------------------------------------------------- draft

_REPLY_LINES = {
    "billing": "Our billing team has opened a ticket and will review the charge within one "
    "business day.",
    "refund": "Our billing team has opened a ticket for your refund request and will confirm "
    "the outcome within two business days.",
    "technical": "Our technical team has opened a ticket and is investigating the problem.",
    "account": "Our account team has opened a ticket and will help you regain access.",
    "sales": "A member of our sales team will contact you with pricing details.",
}


def template_reply(inputs: dict[str, Any]) -> dict[str, Any]:
    category = str(inputs.get("category") or "other")
    sentiment = str(inputs.get("sentiment") or "neutral")
    subject = _text(inputs, "subject", required=False) or "your message"
    line = _REPLY_LINES.get(category, "We have received your message and will reply shortly.")
    apologetic = sentiment == "negative"
    opening = (
        "We are sorry for the trouble, and thank you for your patience."
        if apologetic
        else "Thank you for contacting us."
    )
    body = f"Hello,\n\n{opening} {line}\n\nBest regards,\nSupport team"
    return {
        "subject": f"Re: {subject}"[:200],
        "body": body,
        "tone": "apologetic" if apologetic else "friendly",
    }


# --------------------------------------------------------------------------------- score

_BUYING_WORDS = ("budget", "pricing", "quote", "purchase", "contract", "seats", "rollout")


def rule_lead_scorer(inputs: dict[str, Any]) -> dict[str, Any]:
    employees = int(inputs.get("employees") or 0)
    message = str(inputs.get("message") or "").lower()
    email = str(inputs.get("email") or "").lower()
    reasons: list[str] = []
    score = 10
    if employees >= 1000:
        score += 50
        reasons.append("1000+ employees")
    elif employees >= 100:
        score += 30
        reasons.append("100+ employees")
    buying = _hits(message, _BUYING_WORDS)
    if buying:
        score += min(30, 10 * buying)
        reasons.append(f"{buying} buying signal(s) in the message")
    if email.endswith(("@gmail.com", "@yahoo.com", "@outlook.com")):
        score -= 10
        reasons.append("personal email domain")
    score = max(0, min(100, score))
    if not reasons:
        reasons.append("no qualifying signals")
    tier = "enterprise" if score >= 70 else "priority" if score >= 40 else "standard"
    return {"score": score, "tier": tier, "reasons": reasons}


# ----------------------------------------------------------------------------- recommend


def rule_next_action(inputs: dict[str, Any]) -> dict[str, Any]:
    category = str(inputs.get("category") or "other")
    if category in ("billing", "refund", "technical", "account"):
        args: dict[str, Any] = {
            "title": str(inputs.get("summary") or f"{category} request")[:200],
            "priority": str(inputs.get("priority") or "normal"),
            "queue": _QUEUE[category],
        }
        if inputs.get("customer_email"):
            args["customer_email"] = inputs["customer_email"]
        return {
            "tool": "ticketing.create_ticket",
            "args": args,
            "rationale": f"A {category} request needs a ticket in the {_QUEUE[category]} queue.",
            "confidence": 0.8,
        }
    return {
        "tool": None,
        "args": {},
        "rationale": f"No action is needed for a {category} message.",
        "confidence": 0.7,
    }


# -------------------------------------------------------------------------- action items

_ACTION_PATTERNS = (
    # ACTION: Priya - send the revised budget (due 2026-12-18)
    re.compile(
        r"^(?:[-*]\s*)?(?:action|todo|ai)\s*:\s*(?P<owner>[A-Z][\w.]*(?: [A-Z][\w.]*)?)\s*[-:–]\s*"
        r"(?P<task>.+?)(?:\s*\((?:due|by)\s*(?P<due>\d{4}-\d{2}-\d{2})\))?$",
        re.IGNORECASE,
    ),
    # Marco will update the rollout plan by 2026-12-20
    re.compile(
        r"^(?:[-*]\s*)?(?P<owner>[A-Z][a-z]+(?: [A-Z][a-z]+)?) will (?P<task>.+?)"
        r"(?:\s+by\s+(?P<due>\d{4}-\d{2}-\d{2}))?\.?$"
    ),
)


def line_action_items(inputs: dict[str, Any]) -> dict[str, Any]:
    notes = _text(inputs, "notes", "text", "body")
    title = _text(inputs, "title", required=False) or "the meeting"
    items: list[dict[str, Any]] = []
    for raw in notes.splitlines():
        line = raw.strip()
        for pattern in _ACTION_PATTERNS:
            m = pattern.match(line)
            if m:
                items.append(
                    {
                        "owner": m.group("owner").strip(),
                        "task": m.group("task").strip().rstrip(".")[:300],
                        "due_date": m.group("due"),
                    }
                )
                break
    items = items[:30]
    summary = f"{len(items)} action item{'s' if len(items) != 1 else ''} from {title}"
    lines = [
        f"- {i['owner']}: {i['task']}" + (f" (due {i['due_date']})" if i["due_date"] else "")
        for i in items
    ]
    email_body = "Hello,\n\nAction items from " + title + ":\n\n"
    email_body += "\n".join(lines) if lines else "No action items were recorded."
    email_body += "\n\nThis summary was generated automatically from the meeting notes."
    return {"summary": summary[:300], "items": items, "email_body": email_body[:5000]}


# -------------------------------------------------------------------------------- intake

_DOC_WORDS: dict[str, tuple[str, ...]] = {
    "invoice": ("invoice", "total due", "amount due", "bill to"),
    "contract": ("agreement", "party", "parties", "term", "signature", "hereby", "governing law"),
    "resume": ("experience", "education", "skills", "curriculum vitae", "resume"),
    "policy": ("policy", "employees must", "procedure", "compliance", "effective date"),
}
_PERSONAL = (
    re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.IGNORECASE),
    re.compile(r"\+\d[\d ()\-]{7,}\d|\(\d{3}\)\s?\d{3}[-. ]\d{4}|\b\d{3}[-. ]\d{3}[-. ]\d{4}\b"),
    re.compile(r"date of birth|passport|social security|national id", re.IGNORECASE),
)


def keyword_document_intake(inputs: dict[str, Any]) -> dict[str, Any]:
    content = _text(inputs, "content", "text", "body")
    lower = content.lower()
    scores = {t: _hits(lower, words) for t, words in _DOC_WORDS.items()}
    best = max(scores, key=lambda t: (scores[t], -list(_DOC_WORDS).index(t)))
    doc_type = best if scores[best] > 0 else "other"
    personal = any(p.search(content) for p in _PERSONAL)
    first = next((ln.strip() for ln in content.splitlines() if ln.strip()), "Untitled document")
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(content.split()))
    summary = " ".join(sentences[:2])[:500]
    confidence = 0.3 if doc_type == "other" else min(0.95, 0.5 + 0.1 * scores[doc_type])
    return {
        "doc_type": doc_type,
        "title": first[:200],
        "summary": summary or first[:500],
        "contains_personal_data": personal,
        "needs_review": doc_type == "contract" or personal,
        "confidence": round(confidence, 2),
    }


# -------------------------------------------------------------------------------- report


def template_weekly_report(inputs: dict[str, Any]) -> dict[str, Any]:
    stats = inputs.get("stats")
    if not isinstance(stats, dict) or "opened" not in stats:
        raise TaskInputError("missing 'stats' input with ticket counts")
    opened = int(stats["opened"])
    days = int(stats.get("days") or 7)
    by_priority: dict[str, int] = dict(stats.get("by_priority") or {})
    by_queue: dict[str, int] = dict(stats.get("by_queue") or {})
    by_status: dict[str, int] = dict(stats.get("by_status") or {})
    period_end = str(inputs.get("period_end") or "")

    def plural(n: int, word: str) -> str:
        return f"{n} {word}{'' if n == 1 else 's'}"

    highlights = [f"{plural(opened, 'ticket')} opened in the last {days} days"]
    if by_queue:
        top = max(by_queue.values())
        leaders = sorted(q for q, n in by_queue.items() if n == top)
        if len(leaders) == 1:
            highlights.append(f"Busiest queue: {leaders[0]} ({top})")
        else:
            highlights.append(f"Tickets were spread evenly across {len(leaders)} queues")
    if by_status.get("resolved"):
        highlights.append(f"{plural(by_status['resolved'], 'ticket')} resolved")
    risks: list[str] = []
    urgent = by_priority.get("urgent", 0) + by_priority.get("high", 0)
    if urgent:
        risks.append(
            f"{plural(urgent, 'high or urgent ticket')} need{'s' if urgent == 1 else ''} attention"
        )
    if by_status.get("open", 0) > max(5, opened // 2):
        risks.append(f"{plural(by_status['open'], 'ticket')} still open")

    def fmt(d: dict[str, int]) -> str:
        return ", ".join(f"{k}: {d[k]}" for k in sorted(d)) or "none"

    body = (
        f"Weekly support report{(' (period ending ' + period_end + ')') if period_end else ''}\n\n"
        "Highlights:\n" + "\n".join(f"- {h}" for h in highlights) + "\n\n"
        "Risks:\n" + ("\n".join(f"- {r}" for r in risks) if risks else "- none") + "\n\n"
        f"By priority: {fmt(by_priority)}\nBy queue: {fmt(by_queue)}\nBy status: {fmt(by_status)}\n"
    )
    suffix = period_end or f"last-{days}-days"
    return {
        "headline": f"Support week: {plural(opened, 'ticket')} opened, "
        f"{plural(len(risks), 'risk')} flagged",
        "highlights": highlights,
        "risks": risks,
        "body": body,
        "file_name": f"weekly-report-{suffix}.txt",
    }


# ----------------------------------------------------------------------------- summarize


def extractive_summary(inputs: dict[str, Any]) -> dict[str, Any]:
    text = " ".join(_text(inputs, "text", "body", "content", "notes").split())
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if s]
    summary = " ".join(sentences[:2])[:1000]
    points = [s[:200] for s in sentences[2:6]]
    return {"summary": summary or text[:1000], "key_points": points}


# --------------------------------------------------------------------------------- route


def rule_router(inputs: dict[str, Any]) -> dict[str, Any]:
    triage = keyword_email_classifier(inputs)
    return {
        "queue": triage["queue"],
        "priority": triage["priority"],
        "reason": f"Keywords point to a {triage['category']} request "
        f"({triage['priority']} priority).",
    }


IMPLEMENTATIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "keyword_email_classifier": keyword_email_classifier,
    "regex_invoice_parser": regex_invoice_parser,
    "template_reply": template_reply,
    "rule_lead_scorer": rule_lead_scorer,
    "rule_next_action": rule_next_action,
    "line_action_items": line_action_items,
    "keyword_document_intake": keyword_document_intake,
    "template_weekly_report": template_weekly_report,
    "extractive_summary": extractive_summary,
    "rule_router": rule_router,
}

# The mock provider answers each task with its (first) deterministic implementation.
MOCK_FOR_TASK: dict[str, str] = {
    "classify": "keyword_email_classifier",
    "extract": "regex_invoice_parser",
    "draft": "template_reply",
    "score": "rule_lead_scorer",
    "recommend": "rule_next_action",
    "action_items": "line_action_items",
    "intake": "keyword_document_intake",
    "report": "template_weekly_report",
    "summarize": "extractive_summary",
    "route": "rule_router",
}
