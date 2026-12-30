import asyncio
import html
import random
from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    html: str
    text: str
    idempotency_key: str


@dataclass(frozen=True)
class EmailSendResult:
    provider_message_id: str | None = None
    error_category: str | None = None


class EmailProvider(Protocol):
    async def send(self, message: EmailMessage) -> EmailSendResult: ...


class ConsoleEmailProvider:
    async def send(self, message: EmailMessage) -> EmailSendResult:
        return EmailSendResult(provider_message_id=f"console-{message.idempotency_key}")


class FakeEmailProvider:
    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> EmailSendResult:
        self.messages.append(message)
        return EmailSendResult(provider_message_id=f"fake-{message.idempotency_key}")


class UseSendEmailProvider:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://app.usesend.com",
        timeout_seconds: float = 10.0,
        from_email: str,
        from_name: str,
        reply_to: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.from_email = from_email
        self.from_name = from_name
        self.reply_to = reply_to
        self.transport = transport

    async def send(self, message: EmailMessage) -> EmailSendResult:
        payload: dict[str, object] = {
            "to": message.to,
            "from": f"{self.from_name} <{self.from_email}>",
            "subject": message.subject,
            "html": message.html,
            "text": message.text,
        }
        if self.reply_to:
            payload["replyTo"] = self.reply_to

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=self.transport,
        ) as client:
            for attempt in range(3):
                try:
                    response = await client.post(
                        f"{self.base_url}/api/v1/emails",
                        headers={
                            "Authorization": f"Bearer {self.api_key}",
                            "Content-Type": "application/json",
                            "Idempotency-Key": message.idempotency_key,
                        },
                        json=payload,
                    )
                except httpx.TimeoutException:
                    if attempt == 2:
                        return EmailSendResult(error_category="timeout")
                else:
                    if 200 <= response.status_code < 300:
                        data = response.json()
                        email_id = data.get("emailId")
                        return EmailSendResult(
                            provider_message_id=str(email_id) if email_id else None
                        )
                    if response.status_code == 429 or response.status_code >= 500:
                        if attempt == 2:
                            return EmailSendResult(
                                error_category="rate_limited"
                                if response.status_code == 429
                                else "provider_unavailable"
                            )
                    else:
                        return EmailSendResult(error_category="provider_rejected")
                delay = (2**attempt) + random.uniform(0.0, 0.25)
                await asyncio.sleep(delay)
        return EmailSendResult(error_category="provider_unavailable")


def build_action_message(
    *,
    template: str,
    to_email: str,
    action_url: str,
    expiry_description: str,
) -> tuple[str, str, str]:
    escaped_email = html.escape(to_email)
    if template == "password_reset":
        subject = "Reset your Merchant Intelligence Copilot password"
        heading = "Reset your password"
        intro = "A password reset was requested for your account."
    elif template == "invite":
        subject = "You are invited to Merchant Intelligence Copilot"
        heading = "Accept your invitation"
        intro = "A company invitation is ready for you."
    else:
        subject = "Verify your Merchant Intelligence Copilot email"
        heading = "Verify your email"
        intro = "Please verify the email address for your account."

    text = f"{heading}\n\n{intro}\n\nOpen this local action page: {action_url}\nThis link expires in {expiry_description}.\nIf you did not request this, ignore this email."
    html_body = (
        f"<p>{html.escape(intro)}</p>"
        f'<p><a href="{html.escape(action_url, quote=True)}">{html.escape(heading)}</a></p>'
        f"<p>This link expires in {html.escape(expiry_description)}.</p>"
        "<p>If you did not request this, ignore this email.</p>"
        f"<p>Account email: {escaped_email}</p>"
    )
    return subject, html_body, text
