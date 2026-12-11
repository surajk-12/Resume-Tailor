"""Resume file extraction and Gemini-assisted JSON structuring for uploaded resumes."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from pydantic import BaseModel, Field
from pypdf import PdfReader

from app.tailor import generate_structured_json

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".json"}
MAX_RESUME_FILE_BYTES = 5 * 1024 * 1024


class ResumeParseError(Exception):
    """Raised when an uploaded resume cannot be read or parsed."""


class ParsedPersonalInfo(BaseModel):
    name: str = Field(description="Candidate full name from resume")
    title: str = Field(description="Current headline or job title from resume, else empty string")
    location: str = Field(description="City/country/remote location from resume, else empty string")
    phone: str = Field(description="Phone number from resume, else empty string")
    email: str = Field(description="Email address from resume, else empty string")
    linkedin: str = Field(description="LinkedIn URL from resume, else empty string")
    github: str = Field(description="GitHub URL from resume, else empty string")
    portfolio: str = Field(description="Portfolio/website URL from resume, else empty string")


class ParsedSkillGroup(BaseModel):
    category: str = Field(description="Skill category name, e.g. Languages, Frontend, Backend, Tools")
    skills: list[str] = Field(description="Skills listed in this category verbatim from resume")


class ParsedWorkProject(BaseModel):
    name: str = Field(description="Client or sub-project name under a company if structured that way")
    role: str = Field(description="Sub-role on that project, else empty string")
    tech_stack: list[str] = Field(description="Technologies used in this project from resume")
    bullets: list[str] = Field(description="Verbatim or cleanly normalized bullets for this project")


class ParsedExperience(BaseModel):
    id: str = Field(description="Unique short slug id, e.g. exp-1")
    company: str = Field(description="Company name from resume")
    role: str = Field(description="Job title from resume")
    duration: str = Field(description="Employment dates exactly as shown in resume")
    location: str = Field(description="Job location, else empty string")
    bullets: list[str] = Field(description="Direct achievement/responsibility bullets for this role")
    projects: list[ParsedWorkProject] = Field(
        description="Nested client/work projects if the resume groups bullets by client project, else empty list"
    )


class ParsedPersonalProject(BaseModel):
    id: str = Field(description="Unique short slug id, e.g. proj-1")
    name: str = Field(description="Personal or academic project name")
    tech_stack: list[str] = Field(description="Technologies used in the project")
    link: str = Field(description="Project URL if present, else empty string")
    date: str = Field(description="Project date/year if present, else empty string")
    bullets: list[str] = Field(description="Project bullet points")


class ParsedEducation(BaseModel):
    institution: str = Field(description="School or university name")
    degree: str = Field(description="Degree or program name")
    duration: str = Field(description="Graduation year or study dates")
    score: str = Field(description="GPA or percentage if stated, else empty string")


class ParsedResumeSchema(BaseModel):
    personal_info: ParsedPersonalInfo
    summary: str = Field(description="Professional summary from resume, else empty string")
    skill_groups: list[ParsedSkillGroup]
    experience: list[ParsedExperience]
    personal_projects: list[ParsedPersonalProject]
    education: list[ParsedEducation]
    achievements: list[str] = Field(description="Notable achievements/awards/certifications if present")


PARSER_SYSTEM_INSTRUCTION = """You are a strict, zero-hallucination resume parser.
Convert the provided raw resume text (and any extracted hyperlinks) into structured JSON matching the schema.

STRICT RULES:
1. Extract ONLY facts, metrics, companies, job titles, dates, projects, skills, links, and degrees that explicitly appear in the resume text.
2. NEVER invent, guess, or embellish missing details. Use empty string "" or empty list [] for any field not present in the source resume.
3. Preserve exact company names, role titles, dates, URLs, emails, and technical skill names.
4. Put work/employment projects under `experience[].projects` only if the resume explicitly breaks a job down into sub-projects; otherwise put role bullets directly in `experience[].bullets` and leave `projects: []`.
5. Put standalone/personal/academic projects in `personal_projects`."""


def _extract_pdf_text_and_links(raw_bytes: bytes) -> str:
    """Extract text and hyperlink annotations from a PDF resume."""
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise ResumeParseError(f"Could not read PDF file: {exc}") from exc

    pages_text: list[str] = []
    links: list[str] = []
    for page in reader.pages:
        text = page.extract_text() or ""
        if text.strip():
            pages_text.append(text.strip())
        annots = page.get("/Annots") or []
        for annot in annots:
            try:
                obj = annot.get_object()
                action = obj.get("/A")
                if action and action.get("/URI"):
                    uri = str(action.get("/URI")).strip()
                    if uri and uri not in links:
                        links.append(uri)
            except Exception:
                continue

    combined = "\n\n".join(pages_text).strip()
    if links:
        combined += "\n\n[Extracted Hyperlinks]\n" + "\n".join(links)
    return combined


def _extract_docx_text(raw_bytes: bytes) -> str:
    """Extract paragraph text from a .docx file using Python's standard library."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except Exception as exc:
        raise ResumeParseError(f"Could not read DOCX file: {exc}") from exc

    root = ElementTree.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for p in root.iter():
        if p.tag.endswith("}p"):
            texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    return "\n".join(paragraphs)


