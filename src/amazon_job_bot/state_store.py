from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass
class BotState:
    seen_job_ids: set[str]
    job_meta: dict[str, dict[str, str | int | None]]
    last_daily_summary_date: str | None
    interval_alerted_jobs_by_target: dict[str, list[dict[str, str | int | None | list[str]]]]


class StateStore:
    def __init__(self, state_file: Path) -> None:
        self._state_file = state_file

    def load(self) -> BotState:
        if not self._state_file.exists():
            return BotState(
                seen_job_ids=set(),
                job_meta={},
                last_daily_summary_date=None,
                interval_alerted_jobs_by_target={},
            )

        payload = json.loads(self._state_file.read_text(encoding="utf-8"))
        seen = set(payload.get("seen_job_ids", []))
        job_meta = payload.get("job_meta", {})
        last_daily = payload.get("last_daily_summary_date")
        interval_alerted = payload.get("interval_alerted_jobs_by_target", {})
        return BotState(
            seen_job_ids=seen,
            job_meta=job_meta,
            last_daily_summary_date=last_daily,
            interval_alerted_jobs_by_target=interval_alerted,
        )

    def save(self, state: BotState) -> None:
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "seen_job_ids": sorted(state.seen_job_ids),
            "job_meta": state.job_meta,
            "last_daily_summary_date": state.last_daily_summary_date,
            "interval_alerted_jobs_by_target": state.interval_alerted_jobs_by_target,
        }
        self._state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @staticmethod
    def today_key(today: date) -> str:
        return today.isoformat()
