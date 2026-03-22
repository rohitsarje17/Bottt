from __future__ import annotations

from datetime import datetime

from amazon_job_bot.microsoft_client import fetch_jobs_for_target, parse_search_target


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"http error {self.status_code}")

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, params: dict | None = None, timeout: int = 30) -> _FakeResponse:
        del timeout
        params = params or {}
        self.calls.append((url, params))

        if "pcsx/search" in url:
            return _FakeResponse(
                {
                    "status": 200,
                    "error": {"message": "", "body": ""},
                    "data": {
                        "positions": [
                            {
                                "id": 123,
                                "displayJobId": "200000001",
                                "name": "Software Engineer",
                                "locations": ["India, Karnataka, Bangalore"],
                                "postedTs": 1774163273,
                                "positionUrl": "/careers/job/123",
                                "department": "Engineering",
                            }
                        ]
                    },
                    "metadata": None,
                }
            )

        if "pcsx/position_details" in url:
            return _FakeResponse(
                {
                    "status": 200,
                    "error": {"message": "", "body": ""},
                    "data": {
                        "id": 123,
                        "name": "Software Engineer",
                        "jobDescription": "<p>Minimum of 2 years of experience in software engineering.</p>",
                    },
                    "metadata": None,
                }
            )

        return _FakeResponse({}, status_code=404)


def test_parse_microsoft_search_target() -> None:
    target = parse_search_target(
        "https://apply.careers.microsoft.com/careers?domain=microsoft.com&query=Software+Engineer&start=0&location=India&sort_by=timestamp&filter_include_remote=1",
        result_limit=25,
    )

    assert target.source == "microsoft"
    assert target.params["domain"] == "microsoft.com"
    assert target.params["query"] == "Software Engineer"
    assert target.params["result_limit"] == "25"
    assert target.name == "Microsoft | Software Engineer | India"


def test_fetch_microsoft_jobs_filters_blocked_experience() -> None:
    session = _FakeSession()
    target = parse_search_target(
        "https://apply.careers.microsoft.com/careers?domain=microsoft.com&query=Software+Engineer&location=India",
        result_limit=10,
    )

    jobs, blocked = fetch_jobs_for_target(
        session,
        target,
        blocked_experience_years={2, 3, 4},
    )

    assert jobs == []
    assert len(blocked) == 1
    assert blocked[0].company_name == "Microsoft"
    assert blocked[0].job_id == "msft:123"
    assert blocked[0].min_required_experience_years == 2


def test_fetch_microsoft_jobs_without_blocked_years() -> None:
    session = _FakeSession()
    target = parse_search_target(
        "https://apply.careers.microsoft.com/careers?domain=microsoft.com&query=Software+Engineer&location=India",
        result_limit=10,
    )

    jobs, blocked = fetch_jobs_for_target(
        session,
        target,
        blocked_experience_years=set(),
    )

    assert blocked == []
    assert len(jobs) == 1
    assert jobs[0].job_id == "msft:123"
    assert jobs[0].company_name == "Microsoft"
    assert jobs[0].posted_date == datetime.fromtimestamp(1774163273)
    assert jobs[0].job_url == "https://apply.careers.microsoft.com/careers/job/123"
