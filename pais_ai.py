"""Optional Gemini integration.

Safeguards:
* API key only from the GEMINI_API_KEY environment variable (never stored in the database or UI).
* Nothing is sent unless the caller passes `authorized=True` after an explicit user confirmation.
* Prompts contain aggregated figures and exception text only - never names, PAN, bank accounts
  or raw payroll rows. Employee IDs are replaced by stable pseudonyms (EMP-001...) before sending.
* AI output is commentary only; it cannot change records, approve payments or find fraud.
"""
from __future__ import annotations

import json
import os
import re

import pandas as pd

SYSTEM_RULES = (
    "You are an assistant to a payroll auditor. Use ONLY the figures provided; never invent numbers. "
    "Do not conclude that any person committed fraud or misconduct - describe control gaps and indicators that need human "
    "verification. Do not approve, release or reverse payments and do not suggest editing records without human approval. "
    "Write in clear professional English suitable for an audit committee."
)


def available() -> tuple[bool, str]:
    if not os.environ.get("GEMINI_API_KEY"):
        return False, "GEMINI_API_KEY is not set. Set the environment variable and restart to enable AI commentary."
    try:
        import google.genai
        return True, "Gemini is configured."
    except ImportError:
        try:
            import google.generativeai
            return True, "Gemini is configured."
        except ImportError:
            return False, "Install the 'google-genai' package (pip install google-genai) to enable Gemini."


def pseudonymise(df: pd.DataFrame, col: str = "employee_id") -> tuple[pd.DataFrame, dict]:
    ids = list(dict.fromkeys(df[col].dropna().astype(str))) if col in df else []
    m = {e: f"EMP-{i + 1:03d}" for i, e in enumerate(ids)}
    out = df.copy()
    if col in out:
        out[col] = out[col].astype(str).map(m).where(out[col].notna())
    return out, m


def _strip_ids(text_: str, mapping: dict) -> str:
    for real, alias in mapping.items():
        text_ = re.sub(rf"\b{re.escape(real)}\b", alias, text_)
    return text_


def build_context(exc: pd.DataFrame, kpis: dict, max_rows: int = 25) -> tuple[str, dict]:
    """Aggregated, de-identified facts for the prompt."""
    top = exc.sort_values("financial_impact", ascending=False).head(max_rows) if len(exc) else exc
    top_p, mapping = pseudonymise(top)
    rows = []
    for r in top_p.itertuples():
        rows.append({"employee": r.employee_id, "department": r.department, "period": r.period, "rule": r.rule_name,
                     "severity": r.severity, "impact_inr": round(r.financial_impact, 2), "impact_type": r.impact_type,
                     "explanation": _strip_ids(r.explanation, mapping)})
    summ = {}
    if len(exc):
        summ = {"exceptions": int(len(exc)), "by_rule": exc["rule_name"].value_counts().to_dict(),
                "by_severity": exc["severity"].value_counts().to_dict(),
                "total_by_type_inr": {k: round(float(v), 2) for k, v in exc.groupby("impact_type")["financial_impact"].sum().items()}}
    payload = {"kpis": {k: v for k, v in kpis.items() if v is not None}, "summary": summ, "top_exceptions": rows}
    return json.dumps(payload, indent=1, default=str), mapping


TASKS = {
    "summary": "Summarise the audit findings in 6-8 bullet points for the Finance Controller, ordered by financial significance.",
    "commentary": "Write 3 short paragraphs of management commentary: overall position, main risk themes, and priorities for next month.",
    "controls": "Suggest 6 concrete control improvements linked to the rule types that fired. For each, state the control and the risk it mitigates.",
    "observations": "Draft formal audit observations (Condition, Criteria, Cause, Effect, Recommendation) for the 3 most significant themes.",
    "explain": "Explain in plain language what each listed anomaly means, what could legitimately explain it, and what evidence an auditor should request.",
}


def generate(task: str, exc: pd.DataFrame, kpis: dict, authorized: bool, model: str | None = None) -> str:
    if not authorized:
        raise PermissionError("Sending data to an external AI service requires explicit authorisation.")
    ok, msg = available()
    if not ok:
        raise RuntimeError(msg)
    if task not in TASKS:
        raise ValueError("Unknown AI task.")
    context, mapping = build_context(exc, kpis)
    prompt = f"{SYSTEM_RULES}\n\nTASK: {TASKS[task]}\n\nDATA (de-identified, computed by deterministic code):\n{context}"
    model = model or os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
    key = os.environ["GEMINI_API_KEY"]
    try:
        from google import genai
        client = genai.Client(api_key=key)
        text_ = client.models.generate_content(model=model, contents=prompt).text
    except ImportError:
        import google.generativeai as legacy
        legacy.configure(api_key=key)
        text_ = legacy.GenerativeModel(model).generate_content(prompt).text
    # re-identify pseudonyms for display to the authorised user
    for real, alias in mapping.items():
        text_ = text_.replace(alias, real)
    return text_ or "(The model returned no text.)"


def preview_payload(exc: pd.DataFrame, kpis: dict) -> str:
    """Exactly what would be sent - shown to the user before they authorise."""
    return build_context(exc, kpis)[0]
