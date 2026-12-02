"""Phone notifications through ntfy (https://ntfy.sh).

ntfy is one HTTP request per message; the phone app subscribes to a topic
and shows whatever is published to it. There is no account. That is also
the weakness: on the public server the topic name is the only secret, and
anyone who knows it can read what is sent and send to it. So:

  * the topic comes from NTFY_TOPIC in .env, which is gitignored, and
    `jobagent push-test` generates a long random one if none is set;
  * NTFY_SERVER points at a self-hosted server instead, with NTFY_TOKEN
    if it needs one;
  * only what a posting already says publicly is sent -- title, firm,
    place, a canonical link. A link that still carries a sign-in or
    tracking token is refused here, whoever builds it.

Every failure is reported and swallowed. A notification that did not go
out must never stop a scheduled run.
"""

import json
import os
import secrets
import urllib.error
import urllib.request

DEFAULT_SERVER = "https://ntfy.sh"
# Pieces of a link that mean it was copied from an email, not rebuilt.
_UNSAFE_LINK = ("otptoken", "midtoken", "urldefense", "trackingid", "trk=")


def topic() -> str:
    return (os.environ.get("NTFY_TOPIC") or "").strip()


def server() -> str:
    return (os.environ.get("NTFY_SERVER") or DEFAULT_SERVER).rstrip("/")


def configured() -> bool:
    return bool(topic())


def new_topic() -> str:
    """A topic nobody will guess: 'jobs-' and 20 random characters."""
    return "jobs-" + secrets.token_urlsafe(15).replace("_", "x").replace("-", "y")


def safe_link(url: str) -> bool:
    low = (url or "").lower()
    return low.startswith("https://") and not any(p in low for p in _UNSAFE_LINK)


def payload(title: str, message: str, click: str = "", priority: int = 3,
            tags: list[str] | None = None) -> dict:
    """The JSON ntfy publishes. Pure, so it can be checked without sending."""
    body = {"topic": topic(), "title": title[:250], "message": message[:4000],
            "priority": max(1, min(5, int(priority)))}
    if tags:
        body["tags"] = list(tags)
    if click:
        if not safe_link(click):
            raise ValueError("refusing to push a link that carries a token")
        body["click"] = click
        body["actions"] = [{"action": "view", "label": "Open", "url": click}]
    return body


def send(title: str, message: str, click: str = "", priority: int = 3,
         tags: list[str] | None = None, dry_run: bool = False) -> bool:
    """Publishes one notification. True if ntfy accepted it."""
    if not configured():
        print("  push: NTFY_TOPIC is not set; run `jobagent push-test` once")
        return False
    try:
        body = payload(title, message, click, priority, tags)
    except ValueError as exc:
        print(f"  push: {exc}")
        return False
    if dry_run:
        print(f"  push (dry-run): {title} -- {message.splitlines()[0][:80]}")
        return False
    headers = {"Content-Type": "application/json"}
    if os.environ.get("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['NTFY_TOKEN']}"
    request = urllib.request.Request(
        server() + "/", data=json.dumps(body).encode("utf-8"),
        headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError) as exc:
        print(f"  push: not sent ({type(exc).__name__}: {str(exc)[:100]})")
        return False
