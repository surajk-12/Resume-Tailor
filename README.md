# One-Click Resume Tailor

A local, zero-hallucination web application that tailors a developer's single-source-of-truth resume (`data/master_resume.json`) for AI-training / RLHF platforms (**Mercor, micro1, Outlier, Alignerr**) and remote engineering roles, then exports a crisp, single-page, ATS-friendly PDF via **Jinja2 + Playwright**.

---

## Features

- **Single Source of Truth (`data/master_resume.json`)**: All contact info, companies, roles, employment dates, degrees, and skills are grounded strictly in your master JSON.
- **Strict Anti-Hallucination Enforcement**:
  - Gemini structured JSON output (`response_mime_type="application/json"` + Pydantic schema).
  - System-level guardrails forbidding fabricated companies, job titles, dates, metrics, or unowned skills.
  - Server-side anchoring that restores exact immutable metadata from `master_resume.json` and filters out any ungrounded technologies.
- **URL Scraping + Clean Fallback**: Fetches and cleans job posting text using `httpx` + `BeautifulSoup`, and surfaces a clear prompt to paste the raw JD text if a site blocks automated scraping.
- **Resilient Rate-Limit Handling**: Exponential backoff retry logic (up to 3 retries) for HTTP 429 Gemini API quota errors, paired with a clear UI toast notification.
- **Single-Page ATS PDF Engine**: Renders `templates/resume_ats.html` (single-column, clickable links, 0.45in margins) through headless Chromium (`page.pdf()`) and auto-saves to `output/Resume_<Company>_<Date>.pdf`.

---

## Project Structure

```text
ResumeTailor/
├── app/
│   ├── __init__.py
│   ├── main.py            # FastAPI routes (/, /api/tailor, /api/download/{filename}, /api/master-resume)
│   ├── scraper.py         # JD URL fetcher & HTML text cleaner
│   ├── tailor.py          # Gemini SDK integration, Pydantic schemas, anti-hallucination & 429 retry logic
│   └── pdf_generator.py   # Jinja2 rendering + Playwright Chromium single-page PDF generation
├── data/
│   └── master_resume.json # Single source-of-truth resume JSON (edit with your own details)
├── output/                # Auto-generated PDFs (Resume_<Company>_<Date>.pdf)
├── static/
│   ├── index.html         # Dark-mode dashboard UI
│   ├── styles.css         # Minimalist dark styling with purple gradient accents
│   └── app.js             # Frontend API integration, preview renderer, and toast alerts
├── templates/
│   └── resume_ats.html    # Single-column ATS-friendly HTML/CSS resume template
├── .env.example
├── requirements.txt
└── README.md
```

---

## Setup & Run

### 1. Create and activate a virtual environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install Python dependencies & Playwright Chromium

```bash
pip install -r requirements.txt
playwright install chromium
```

### 3. Configure environment variables

Copy `.env.example` to `.env` and add your Gemini API key:

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

Edit `.env`:
```env
GEMINI_API_KEY=your_actual_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash
```

### 4. Customize your Master Resume

Replace the sample data in `data/master_resume.json` with your own experience, projects, skills, links, and education.

### 5. Start the application

```bash
uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000** in your browser.
