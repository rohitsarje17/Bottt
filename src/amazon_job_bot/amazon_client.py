from __future__ import annotations

from datetime import datetime
from html import unescape
import re
from urllib.parse import parse_qsl, urlparse

import requests

from .models import BlockedJobInfo, Job, SearchTarget

AMAZON_SEARCH_JSON_URLS = (
    "https://www.amazon.jobs/en/search.json",
    "https://amazon.jobs/en/search.json",
)


def parse_search_target(search_url: str, result_limit: int) -> SearchTarget:
    parsed = urlparse(search_url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))

    params["sort"] = params.get("sort", "recent")
    params["offset"] = params.get("offset", "0")
    params["result_limit"] = str(result_limit)

    base_query = params.get("base_query", "").strip()
    loc_query = params.get("loc_query", "").strip()
    label_parts = [part for part in [base_query, loc_query] if part]
    name = " | ".join(label_parts) if label_parts else "Amazon Search"

    return SearchTarget(source="amazon", name=name, source_url=search_url, params=params)


def parse_amazon_posted_date(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = " ".join(value.split())
    try:
        return datetime.strptime(normalized, "%B %d, %Y")
    except ValueError:
        return None


def _job_id_from_payload(job_data: dict) -> str | None:
    for key in ("id_icims", "id"):
        value = job_data.get(key)
        if value:
            return str(value)
    return None


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return unescape(value).strip()


def parse_updated_age_minutes(value: str | None) -> int | None:
    if not value:
        return None

    normalized = value.strip().lower()
    normalized = normalized.replace("about ", "")
    normalized = normalized.replace("approximately ", "")

    match = re.search(r"(\d+)", normalized)
    if not match:
        return None

    amount = int(match.group(1))
    if "minute" in normalized:
        return amount
    if "hour" in normalized:
        return amount * 60
    if "day" in normalized:
        return amount * 24 * 60
    if "week" in normalized:
        return amount * 7 * 24 * 60
    return None


def _strip_html_tags(value: str) -> str:
    return re.sub(r"<[^>]+>", " ", value)


def _extract_year_requirements(text: str) -> list[int]:
    lowered = text.lower()
    years: list[int] = []

    plus_matches = re.findall(r"\b(\d{1,2})\s*\+\s*years?\b", lowered)
    years.extend(int(match) for match in plus_matches)

    minimum_matches = re.findall(r"\bminimum(?:\s+of)?\s+(\d{1,2})\s+years?\b", lowered)
    years.extend(int(match) for match in minimum_matches)

    plain_matches = re.findall(r"\b(\d{1,2})\s+years?\s+of\b", lowered)
    years.extend(int(match) for match in plain_matches)

    return years


def is_job_allowed_by_experience_blocklist(
    basic_qualifications: str | None,
    preferred_qualifications: str | None,
    blocked_years: set[int],
) -> bool:
    combined = " ".join(
        [
            _strip_html_tags(basic_qualifications or ""),
            _strip_html_tags(preferred_qualifications or ""),
        ]
    )

    if not blocked_years:
        return True

    lowered = combined.lower()
    for year in blocked_years:
        patterns = [
            rf"\b{year}\s*\+\s*years?\b",
            rf"\bminimum(?:\s+of)?\s+{year}\s+years?\b",
            rf"\b{year}\s+years?\s+of\b",
        ]
        if any(re.search(pattern, lowered) for pattern in patterns):
            return False

    return True


def extract_min_required_experience_years(
    basic_qualifications: str | None,
    preferred_qualifications: str | None,
) -> int | None:
    combined = " ".join(
        [
            _strip_html_tags(basic_qualifications or ""),
            _strip_html_tags(preferred_qualifications or ""),
        ]
    )
    required_years = _extract_year_requirements(combined)
    if not required_years:
        return None
    return min(required_years)


def _extract_blocked_year_hits(
    basic_qualifications: str | None,
    preferred_qualifications: str | None,
    blocked_years: set[int],
) -> list[int]:
    combined = " ".join(
        [
            _strip_html_tags(basic_qualifications or ""),
            _strip_html_tags(preferred_qualifications or ""),
        ]
    ).lower()
    hits: list[int] = []
    for year in blocked_years:
        patterns = [
            rf"\b{year}\s*\+\s*years?\b",
            rf"\bminimum(?:\s+of)?\s+{year}\s+years?\b",
            rf"\b{year}\s+years?\s+of\b",
        ]
        if any(re.search(pattern, combined) for pattern in patterns):
            hits.append(year)
    return sorted(set(hits))


def fetch_jobs_for_target(
    session: requests.Session,
    target: SearchTarget,
    blocked_experience_years: set[int] | None = None,
) -> tuple[list[Job], list[BlockedJobInfo]]:
    last_error: Exception | None = None
    payload: dict | None = None

    for url in AMAZON_SEARCH_JSON_URLS:
        try:
            response = session.get(url, params=target.params, timeout=30)
            response.raise_for_status()
            payload = response.json()
            break
        except requests.exceptions.RequestException as error:
            last_error = error
            continue

    if payload is None:
        if last_error is not None:
            raise last_error
        raise RuntimeError("Failed to fetch Amazon jobs payload")

    jobs_payload = payload.get("jobs", [])

    jobs: list[Job] = []
    blocked_jobs: list[BlockedJobInfo] = []
    blocked_years = blocked_experience_years or set()
    for item in jobs_payload:
        job_id = _job_id_from_payload(item)
        if not job_id:
            continue

        basic_qualifications = item.get("basic_qualifications")
        preferred_qualifications = item.get("preferred_qualifications")
        min_required_experience_years = extract_min_required_experience_years(
            basic_qualifications,
            preferred_qualifications,
        )
        is_allowed = is_job_allowed_by_experience_blocklist(
            basic_qualifications,
            preferred_qualifications,
            blocked_years=blocked_years,
        )
        if not is_allowed:
            blocked_hits = _extract_blocked_year_hits(
                basic_qualifications,
                preferred_qualifications,
                blocked_years=blocked_years,
            )
            blocked_min = min(blocked_hits) if blocked_hits else min_required_experience_years
            blocked_jobs.append(
                BlockedJobInfo(
                    company_name="Amazon",
                    job_id=job_id,
                    title=_normalize_text(item.get("title")) or "Untitled",
                    min_required_experience_years=blocked_min,
                    matched_search=target.name,
                )
            )
            continue

        title = _normalize_text(item.get("title")) or "Untitled"
        location = _normalize_text(item.get("normalized_location") or item.get("location")) or "Unknown"
        posted_date_raw = _normalize_text(item.get("posted_date"))
        posted_date = parse_amazon_posted_date(posted_date_raw)
        updated_time_raw = _normalize_text(item.get("updated_time"))
        updated_age_minutes = parse_updated_age_minutes(updated_time_raw)

        job_path = _normalize_text(item.get("job_path"))
        if job_path.startswith("http"):
            job_url = job_path
        else:
            job_url = f"https://www.amazon.jobs{job_path}" if job_path else "https://www.amazon.jobs/en/"

        company_name = _normalize_text(item.get("company_name")) or "Amazon"
        description_short = _normalize_text(item.get("description_short"))

        jobs.append(
            Job(
                job_id=job_id,
                title=title,
                location=location,
                posted_date_raw=posted_date_raw,
                posted_date=posted_date,
                job_url=job_url,
                company_name=company_name,
                description_short=description_short,
                updated_time_raw=updated_time_raw,
                updated_age_minutes=updated_age_minutes,
                min_required_experience_years=min_required_experience_years,
                matched_searches=(target.name,),
            )
        )

    return jobs, blocked_jobs
