from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _parse_search_urls(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [line.strip() for line in raw.splitlines() if line.strip()]


def _parse_search_urls_from_env(prefix: str) -> tuple[str, ...]:
    urls: list[str] = []

    inline = _parse_search_urls(os.getenv(f"{prefix}_SEARCH_URLS"))
    urls.extend(inline)

    numbered_keys = sorted(
        [key for key in os.environ.keys() if key.startswith(f"{prefix}_SEARCH_URL_")],
        key=lambda key: int(key.rsplit("_", 1)[-1]) if key.rsplit("_", 1)[-1].isdigit() else 10**9,
    )
    for key in numbered_keys:
        value = os.getenv(key, "").strip()
        if value:
            urls.append(value)

    deduped: list[str] = []
    seen: set[str] = set()
    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        deduped.append(url)
    return tuple(deduped)


def _parse_int_csv(value: str | None) -> tuple[int, ...]:
    if not value:
        return tuple()
    output: list[int] = []
    for part in value.split(","):
        chunk = part.strip()
        if not chunk:
            continue
        output.append(int(chunk))
    return tuple(sorted(set(output)))


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    telegram_chat_id: str
    timezone: str
    check_interval_minutes: int
    daily_summary_hour: int
    daily_summary_minute: int
    daily_summary_jobs_per_search: int
    blocked_experience_years: tuple[int, ...]
    amazon_result_limit: int
    microsoft_result_limit: int
    state_file: Path
    initial_bootstrap_silent: bool
    clear_state_on_start: bool
    amazon_search_urls: tuple[str, ...]
    microsoft_search_urls: tuple[str, ...]


def load_settings() -> Settings:
    load_dotenv()

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    timezone = os.getenv("TIMEZONE", "Asia/Kolkata").strip()
    interval_minutes = int(os.getenv("CHECK_INTERVAL_MINUTES", "15"))
    daily_hour = int(os.getenv("DAILY_SUMMARY_HOUR", "20"))
    daily_minute = int(os.getenv("DAILY_SUMMARY_MINUTE", "0"))
    daily_summary_jobs_per_search = int(os.getenv("DAILY_SUMMARY_JOBS_PER_SEARCH", "5"))
    blocked_experience_years = _parse_int_csv(os.getenv("BLOCKED_EXPERIENCE_YEARS", "2,3,4,5,6,7,8,9,10"))

    legacy_max_experience = os.getenv("MAX_EXPERIENCE_YEARS")
    if legacy_max_experience and not os.getenv("BLOCKED_EXPERIENCE_YEARS"):
        legacy_max = int(legacy_max_experience)
        blocked_experience_years = tuple(range(legacy_max + 1, 21))

    result_limit = int(os.getenv("AMAZON_RESULT_LIMIT", "25"))
    microsoft_result_limit = int(os.getenv("MICROSOFT_RESULT_LIMIT", "25"))
    state_file = Path(os.getenv("STATE_FILE", ".data/state.json")).expanduser()
    bootstrap_silent = _parse_bool(os.getenv("INITIAL_BOOTSTRAP_SILENT"), default=True)
    clear_state_on_start = _parse_bool(os.getenv("CLEAR_STATE_ON_START"), default=False)
    search_urls = _parse_search_urls_from_env("AMAZON")
    microsoft_search_urls = _parse_search_urls_from_env("MICROSOFT")

    if not token:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN")
    if not chat_id:
        raise ValueError("Missing TELEGRAM_CHAT_ID")
    if not search_urls and not microsoft_search_urls:
        raise ValueError("Missing search URLs. Set AMAZON_SEARCH_URLS and/or MICROSOFT_SEARCH_URLS")
    if interval_minutes <= 0:
        raise ValueError("CHECK_INTERVAL_MINUTES must be > 0")
    if daily_hour < 0 or daily_hour > 23:
        raise ValueError("DAILY_SUMMARY_HOUR must be between 0 and 23")
    if daily_minute < 0 or daily_minute > 59:
        raise ValueError("DAILY_SUMMARY_MINUTE must be between 0 and 59")
    if daily_summary_jobs_per_search <= 0:
        raise ValueError("DAILY_SUMMARY_JOBS_PER_SEARCH must be > 0")
    if any(year < 0 for year in blocked_experience_years):
        raise ValueError("BLOCKED_EXPERIENCE_YEARS must contain only non-negative integers")
    if result_limit <= 0:
        raise ValueError("AMAZON_RESULT_LIMIT must be > 0")
    if microsoft_result_limit <= 0:
        raise ValueError("MICROSOFT_RESULT_LIMIT must be > 0")

    return Settings(
        telegram_bot_token=token,
        telegram_chat_id=chat_id,
        timezone=timezone,
        check_interval_minutes=interval_minutes,
        daily_summary_hour=daily_hour,
        daily_summary_minute=daily_minute,
        daily_summary_jobs_per_search=daily_summary_jobs_per_search,
        blocked_experience_years=blocked_experience_years,
        amazon_result_limit=result_limit,
        microsoft_result_limit=microsoft_result_limit,
        state_file=state_file,
        initial_bootstrap_silent=bootstrap_silent,
        clear_state_on_start=clear_state_on_start,
        amazon_search_urls=search_urls,
        microsoft_search_urls=microsoft_search_urls,
    )
