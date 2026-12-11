"""Jinja2 HTML rendering and Playwright headless Chromium PDF generation."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"
OUTPUT_DIR = BASE_DIR / "output"

_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)


class PDFGenerationError(Exception):
    """Raised when HTML rendering or Playwright PDF export fails."""


def _sanitize_company_slug(company_name: str | None) -> str:
    """Create a filesystem-safe company slug for Resume_<Company>_<Date>.pdf."""
    if not company_name or not company_name.strip():
        return "General"
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", company_name.strip()).strip("_")
    return cleaned[:48] or "General"


def _next_output_path(company_name: str | None) -> Path:
    """Build output/Resume_<Company>_<Date>.pdf without clobbering existing files."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    slug = _sanitize_company_slug(company_name)
    date_str = datetime.now().strftime("%Y-%m-%d")
    base_name = f"Resume_{slug}_{date_str}"
    candidate = OUTPUT_DIR / f"{base_name}.pdf"
    counter = 2
    while candidate.exists():
        candidate = OUTPUT_DIR / f"{base_name}_{counter}.pdf"
        counter += 1
    return candidate


def _render_pdf_sync(html_content: str, output_path: Path) -> None:
    """Render HTML into a crisp single-page ATS PDF using Playwright Chromium."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            # Match US Letter printable width: (8.5 - 2 * 0.48) * 96dpi ≈ 724px
            page = browser.new_page(viewport={"width": 724, "height": 100})
            page.set_content(html_content, wait_until="load")
            page.emulate_media(media="print")

            # US Letter printable height: (11 - 2 * 0.45) * 96dpi ≈ 969px
            printable_max_px = 955
            body_height = page.evaluate("() => document.body.scrollHeight")

            for scale_step in (1, 2, 3):
                if body_height <= printable_max_px:
                    break
                page.evaluate(
                    "(step) => document.body.setAttribute('data-density', String(step))",
                    scale_step,
                )
                body_height = page.evaluate("() => document.body.scrollHeight")

            pdf_scale = 1.0
            if body_height > printable_max_px:
                pdf_scale = max(0.80, round(printable_max_px / body_height, 3))

            page.pdf(
                path=str(output_path),
                format="Letter",
                scale=pdf_scale,
                print_background=True,
                margin={
                    "top": "0.45in",
                    "bottom": "0.45in",
                    "left": "0.48in",
                    "right": "0.48in",
                },
            )
        finally:
            browser.close()


async def generate_resume_pdf(
    tailored_resume: dict[str, Any],
    company_name: str | None = None,
) -> Path:
    """Render templates/resume_ats.html and save PDF to output/Resume_<Company>_<Date>.pdf."""
    try:
        template = _jinja_env.get_template("resume_ats.html")
        html_content = template.render(resume=tailored_resume)
    except Exception as exc:
        raise PDFGenerationError(f"Failed to render ATS HTML template: {exc}") from exc

    output_path = _next_output_path(company_name)
    try:
        await asyncio.to_thread(_render_pdf_sync, html_content, output_path)
    except Exception as exc:
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        raise PDFGenerationError(
            f"Playwright PDF generation failed: {exc}. "
            "Make sure Chromium is installed via 'playwright install chromium'."
        ) from exc

    return output_path
