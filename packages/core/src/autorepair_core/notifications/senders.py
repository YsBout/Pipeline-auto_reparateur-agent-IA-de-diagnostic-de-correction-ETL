"""Expéditeurs : e-mail transactionnel (Resend) et webhook entrant Slack."""

from dataclasses import dataclass
from typing import Any, Protocol

import httpx


class DeliveryError(Exception):
    pass


@dataclass(frozen=True)
class Message:
    title: str
    lines: list[str]
    link: str | None = None
    link_label: str = "Ouvrir"

    def text(self) -> str:
        body = "\n".join([self.title, "", *self.lines])
        return f"{body}\n\n{self.link_label} : {self.link}" if self.link else body


class Sender(Protocol):
    async def email(self, recipients: list[str], message: Message) -> None: ...

    async def slack(self, webhook_url: str, message: Message) -> None: ...


class HttpSender:
    def __init__(
        self,
        *,
        email_api_key: str | None,
        email_from: str | None,
        email_api_url: str = "https://api.resend.com/emails",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._email_api_key = email_api_key
        self._email_from = email_from
        self._email_api_url = email_api_url
        self._http = httpx.AsyncClient(transport=transport, timeout=15)

    async def close(self) -> None:
        await self._http.aclose()

    async def _post(self, url: str, **kwargs: Any) -> httpx.Response:
        # Une panne réseau est un échec d'envoi comme un autre : elle ne doit ni interrompre la
        # distribution des autres notifications, ni faire échouer la création d'une invitation.
        try:
            return await self._http.post(url, **kwargs)
        except httpx.HTTPError as exc:
            raise DeliveryError(f"destinataire injoignable : {type(exc).__name__}") from exc

    async def email(self, recipients: list[str], message: Message) -> None:
        if not self._email_api_key or not self._email_from:
            raise DeliveryError("e-mail transactionnel non configuré")
        response = await self._post(
            self._email_api_url,
            headers={"Authorization": f"Bearer {self._email_api_key}"},
            json={
                "from": self._email_from,
                "to": recipients,
                "subject": message.title,
                "text": message.text(),
            },
        )
        if response.is_error:
            raise DeliveryError(f"envoi de l'e-mail refusé : {response.status_code}")

    async def slack(self, webhook_url: str, message: Message) -> None:
        if not webhook_url.startswith("https://hooks.slack.com/"):
            raise DeliveryError("URL de webhook Slack invalide")
        blocks: list[dict[str, object]] = [
            {"type": "header", "text": {"type": "plain_text", "text": message.title[:150]}},
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "\n".join(message.lines)[:2900] or " "},
            },
        ]
        if message.link:
            blocks.append(
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": message.link_label},
                            "url": message.link,
                        }
                    ],
                }
            )
        response = await self._post(webhook_url, json={"text": message.title, "blocks": blocks})
        if response.is_error:
            raise DeliveryError(f"envoi Slack refusé : {response.status_code}")
