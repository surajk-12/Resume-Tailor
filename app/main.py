"""FastAPI application entrypoint for One-Click Resume Tailor."""

from __future__ import annotations

import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.pdf_generator import OUTPUT_DIR, PDFGenerationError, generate_resume_pdf
from app.resume_parser import ResumeParseError, parse_uploaded_resume
from app.scraper import InvalidURLError, ScrapeBlockedError, scrape_job_description
from app.tailor import (
    ConfigurationError,
    QuotaExceededError,
    TailoringError,
    tailor_resume,
)

# Playwright subprocesses on Windows require ProactorEventLoop.
if sys.platform.startswith("win"):
    import asyncio

    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_FILE = BASE_DIR / "data" / "master_resume.json"
UPLOADED_DIR = BASE_DIR / "data" / "uploaded_resumes"
STATIC_DIR = BASE_DIR / "static"
HISTORY_FILE = OUTPUT_DIR / "history.json"
MAX_HISTORY_ITEMS = 50

app = FastAPI(
    title="One-Click Resume Tailor",
    description="Tailor a master resume JSON for AI-training / RLHF and remote tech roles using Gemini + Playwright.",
    version="1.0.0",
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class TailorRequest(BaseModel):
    jd_url: str | None = None
    jd_text: str | None = None
    company_name: str | None = None
    resume_id: str | None = None


def _load_master_resume() -> dict[str, Any]:
    if not DATA_FILE.exists():
        raise HTTPException(
            status_code=500,
            detail="data/master_resume.json was not found. Create it before tailoring.",
        )
    try:
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"data/master_resume.json contains invalid JSON: {exc}",
        ) from exc


def _resolve_resume_source(resume_id: str | None) -> tuple[dict[str, Any], str]:
    """Load either an uploaded resume by ID or the default master_resume.json."""
    if not resume_id or not resume_id.strip():
        return _load_master_resume(), "data/master_resume.json"

    cleaned_id = resume_id.strip()
    if not re.fullmatch(r"[a-f0-9]{12}", cleaned_id):
        raise HTTPException(status_code=400, detail="Invalid uploaded resume ID.")

    target = UPLOADED_DIR / f"{cleaned_id}.json"
    if not target.is_file():
        raise HTTPException(
            status_code=404,
            detail="Uploaded resume not found. Please re-upload your resume or switch back to master_resume.json.",
        )

    try:
        stored = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"Uploaded resume data is corrupted: {exc}") from exc

    return stored["resume"], str(stored.get("filename") or "Uploaded Resume")


def _load_history() -> list[dict[str, Any]]:
    """Load tailored resume history from output/history.json and include any untracked PDFs."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stored: list[dict[str, Any]] = []
    if HISTORY_FILE.exists():
        try:
            raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                stored = [item for item in raw if isinstance(item, dict)]
        except json.JSONDecodeError:
            stored = []

    valid_items: list[dict[str, Any]] = []
    tracked_filenames: set[str] = set()
    for item in stored:
        filename = str(item.get("pdf_filename") or "")
        if not filename or not (OUTPUT_DIR / filename).is_file():
            continue
        item.setdefault("view_url", f"/api/download/{filename}?inline=true")
        item.setdefault("has_preview", bool(item.get("tailored_resume")))
        valid_items.append(item)
        tracked_filenames.add(filename)

    # Also surface any pre-existing PDFs in output/ created before history tracking
    pdf_files = sorted(
        OUTPUT_DIR.glob("*.pdf"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for pdf_path in pdf_files:
        if pdf_path.name in tracked_filenames:
            continue
        mtime_iso = datetime.fromtimestamp(pdf_path.stat().st_mtime, tz=timezone.utc).isoformat()
        label = pdf_path.stem.removeprefix("Resume_").replace("_", " ").strip() or pdf_path.stem
        valid_items.append(
            {
                "company_name": label,
                "created_at": mtime_iso,
                "has_preview": False,
                "match_score": None,
                "pdf_filename": pdf_path.name,
                "pdf_relative_path": f"output/{pdf_path.name}",
                "download_url": f"/api/download/{pdf_path.name}",
                "view_url": f"/api/download/{pdf_path.name}?inline=true",
            }
        )

    return valid_items[:MAX_HISTORY_ITEMS]


def _append_history(entry: dict[str, Any]) -> None:
    """Prepend a newly tailored resume entry to output/history.json."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    existing: list[dict[str, Any]] = []
    if HISTORY_FILE.exists():
        try:
            raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                existing = [
                    item
                    for item in raw
                    if isinstance(item, dict)
                    and item.get("pdf_filename") != entry.get("pdf_filename")
                    and (OUTPUT_DIR / str(item.get("pdf_filename") or "")).is_file()
                ]
        except json.JSONDecodeError:
            existing = []

    updated = [entry] + existing
    HISTORY_FILE.write_text(
        json.dumps(updated[:MAX_HISTORY_ITEMS], indent=2),
        encoding="utf-8",
    )


