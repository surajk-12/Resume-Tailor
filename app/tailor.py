"""Gemini-powered resume tailoring with strict anti-hallucination safeguards."""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field


class ConfigurationError(Exception):
    """Raised when Gemini API configuration is missing or invalid."""


class QuotaExceededError(Exception):
    """Raised when Gemini API rate-limit (HTTP 429) persists after retries."""


class TailoringError(Exception):
    """Raised when Gemini fails to generate or validate tailored content."""


class SkillGroup(BaseModel):
    category: str = Field(description="Clean skill category name, e.g. 'Languages' or 'Frontend'")
    skills: list[str] = Field(
        description="Prioritized skills strictly present in master_resume.json"
    )


class TailoredWorkProjectSchema(BaseModel):
    name: str = Field(description="Exact project name from master_resume.json experience.projects")
    role: str = Field(description="Exact role for this project from master_resume.json")
    tech_stack: list[str] = Field(
        description="Technologies used in this project, strictly from master_resume.json"
    )
    bullets: list[str] = Field(
        description="2 to 4 tailored, impact-focused bullet points grounded in master_resume.json"
    )


class TailoredExperienceSchema(BaseModel):
    id: str = Field(description="Exact experience id if present in master_resume.json, else empty string")
    company: str = Field(description="Exact company name from master_resume.json")
    role: str = Field(description="Exact job title from master_resume.json")
    bullets: list[str] = Field(
        description="Tailored top-level experience bullets if present in master_resume.json, else empty list"
    )
    projects: list[TailoredWorkProjectSchema] = Field(
        description="Selected and rewritten client/work projects inside this experience entry"
    )


class TailoredProjectSchema(BaseModel):
    id: str = Field(description="Exact project id if present in master_resume.json, else empty string")
    name: str = Field(description="Exact personal project name from master_resume.json")
    tech_stack: list[str] = Field(
        description="Technologies used in this project, strictly from master_resume.json"
    )
    bullets: list[str] = Field(
        description="1 to 2 tailored bullet points grounded in master_resume.json"
    )


class ATSAnalysis(BaseModel):
    match_score: int = Field(
        ge=0,
        le=100,
        description="Honest ATS keyword and requirement match score from 0 to 100",
    )
    matched_keywords: list[str] = Field(
        description="Key JD skills/concepts genuinely supported by master_resume.json"
    )
    missing_keywords: list[str] = Field(
        description="Important JD skills/requirements absent from master_resume.json"
    )
    tailoring_notes: list[str] = Field(
        description="2 to 4 concise notes explaining what was emphasized or reordered"
    )


class TailoredContentSchema(BaseModel):
    tailored_summary: str = Field(
        description="Concise 2-3 line summary (35-60 words) tailored to the JD without inventing facts"
    )
    skill_groups: list[SkillGroup] = Field(
        description="Reordered and prioritized skill categories matching the JD"
    )
    experiences: list[TailoredExperienceSchema] = Field(
        description="Selected and rewritten work experiences (and nested work projects) from master_resume.json"
    )
    projects: list[TailoredProjectSchema] = Field(
        description="Selected personal projects if present in master_resume.json; keep empty [] if personal_projects is empty",
    )
    ats_analysis: ATSAnalysis


SYSTEM_INSTRUCTION = """You are an expert technical resume editor specializing in ATS optimization and AI-training / RLHF engineering roles (such as Mercor, micro1, Outlier, Alignerr) as well as remote software engineering roles.

CRITICAL ANTI-HALLUCINATION RULES — VIOLATION IS STRICTLY FORBIDDEN:
1. NEVER invent, fabricate, or extrapolate companies, job titles, employment dates, locations, degrees, institutions, links, metrics/numbers, projects, or technologies/tools that do not appear in master_resume.json.
2. ONLY reframe, reorder, and sharpen existing experience, projects, metrics, and skills from master_resume.json to align with the Job Description's terminology and evaluation rubric.
3. Every skill in `skill_groups` and `tech_stack` MUST come from technologies already listed in master_resume.json. If a JD keyword is missing from master_resume.json, list it ONLY in `ats_analysis.missing_keywords` and NEVER insert it into the resume.
4. Preserve exact `company` and `role` for experiences, and exact `name` and `role` for any nested `projects` inside `experience` or top-level `personal_projects`. If `personal_projects` / `projects` at top level is empty `[]`, return `projects: []`.
5. Emphasize qualities valued by AI-training / RLHF and engineering rubrics when backed by the master resume: code quality, root-cause debugging, modular architecture, state management, API integration, edge-case handling, performance optimization, and maintainable code.
6. SINGLE-PAGE DISCIPLINE:
   - `tailored_summary`: 2 to 3 lines max (35-55 words).
   - `skill_groups`: 4 to 6 concise, prioritized categories ordered by JD relevance, with the most relevant skills listed first in each group.
   - `experiences`: include the candidate's relevant roles; if an experience contains nested `projects`, select and prioritize the most relevant 3 to 5 projects with 2 to 3 crisp bullets each so the full resume fits cleanly on 1 page.
7. `ats_analysis.match_score`: Provide an honest, calibrated 0-100 score based on actual skill, domain, and seniority overlap between master_resume.json and the JD."""

