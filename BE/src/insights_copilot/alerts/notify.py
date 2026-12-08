"""Delivering an alert outside the app. In-app needs no delivery: the event row is the notification.

    Notifier (port)  ── EmailNotifier     SMTP (any provider; locally the compose `mail` service, Mailpit)
                     └─ WebhookNotifier   a chat channel's incoming webhook: Teams hosts get an Adaptive Card, others
                                          (Slack, Google Chat, ...) a {"text": ...} message

Adding a channel (mobile push, a ticketing system, ...) is a new Notifier; nothing else changes. Webhook URLs come
from people's settings, so only https URLs on ALERT_WEBHOOK_HOSTS are ever called (no requests to internal hosts).
"""

from __future__ import annotations

import asyncio
import html
import smtplib
import ssl
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from email.message import EmailMessage
from fnmatch import fnmatch
from urllib.parse import urlparse

import httpx

from insights_copilot.config import settings


@dataclass
class Notification:
    """One alert event as a message: what fired, the details, why (the diagnosis headline) and a link to the app."""
    title: str
    message: str
    lines: list[str] = field(default_factory=list)
    why: str = ""                     # the driver-tree walk's headline, when there is one
    link: str = ""                    # opens the alert in the app (and from there, the "Why?" chat)
    rule: str = ""                    # the rule in words
    app_name: str = "Insights Copilot"

    def text(self) -> str:
        """The notification as plain text (email body fallback, chat message)."""
        parts = [self.message, *[f"  - {x}" for x in self.lines[1:] if len(self.lines) > 1]]
        if self.why:
            parts.append(f"Why: {self.why}")
        if self.rule:
            parts.append(f"Alert: {self.rule}")
        if self.link:
            parts.append(f"Open in {self.app_name}: {self.link}")
        return "\n".join(parts)


class DeliveryError(Exception):
    """A delivery that failed (retried by the scheduler)."""


class Notifier(ABC):
    """The Notifier port: delivers one notification to one target on one channel (email, chat webhook, ...)."""
    channel: str

    @abstractmethod
    def available(self) -> bool:
        """Is the channel set up on this deployment?"""

    @abstractmethod
    async def send(self, target: str, n: Notification) -> None:
        """Deliver to `target` (an address, a webhook URL); raise DeliveryError on failure."""


# -- email ----------------------------------------------------------------------------------------------------------
def email_html(n: Notification) -> str:
    """The notification as a small HTML email (headline, what was met, why, a link back to the app)."""
    e = html.escape
    items = "".join(f"<li>{e(x)}</li>" for x in n.lines) if len(n.lines) > 1 else ""
    why = f'<p style="margin:12px 0 0"><strong>Why:</strong> {e(n.why)}</p>' if n.why else ""
    link = (f'<p style="margin:18px 0"><a href="{e(n.link)}" style="background:#1f5f4a;color:#fff;padding:9px 16px;'
            f'border-radius:6px;text-decoration:none">Open the alert and see why</a></p>') if n.link else ""
    rule = f'<p style="color:#6b7280;font-size:12px;margin-top:20px">Alert: {e(n.rule)}</p>' if n.rule else ""
    return (f'<div style="font-family:Inter,Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2933;max-width:560px">'
            f'<p style="font-size:12px;color:#6b7280;margin:0 0 6px">{e(n.app_name)} alert</p>'
            f'<h2 style="font-size:17px;margin:0 0 10px">{e(n.title)}</h2><p style="margin:0">{e(n.message)}</p>'
            f'{f"<ul>{items}</ul>" if items else ""}{why}{link}{rule}</div>')


class EmailNotifier(Notifier):
    """Email over any SMTP server (SMTP_* settings); off when SMTP_HOST is empty."""
    channel = "email"

    def available(self) -> bool:
        """Whether this channel is set up in this deployment."""
        return settings().email_enabled

    def _send(self, to: str, n: Notification) -> None:
        s = settings()
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = f"Alert: {n.title}", s.smtp_from, to
        msg.set_content(n.text())
        msg.add_alternative(email_html(n), subtype="html")
        try:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
                if s.smtp_starttls and smtp.has_extn("starttls"):
                    smtp.starttls(context=ssl.create_default_context())
                if s.smtp_user:
                    smtp.login(s.smtp_user, s.smtp_password)
                smtp.send_message(msg)
        except (OSError, smtplib.SMTPException) as e:
            raise DeliveryError(f"email to {to} failed: {type(e).__name__}: {e}") from e

    async def send(self, target: str, n: Notification) -> None:
        """Deliver the notification to `target`; raises on failure so the delivery is retried."""
        if not self.available():
            raise DeliveryError("email is not set up on this deployment (SMTP_HOST / SMTP_FROM)")
        await asyncio.to_thread(self._send, target, n)