def _normalize_uploaded_json(data: Any) -> dict[str, Any]:
    """Validate an uploaded .json resume and ensure expected keys exist."""
    if not isinstance(data, dict):
        raise ResumeParseError("Uploaded JSON file must contain a JSON object.")
    has_identity = bool(data.get("personal_info") or data.get("basics"))
    has_body = bool(data.get("experience") or data.get("skills") or data.get("summary"))
    if not (has_identity or has_body):
        raise ResumeParseError(
            "Uploaded JSON does not look like a resume (expected personal_info/basics, skills, or experience)."
        )
    return data


def _schema_to_master_dict(parsed: ParsedResumeSchema) -> dict[str, Any]:
    """Convert ParsedResumeSchema into the standard master_resume.json shape."""
    skills_dict = {
        group.category.strip(): [s.strip() for s in group.skills if s.strip()]
        for group in parsed.skill_groups
        if group.category.strip() and group.skills
    }

    experiences: list[dict[str, Any]] = []
    for idx, exp in enumerate(parsed.experience, start=1):
        exp_dict = exp.model_dump()
        if not exp_dict.get("id"):
            exp_dict["id"] = f"exp-{idx}"
        experiences.append(exp_dict)

    personal_projects: list[dict[str, Any]] = []
    for idx, proj in enumerate(parsed.personal_projects, start=1):
        proj_dict = proj.model_dump()
        if not proj_dict.get("id"):
            proj_dict["id"] = f"proj-{idx}"
        personal_projects.append(proj_dict)

    return {
        "personal_info": parsed.personal_info.model_dump(),
        "summary": parsed.summary.strip(),
        "skills": skills_dict,
        "experience": experiences,
        "personal_projects": personal_projects,
        "education": [edu.model_dump() for edu in parsed.education],
        "achievements": [a.strip() for a in parsed.achievements if a.strip()],
    }


async def parse_uploaded_resume(filename: str, raw_bytes: bytes) -> tuple[dict[str, Any], str]:
    """Parse an uploaded resume (.pdf, .docx, .txt, .md, .json) into structured resume JSON.

    Returns (structured_resume_dict, parse_method).
    """
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ResumeParseError(
            "Unsupported file type. Upload a .pdf, .docx, .txt, .md, or .json resume."
        )

    if not raw_bytes:
        raise ResumeParseError("Uploaded file is empty.")

    if len(raw_bytes) > MAX_RESUME_FILE_BYTES:
        raise ResumeParseError("Uploaded file exceeds the 5 MB size limit.")

    if ext == ".json":
        try:
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise ResumeParseError(f"Invalid JSON resume file: {exc}") from exc
        return _normalize_uploaded_json(decoded), "direct-json"

    if ext == ".pdf":
        extracted_text = _extract_pdf_text_and_links(raw_bytes)
    elif ext == ".docx":
        extracted_text = _extract_docx_text(raw_bytes)
    else:
        try:
            extracted_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            extracted_text = raw_bytes.decode("latin-1", errors="ignore")

    extracted_text = re.sub(r"\n{3,}", "\n\n", extracted_text).strip()
    if len(extracted_text) < 80:
        raise ResumeParseError(
            "Could not extract enough readable text from the uploaded resume "
            "(if it is a scanned image PDF, export a text-based PDF or upload .docx/.txt/.json)."
        )

    prompt = (
        "Parse the following resume into the structured JSON schema without inventing any missing facts.\n\n"
        f"=== UPLOADED RESUME ({filename}) ===\n"
        f"{extracted_text[:25000]}"
    )

    parsed, model_used = await generate_structured_json(
        system_instruction=PARSER_SYSTEM_INSTRUCTION,
        prompt=prompt,
        schema_cls=ParsedResumeSchema,
        temperature=0.0,
    )
    assert isinstance(parsed, ParsedResumeSchema)
    return _schema_to_master_dict(parsed), model_used