MAX_RETRIES = 3
BASE_RETRY_DELAY_SECONDS = 2.0
FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3-flash-preview")


def _is_rate_limit_error(exc: Exception) -> bool:
    """Detect HTTP 429 / RESOURCE_EXHAUSTED rate-limit errors from google-genai."""
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 429 or "RESOURCE_EXHAUSTED" in status:
            return True
    msg = str(exc).lower()
    return "429" in msg or "resource_exhausted" in msg or "rate limit" in msg or "quota" in msg


def _is_model_not_found_error(exc: Exception) -> bool:
    """Detect HTTP 404 NOT_FOUND when a model is deprecated or unavailable to the API key."""
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 404 or "NOT_FOUND" in status:
            return True
    msg = str(exc).lower()
    return "404" in msg and "not_found" in msg


def _is_transient_server_error(exc: Exception) -> bool:
    """Detect transient 5xx / 503 UNAVAILABLE spikes from Gemini API."""
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code in {500, 502, 503, 504} or "UNAVAILABLE" in status or "INTERNAL" in status:
            return True
    msg = str(exc).lower()
    return "503" in msg or "unavailable" in msg or "high demand" in msg


def _normalize_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _is_grounded_term(term: str, master_corpus: str, master_tokens: set[str]) -> bool:
    """Verify a skill/tech term is grounded in master_resume.json without dropping valid variants."""
    norm = _normalize_token(term)
    if not norm:
        return False
    if re.search(rf"(?:^|\s){re.escape(norm)}(?:$|\s)", master_corpus):
        return True
    words = [w for w in norm.split() if len(w) >= 2]
    if not words:
        return False
    for w in words:
        if w in master_tokens:
            continue
        if len(w) >= 3 and any(
            len(mt) >= 3 and (mt.startswith(w) or w.startswith(mt))
            for mt in master_tokens
        ):
            continue
        return False
    return True


def _normalize_basics(master_resume: dict[str, Any]) -> dict[str, Any]:
    """Support both `personal_info` (flat links) and `basics` (nested links)."""
    raw = master_resume.get("personal_info") or master_resume.get("basics") or {}
    nested_links = raw.get("links") if isinstance(raw.get("links"), dict) else {}
    links = {
        "github": (nested_links.get("github") or raw.get("github") or "").strip(),
        "linkedin": (nested_links.get("linkedin") or raw.get("linkedin") or "").strip(),
        "portfolio": (nested_links.get("portfolio") or raw.get("portfolio") or "").strip(),
    }
    return {
        "name": raw.get("name", ""),
        "title": raw.get("title", ""),
        "email": raw.get("email", ""),
        "phone": raw.get("phone", ""),
        "location": raw.get("location", ""),
        "links": links,
    }


def _format_skill_category(key: str) -> str:
    special = {"cms": "CMS", "tools": "Tools", "frontend": "Frontend", "backend": "Backend"}
    if key.lower() in special:
        return special[key.lower()]
    return key.replace("_", " ").title()


