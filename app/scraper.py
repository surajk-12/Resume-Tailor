"""Job description URL scraper and text cleaner."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup


class ScrapeBlockedError(Exception):
    """Raised when a target website blocks scraping or requires JS/login."""


class InvalidURLError(Exception):
    """Raised when the provided URL is malformed or disallowed."""


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
}

BLOCKED_STATUS_CODES = {401, 403, 406, 429, 451, 503}

BOT_WALL_MARKERS = (
    "attention required! | cloudflare",
    "cf-browser-verification",
    "verify you are human",
    "just a moment...",
    "access denied",
    "enable javascript and cookies",
    "please enable javascript",
    "captcha",
    "sign in to view",
    "join linkedin",
    "authwall",
)

NOISE_TAGS = (
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "canvas",
    "header",
    "footer",
    "nav",
    "aside",
    "form",
    "button",
)

PREFERRED_JD_SELECTORS = (
    "[data-testid*='job-description']",
    "[data-testid*='description']",
    ".job-description",
    "#job-description",
    ".description__text",
    "[class*='jobDescription']",
    "[class*='job-description']",
    "main",
    "article",
    "[role='main']",
)


def _validate_public_url(url: str) -> str:
    """Validate that the URL is a well-formed public HTTP/HTTPS URL."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise InvalidURLError("Please enter a valid http:// or https:// job posting URL.")

    hostname = (parsed.hostname or "").lower()
    if not hostname or hostname in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        raise InvalidURLError("Local or loopback URLs are not allowed.")

    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise InvalidURLError("Private or internal network URLs are not allowed.")
    except ValueError:
        # Hostname is a domain name, not an IP literal.
        pass

    return cleaned


def _clean_extracted_text(raw_text: str) -> str:
    """Normalize whitespace while preserving readable line breaks."""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw_text.splitlines()]
    non_empty = [line for line in lines if line]
    cleaned = "\n".join(non_empty)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned[:20000].strip()


async def scrape_job_description(url: str) -> str:
    """Fetch a job posting URL and extract clean job description text.

    Raises ScrapeBlockedError with a clear user prompt if the site blocks bots,
    requires authentication, or renders exclusively via client-side JavaScript.
    """
    validated_url = _validate_public_url(url)

    try:
        async with httpx.AsyncClient(
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
            timeout=15.0,
        ) as client:
            response = await client.get(validated_url)
    except httpx.TimeoutException as exc:
        raise ScrapeBlockedError(
            "Timed out waiting for the job page to respond. Please copy and paste the JD text directly."
        ) from exc
    except httpx.RequestError as exc:
        raise ScrapeBlockedError(
            f"Could not reach that URL ({exc.__class__.__name__}). Please paste the raw JD text instead."
        ) from exc

    if response.status_code in BLOCKED_STATUS_CODES:
        raise ScrapeBlockedError(
            f"This site blocked automated scraping (HTTP {response.status_code}). "
            "Please copy and paste the Job Description text directly."
        )

    if response.status_code >= 400:
        raise ScrapeBlockedError(
            f"Unable to load the job page (HTTP {response.status_code}). "
            "Please paste the Job Description text directly."
        )

    content_type = response.headers.get("content-type", "").lower()
    if "html" not in content_type and "text" not in content_type:
        raise ScrapeBlockedError(
            "The URL did not return a readable web page. Please paste the Job Description text directly."
        )

    html = response.text
    lower_html = html.lower()

    soup = BeautifulSoup(html, "html.parser")
    for tag_name in NOISE_TAGS:
        for tag in soup.find_all(tag_name):
            tag.decompose()

    target_node = None
    for selector in PREFERRED_JD_SELECTORS:
        candidate = soup.select_one(selector)
        if candidate and len(candidate.get_text(" ", strip=True)) >= 200:
            target_node = candidate
            break

    if target_node is None:
        target_node = soup.body or soup

    cleaned_text = _clean_extracted_text(target_node.get_text(separator="\n"))
    lower_text = cleaned_text.lower()

    if any(marker in lower_html or marker in lower_text for marker in BOT_WALL_MARKERS) and len(cleaned_text) < 1200:
        raise ScrapeBlockedError(
            "This site uses anti-bot protection or requires login to view the posting. "
            "Please copy and paste the Job Description text directly."
        )

    if len(cleaned_text) < 150:
        raise ScrapeBlockedError(
            "No readable job description text was found (the page likely requires JavaScript or login). "
            "Please copy and paste the Job Description text directly."
        )

    return cleaned_text
