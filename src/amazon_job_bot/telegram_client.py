from __future__ import annotations

import requests


TELEGRAM_MESSAGE_LIMIT = 4096
SAFE_MESSAGE_CHUNK_SIZE = 3500


class TelegramClient:
    def __init__(self, bot_token: str, chat_id: str) -> None:
        self._chat_id = chat_id
        self._base_url = f"https://api.telegram.org/bot{bot_token}"
        self._session = requests.Session()

    def send_text(self, text: str) -> None:
        chunks = self._split_message(text)
        for chunk in chunks:
            response = self._session.post(
                f"{self._base_url}/sendMessage",
                json={
                    "chat_id": self._chat_id,
                    "text": chunk,
                    "disable_web_page_preview": True,
                },
                timeout=20,
            )
            if response.ok:
                continue

            error_body: str
            try:
                error_body = response.text
            except Exception:
                error_body = "<no response body>"
            raise RuntimeError(f"Telegram send failed ({response.status_code}): {error_body}")

    def _split_message(self, text: str) -> list[str]:
        if len(text) <= TELEGRAM_MESSAGE_LIMIT:
            return [text]

        lines = text.splitlines()
        chunks: list[str] = []
        current: list[str] = []
        current_len = 0

        for line in lines:
            line_len = len(line) + 1
            if current and current_len + line_len > SAFE_MESSAGE_CHUNK_SIZE:
                chunks.append("\n".join(current))
                current = [line]
                current_len = line_len
                continue

            if not current and line_len > SAFE_MESSAGE_CHUNK_SIZE:
                start = 0
                while start < len(line):
                    part = line[start : start + SAFE_MESSAGE_CHUNK_SIZE]
                    chunks.append(part)
                    start += SAFE_MESSAGE_CHUNK_SIZE
                current = []
                current_len = 0
                continue

            current.append(line)
            current_len += line_len

        if current:
            chunks.append("\n".join(current))

        return chunks