# -- chat webhooks --------------------------------------------------------------------------------------------------
TEAMS_HOSTS = ("*.webhook.office.com", "*.logic.azure.com", "*.environment.api.powerplatform.com")


def webhook_hosts() -> list[str]:
    """The chat-webhook hosts alerts may post to (ALERT_WEBHOOK_HOSTS; `*.` = any subdomain)."""
    return [h.strip().lower() for h in settings().alert_webhook_hosts.split(",") if h.strip()]


def webhook_allowed(url: str, hosts: list[str] | None = None) -> bool:
    """https, no credentials or custom port, and a host on the allow list (`*.x` = any subdomain of x)."""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password or u.port not in (None, 443):
        return False
    return any(fnmatch(host, h) or (h.startswith("*.") and host == h[2:]) for h in (hosts or webhook_hosts()))


def is_teams(url: str) -> bool:
    """Whether a webhook URL is a Microsoft Teams one (it gets an Adaptive Card, not plain text)."""
    host = (urlparse(url).hostname or "").lower()
    return any(fnmatch(host, h) for h in TEAMS_HOSTS)


def slack_payload(n: Notification) -> dict:
    """{"text": ...}: Slack's mrkdwn, also read by Google Chat and most other chat webhooks."""
    lines = [f"*{n.title}*", n.message, *[f"• {x}" for x in n.lines[1:] if len(n.lines) > 1]]
    if n.why:
        lines.append(f"_Why:_ {n.why}")
    if n.link:
        lines.append(f"<{n.link}|Open the alert and see why>")
    return {"text": "\n".join(lines)}


def teams_payload(n: Notification) -> dict:
    """A Teams workflow ("when a webhook request is received") message with an Adaptive Card."""
    body = [{"type": "TextBlock", "text": n.title, "weight": "Bolder", "size": "Medium", "wrap": True},
            {"type": "TextBlock", "text": n.message, "wrap": True}]
    body += [{"type": "TextBlock", "text": f"• {x}", "wrap": True, "spacing": "None"} for x in n.lines[1:]
             if len(n.lines) > 1]
    if n.why:
        body.append({"type": "TextBlock", "text": f"Why: {n.why}", "wrap": True, "isSubtle": True})
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
            "version": "1.4", "body": body,
            "actions": [{"type": "Action.OpenUrl", "title": "Open the alert", "url": n.link}] if n.link else []}
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                                                "content": card}]}


class WebhookNotifier(Notifier):
    """Chat-channel incoming webhooks (Slack, Teams, Google Chat, ...), https hosts on the allow list only."""
    channel = "chat"

    def available(self) -> bool:
        """Whether this channel is set up in this deployment."""
        return bool(webhook_hosts())

    async def send(self, target: str, n: Notification) -> None:
        """Deliver the notification to `target`; raises on failure so the delivery is retried."""
        if not webhook_allowed(target):
            raise DeliveryError("the chat webhook isn't an https URL on an allowed host (ALERT_WEBHOOK_HOSTS)")
        payload = teams_payload(n) if is_teams(target) else slack_payload(n)
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                r = await client.post(target, json=payload)
        except httpx.HTTPError as e:
            raise DeliveryError(f"chat webhook failed: {type(e).__name__}") from e
        if r.status_code >= 300:
            raise DeliveryError(f"chat webhook answered {r.status_code}: {r.text[:200]}")


def target_label(channel: str, target: str) -> str:
    """What the delivery log shows: the address, or only the webhook's host (the URL is a secret)."""
    return (urlparse(target).hostname or "webhook") if channel == "chat" else target


NOTIFIERS: dict[str, Notifier] = {"email": EmailNotifier(), "chat": WebhookNotifier()}
