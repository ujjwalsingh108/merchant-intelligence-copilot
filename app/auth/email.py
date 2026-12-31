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
        self.fail_next_error: str | None = None

    async def send(self, message: EmailMessage) -> EmailSendResult:
        self.messages.append(message)
        if self.fail_next_error:
            error_category = self.fail_next_error
            self.fail_next_error = None
            return EmailSendResult(error_category=error_category)
        return EmailSendResult(provider_message_id=f"fake-{message.idempotency_key}")


class ResendEmailProvider:
    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: float = 10.0,
        from_email: str,
        from_name: str,
        reply_to: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.from_email = from_email
        self.from_name = from_name
        self.reply_to = reply_to
        self.transport = transport

    async def send(self, message: EmailMessage) -> EmailSendResult:
        payload: dict[str, object] = {
            "from": (
                f"{self.from_name} <{self.from_email}>" if self.from_name else self.from_email
            ),
            "to": [message.to],
            "subject": message.subject,
            "html": message.html,
            "text": message.text,
        }
        if self.reply_to:
            payload["reply_to"] = self.reply_to

        def map_error(
            status_code: int,
            error_name: str | None,
        ) -> str:
            name = (error_name or "").lower()
            if status_code >= 500:
                return "provider_unavailable"
            if status_code in {401, 403} or "auth" in name or "api_key" in name:
                return "authentication_error"
            if "daily" in name and "quota" in name:
                return "quota_exceeded"
            if "monthly" in name and "quota" in name:
                return "quota_exceeded"
            if "domain" in name or "sender" in name or "from" in name:
                return "sender_or_domain_error"
            if status_code == 422 or "validation" in name:
                return "validation_error"
            if status_code == 429 or "rate_limit" in name:
                return "rate_limited"
            if status_code >= 500:
                return "provider_unavailable"
            if 400 <= status_code < 500:
                return "unknown_provider_error"
            return "unknown_provider_error"

        def retry_wait(response: httpx.Response, attempt: int) -> float:
            retry_after = response.headers.get("Retry-After")
            reset = response.headers.get("ratelimit-reset")
            seconds: float | None = None
            if retry_after:
                try:
                    seconds = float(retry_after)
                except ValueError:
                    pass
            elif reset:
                try:
                    reset_seconds = float(reset)
                    seconds = min(reset_seconds, 60.0)
                except ValueError:
                    seconds = None
            if seconds is None:
                seconds = (2**attempt) + random.uniform(0.0, 0.25)
            return min(max(seconds, 0.0), 60.0)

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=self.transport,
        ) as client:
            for attempt in range(3):
                try:
                    response = await client.post(
                        "https://api.resend.com/emails",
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
                    await asyncio.sleep(min((2**attempt) + random.uniform(0.0, 0.25), 60.0))
                    continue
                except httpx.NetworkError:
                    if attempt == 2:
                        return EmailSendResult(error_category="network_error")
                    await asyncio.sleep(min((2**attempt) + random.uniform(0.0, 0.25), 60.0))
                    continue
                else:
                    if 200 <= response.status_code < 300:
                        try:
                            data = response.json()
                        except (ValueError, TypeError):
                            return EmailSendResult(error_category="malformed_provider_response")
                        email_id = data.get("id") if isinstance(data, dict) else None
                        if not isinstance(email_id, str) or not email_id.strip():
                            return EmailSendResult(error_category="malformed_provider_response")
                        return EmailSendResult(provider_message_id=email_id)

                    error_name: str | None = None
                    try:
                        data = response.json()
                        if isinstance(data, dict):
                            raw_name = data.get("name")
                            if isinstance(raw_name, str):
                                error_name = raw_name
                    except (ValueError, TypeError):
                        pass

                    category = map_error(response.status_code, error_name)
                    should_retry = response.status_code >= 500 or (
                        response.status_code == 429
                        and (error_name is None or error_name.lower() == "rate_limit_exceeded")
                    )
                    if not should_retry or attempt == 2:
                        return EmailSendResult(error_category=category)
                    await asyncio.sleep(retry_wait(response, attempt))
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