def _assemble_grounded_resume(
    master_resume: dict[str, Any],
    generated: TailoredContentSchema,
) -> dict[str, Any]:
    """Anchor all immutable facts (basics, dates, titles, companies, education) to master_resume.json."""
    master_corpus = _normalize_token(json.dumps(master_resume))
    master_tokens = set(master_corpus.split())

    master_exps = master_resume.get("experience", [])
    exp_by_id = {exp.get("id"): exp for exp in master_exps if exp.get("id")}
    exp_by_key = {
        (_normalize_token(exp.get("company", "")), _normalize_token(exp.get("role", ""))): exp
        for exp in master_exps
    }

    anchored_experiences: list[dict[str, Any]] = []
    seen_exp_keys: set[str] = set()
    for item in generated.experiences:
        master_match = (item.id and exp_by_id.get(item.id)) or exp_by_key.get(
            (_normalize_token(item.company), _normalize_token(item.role))
        )
        if not master_match:
            continue
        unique_key = master_match.get("id") or f"{master_match.get('company')}-{master_match.get('role')}"
        if unique_key in seen_exp_keys:
            continue
        seen_exp_keys.add(unique_key)

        master_work_projects = master_match.get("projects", [])
        work_proj_by_name = {_normalize_token(p.get("name", "")): p for p in master_work_projects}
        anchored_work_projects: list[dict[str, Any]] = []
        seen_wp: set[str] = set()

        for wp in item.projects:
            wp_match = work_proj_by_name.get(_normalize_token(wp.name))
            if not wp_match:
                continue
            wp_name = wp_match.get("name", "")
            if wp_name in seen_wp:
                continue
            seen_wp.add(wp_name)
            grounded_stack = [
                t.strip()
                for t in wp.tech_stack
                if _is_grounded_term(t, master_corpus, master_tokens)
            ]
            if not grounded_stack:
                grounded_stack = list(wp_match.get("tech_stack", []))
            wp_bullets = [b.strip() for b in wp.bullets if b.strip()][:4]
            if not wp_bullets:
                wp_bullets = list(wp_match.get("bullets", []))[:3]
            anchored_work_projects.append(
                {
                    "name": wp_name,
                    "role": wp_match.get("role", ""),
                    "tech_stack": grounded_stack,
                    "bullets": wp_bullets,
                }
            )

        # Fallback if master experience had nested projects but Gemini omitted them
        if master_work_projects and not anchored_work_projects:
            for wp_match in master_work_projects[:4]:
                anchored_work_projects.append(
                    {
                        "name": wp_match.get("name", ""),
                        "role": wp_match.get("role", ""),
                        "tech_stack": list(wp_match.get("tech_stack", [])),
                        "bullets": list(wp_match.get("bullets", []))[:3],
                    }
                )

        direct_bullets: list[str] = []
        if master_match.get("bullets"):
            direct_bullets = [b.strip() for b in item.bullets if b.strip()][:4]
            if not direct_bullets:
                direct_bullets = list(master_match.get("bullets", []))[:3]

        duration = master_match.get("duration") or " - ".join(
            part for part in (master_match.get("start_date", ""), master_match.get("end_date", "")) if part
        )

        anchored_experiences.append(
            {
                "id": master_match.get("id", ""),
                "company": master_match.get("company", ""),
                "role": master_match.get("role", ""),
                "location": master_match.get("location", ""),
                "duration": duration,
                "start_date": master_match.get("start_date", ""),
                "end_date": master_match.get("end_date", ""),
                "bullets": direct_bullets,
                "projects": anchored_work_projects,
            }
        )

    master_projs = master_resume.get("personal_projects")
    if master_projs is None:
        master_projs = master_resume.get("projects", [])

    proj_by_id = {proj.get("id"): proj for proj in master_projs if proj.get("id")}
    proj_by_name = {_normalize_token(proj.get("name", "")): proj for proj in master_projs}

    anchored_projects: list[dict[str, Any]] = []
    seen_proj_ids: set[str] = set()
    for item in generated.projects:
        master_match = (item.id and proj_by_id.get(item.id)) or proj_by_name.get(_normalize_token(item.name))
        if not master_match:
            continue
        unique_key = master_match.get("id") or master_match.get("name", "")
        if unique_key in seen_proj_ids:
            continue
        seen_proj_ids.add(unique_key)
        grounded_stack = [
            t.strip()
            for t in item.tech_stack
            if _is_grounded_term(t, master_corpus, master_tokens)
        ]
        if not grounded_stack:
            grounded_stack = list(master_match.get("tech_stack", []))
        bullets = [b.strip() for b in item.bullets if b.strip()][:2]
        if not bullets:
            bullets = list(master_match.get("bullets", []))[:2]
        anchored_projects.append(
            {
                "id": master_match.get("id", ""),
                "name": master_match.get("name", ""),
                "link": master_match.get("link", ""),
                "date": master_match.get("date", ""),
                "tech_stack": grounded_stack,
                "bullets": bullets,
            }
        )

    anchored_skills: list[dict[str, Any]] = []
    for group in generated.skill_groups:
        grounded_skills = [
            s.strip()
            for s in group.skills
            if _is_grounded_term(s, master_corpus, master_tokens)
        ]
        if grounded_skills:
            anchored_skills.append({"category": group.category.strip(), "skills": grounded_skills})

    if not anchored_skills:
        for cat, items in master_resume.get("skills", {}).items():
            anchored_skills.append({"category": _format_skill_category(cat), "skills": list(items)})

    return {
        "basics": _normalize_basics(master_resume),
        "summary": generated.tailored_summary.strip() or master_resume.get("summary", ""),
        "skill_groups": anchored_skills,
        "experiences": anchored_experiences,
        "projects": anchored_projects,
        "education": master_resume.get("education", []),
        "achievements": master_resume.get("achievements", []),
    }