@app.get("/", include_in_schema=False)
async def serve_dashboard() -> FileResponse:
    """Serve the dark-mode single-page dashboard."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/master-resume")
async def get_master_resume(resume_id: str | None = None) -> dict[str, Any]:
    """Return the active source resume JSON (uploaded resume if resume_id given, else master_resume.json)."""
    resume_data, _ = _resolve_resume_source(resume_id)
    return resume_data


@app.post("/api/upload-resume")
async def upload_resume(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload and parse a user's resume (.pdf, .docx, .txt, .md, .json) for tailoring."""
    filename = Path(file.filename or "resume.pdf").name
    raw_bytes = await file.read()

    try:
        parsed_resume, parse_method = await parse_uploaded_resume(filename, raw_bytes)
    except ResumeParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except QuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except TailoringError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    UPLOADED_DIR.mkdir(parents=True, exist_ok=True)
    resume_id = uuid.uuid4().hex[:12]
    record = {
        "resume_id": resume_id,
        "filename": filename,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "parse_method": parse_method,
        "resume": parsed_resume,
    }
    (UPLOADED_DIR / f"{resume_id}.json").write_text(
        json.dumps(record, indent=2),
        encoding="utf-8",
    )

    info = parsed_resume.get("personal_info") or parsed_resume.get("basics") or {}
    return {
        "resume_id": resume_id,
        "filename": filename,
        "candidate_name": info.get("name") or "Candidate",
        "parse_method": parse_method,
        "resume": parsed_resume,
    }


def _resolve_output_pdf(filename: str) -> Path:
    """Validate a PDF filename and return its resolved path strictly inside OUTPUT_DIR."""
    if (
        not filename.endswith(".pdf")
        or "/" in filename
        or "\\" in filename
        or ".." in filename
    ):
        raise HTTPException(status_code=400, detail="Invalid PDF filename.")

    resolved_output = OUTPUT_DIR.resolve()
    target_file = (resolved_output / filename).resolve()
    if not str(target_file).startswith(str(resolved_output)):
        raise HTTPException(status_code=400, detail="Invalid PDF filename.")
    return target_file


@app.get("/api/history")
async def get_tailor_history() -> dict[str, Any]:
    """Return the stack of previously tailored resumes (newest first)."""
    return {"items": _load_history()}


@app.delete("/api/history/{filename}")
async def delete_tailor_history_item(filename: str) -> dict[str, Any]:
    """Delete a generated PDF and remove its entry from the tailored history stack."""
    target_file = _resolve_output_pdf(filename)
    file_existed = target_file.is_file()
    if file_existed:
        target_file.unlink()

    removed_from_history = False
    if HISTORY_FILE.exists():
        try:
            raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                filtered = [
                    item
                    for item in raw
                    if isinstance(item, dict) and item.get("pdf_filename") != filename
                ]
                removed_from_history = len(filtered) != len(raw)
                if removed_from_history:
                    HISTORY_FILE.write_text(
                        json.dumps(filtered[:MAX_HISTORY_ITEMS], indent=2),
                        encoding="utf-8",
                    )
        except json.JSONDecodeError:
            pass

    if not file_existed and not removed_from_history:
        raise HTTPException(status_code=404, detail="Requested resume was not found.")

    return {"deleted": filename, "items": _load_history()}


@app.post("/api/tailor")
async def tailor_and_export(payload: TailorRequest) -> dict[str, Any]:
    """Scrape JD (if URL provided), tailor resume with Gemini, and generate 1-page ATS PDF."""
    raw_text = (payload.jd_text or "").strip()
    raw_url = (payload.jd_url or "").strip()

    if not raw_text and not raw_url:
        raise HTTPException(
            status_code=400,
            detail="Provide either a Job Description URL or paste the raw Job Description text.",
        )

    jd_source = "text"
    jd_content = raw_text

    if not jd_content and raw_url:
        jd_source = "url"
        try:
            jd_content = await scrape_job_description(raw_url)
        except InvalidURLError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ScrapeBlockedError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    if len(jd_content) < 40:
        raise HTTPException(
            status_code=400,
            detail="Job Description text is too short. Please paste the full role description.",
        )

    source_resume, resume_source_label = _resolve_resume_source(payload.resume_id)

    try:
        tailor_result = await tailor_resume(
            master_resume=source_resume,
            jd_text=jd_content,
            company_name=payload.company_name,
        )
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except QuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except TailoringError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        pdf_path = await generate_resume_pdf(
            tailored_resume=tailor_result["tailored_resume"],
            company_name=payload.company_name,
        )
    except PDFGenerationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    ats = tailor_result["ats_analysis"]
    result_payload: dict[str, Any] = {
        "company_name": (payload.company_name or "").strip() or "General",
        "resume_source": resume_source_label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "has_preview": True,
        "match_score": ats["match_score"],
        "matched_keywords": ats["matched_keywords"],
        "missing_keywords": ats["missing_keywords"],
        "tailoring_notes": ats["tailoring_notes"],
        "tailored_resume": tailor_result["tailored_resume"],
        "pdf_filename": pdf_path.name,
        "pdf_relative_path": f"output/{pdf_path.name}",
        "download_url": f"/api/download/{pdf_path.name}",
        "view_url": f"/api/download/{pdf_path.name}?inline=true",
        "jd_source": jd_source,
        "jd_word_count": len(jd_content.split()),
        "model_used": tailor_result["model_used"],
    }
    _append_history(result_payload)
    return result_payload


@app.get("/api/download/{filename}")
async def download_pdf(filename: str, inline: bool = False) -> FileResponse:
    """Download or view a generated PDF safely from the output directory."""
    target_file = _resolve_output_pdf(filename)
    if not target_file.is_file():
        raise HTTPException(status_code=404, detail="Requested PDF file not found.")

    disposition = f'inline; filename="{filename}"' if inline else f'attachment; filename="{filename}"'
    return FileResponse(
        path=target_file,
        media_type="application/pdf",
        headers={"Content-Disposition": disposition},
    )