async def generate_structured_json(
    system_instruction: str,
    prompt: str,
    schema_cls: type[BaseModel],
    temperature: float = 0.2,
) -> tuple[BaseModel, str]:
    """Call Gemini with structured JSON output, 404/503 fallback, and 429 exponential backoff."""
    load_dotenv(override=True)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_gemini_api_key_here":
        raise ConfigurationError(
            "GEMINI_API_KEY is not configured. Copy .env.example to .env and add your Gemini API key."
        )

    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    client = genai.Client(api_key=api_key)

    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        response_mime_type="application/json",
        response_schema=schema_cls,
        temperature=temperature,
    )

    last_error: Exception | None = None
    response = None
    candidate_models = [model_name] + [m for m in FALLBACK_MODELS if m != model_name]
    active_model = model_name

    for candidate in candidate_models:
        active_model = candidate
        switch_to_fallback = False

        for attempt in range(MAX_RETRIES + 1):
            try:
                response = await asyncio.to_thread(
                    client.models.generate_content,
                    model=candidate,
                    contents=prompt,
                    config=config,
                )
                break
            except Exception as exc:
                last_error = exc
                if _is_model_not_found_error(exc):
                    switch_to_fallback = True
                    break
                if _is_transient_server_error(exc):
                    if attempt == 0:
                        await asyncio.sleep(1.0)
                        continue
                    switch_to_fallback = True
                    break
                if _is_rate_limit_error(exc):
                    if attempt < MAX_RETRIES:
                        delay = BASE_RETRY_DELAY_SECONDS * (2**attempt) + random.uniform(0.1, 0.6)
                        await asyncio.sleep(delay)
                        continue
                    raise QuotaExceededError(
                        "Gemini API rate limit / quota exceeded (HTTP 429) after 3 retries. "
                        "Please wait a moment and try again, or check your Gemini API quota."
                    ) from exc
                raise TailoringError(f"Gemini API error: {exc}") from exc

        if response is not None:
            break
        if not switch_to_fallback:
            break

    if response is None or not getattr(response, "text", None):
        raise TailoringError(f"Empty response from Gemini API: {last_error}")

    try:
        parsed = schema_cls.model_validate_json(response.text)
    except Exception as exc:
        raise TailoringError(f"Gemini returned invalid structured JSON: {exc}") from exc

    return parsed, active_model


async def tailor_resume(
    master_resume: dict[str, Any],
    jd_text: str,
    company_name: str | None = None,
) -> dict[str, Any]:
    """Tailor a resume JSON against a job description with strict grounding."""
    target_label = company_name.strip() if company_name and company_name.strip() else "Target Role"
    prompt = (
        f"Target Company / Role Label: {target_label}\n\n"
        f"=== MASTER RESUME JSON (SINGLE SOURCE OF TRUTH) ===\n"
        f"{json.dumps(master_resume, indent=2)}\n\n"
        f"=== TARGET JOB DESCRIPTION ===\n"
        f"{jd_text.strip()}\n\n"
        "Generate the tailored resume JSON following all anti-hallucination and single-page constraints."
    )

    parsed, active_model = await generate_structured_json(
        system_instruction=SYSTEM_INSTRUCTION,
        prompt=prompt,
        schema_cls=TailoredContentSchema,
        temperature=0.2,
    )
    assert isinstance(parsed, TailoredContentSchema)

    grounded_resume = _assemble_grounded_resume(master_resume, parsed)
    return {
        "tailored_resume": grounded_resume,
        "ats_analysis": parsed.ats_analysis.model_dump(),
        "model_used": active_model,
    }
