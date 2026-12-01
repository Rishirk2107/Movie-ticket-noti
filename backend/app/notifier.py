import asyncio
import urllib.request
import httpx
from app.config import (
    BREVO_API_KEY,
    BREVO_SENDER_EMAIL,
    BREVO_SENDER_NAME,
    NTFY_TOPIC,
    resolve_region,
)
from app.logger import add_log


def _post_ntfy_sync(title: str, message: str) -> None:
    if not NTFY_TOPIC:
        return
    # Clean non-ASCII characters from Title header to avoid latin-1 HTTP header encoding error
    safe_title = title.encode("ascii", "replace").decode("ascii")
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": safe_title},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception as exc:
        print(f"[WARN] ntfy push failed: {exc}")


async def send_ntfy_notification(title: str, message: str) -> None:
    print(f"[ALERT] {title}: {message}")
    await asyncio.to_thread(_post_ntfy_sync, title, message)


async def send_brevo_email(recipients: list[str], subject: str, text_body: str) -> None:
    cleaned = [addr.strip() for addr in recipients if addr and addr.strip()]
    if not cleaned:
        return

    if not (BREVO_API_KEY and BREVO_SENDER_EMAIL):
        print("[WARN] Brevo email skipped: BREVO_API_KEY or BREVO_SENDER_EMAIL not set.")
        return

    html_lines = "<br>".join(text_body.splitlines())
    payload = {
        "sender": {"name": BREVO_SENDER_NAME, "email": BREVO_SENDER_EMAIL},
        "to": [{"email": addr} for addr in cleaned],
        "subject": subject,
        "textContent": text_body,
        "htmlContent": f"<p>{html_lines}</p>",
    }
    headers = {
        "api-key": BREVO_API_KEY,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.brevo.com/v3/smtp/email",
                json=payload,
                headers=headers,
            )
            resp.raise_for_status()
        print(f"[BREVO SENT] To {len(cleaned)} recipient(s): {subject}")
    except Exception as exc:
        print(f"[WARN] Brevo email failed: {exc}")


import re
import urllib.parse
from urllib.parse import parse_qs, urlparse


def _slugify(text: str) -> str:
    """Generate a clean URL slug from a movie name."""
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "movie"


def _format_public_bms_url(
    raw_url: str,
    date_code: str = "",
    movie_name: str = "",
    region_code: str | None = None,
    city: str | None = None,
) -> str:
    """
    Convert internal BMS API URLs into user-friendly BookMyShow web URLs for emails.
    Format:
      https://in.bookmyshow.com/movies/{region_slug}/{slug}/buytickets/{event_code}/{date_code}?etCodes={etCodes}&language={language}&refEventCode={refEventCode}
    """
    qs_region = None
    if raw_url and "/api/movies-data/" in raw_url:
        qs_region = (parse_qs(urlparse(raw_url).query).get("regionCode") or [None])[0]
    region = resolve_region(region_code or qs_region, city)
    region_slug = region["slug"]

    if not raw_url:
        return f"https://in.bookmyshow.com/explore/movies-{region_slug}"

    if "/api/movies-data/" not in raw_url:
        return raw_url

    parsed = urlparse(raw_url)
    qs = parse_qs(parsed.query)

    ref_event = (qs.get("refEventCode") or [""])[0].strip()
    et_codes = (qs.get("etCodes") or ["*"])[0].strip()
    language = (qs.get("language") or ["english"])[0].strip().lower()
    format_event_code = (qs.get("formatEventCode") or [""])[0].strip()

    # Event code in path:
    # 1. If et_codes contains a specific ET code (e.g. single ET... or comma-separated list), use the first ET code
    # 2. Else if format_event_code is provided (e.g. resolved display_event_code when et_codes == "*"), use it
    # 3. Else fallback to ref_event
    event_code = ""
    if et_codes and et_codes != "*":
        m_et = re.search(r"ET\d+", et_codes, re.IGNORECASE)
        if m_et:
            event_code = m_et.group(0).upper()

    if not event_code and format_event_code and format_event_code != "*":
        m_fmt = re.search(r"ET\d+", format_event_code, re.IGNORECASE)
        if m_fmt:
            event_code = m_fmt.group(0).upper()

    if not event_code:
        event_code = ref_event

    # Fallback map for master movie codes whose language format showtimes use dedicated event codes
    KNOWN_MASTER_SHOWTIME_MAP = {
        ("ET00439706", "english"): "ET00526306",
        ("ET00439706", "tamil"): "ET00526312",
    }
    if (event_code.upper(), language.lower()) in KNOWN_MASTER_SHOWTIME_MAP:
        event_code = KNOWN_MASTER_SHOWTIME_MAP[(event_code.upper(), language.lower())]

    if not event_code:
        return f"https://in.bookmyshow.com/explore/movies-{region_slug}"

    dc = (date_code or (qs.get("dateCode") or [""])[0]).strip()
    slug = _slugify(movie_name) if movie_name else ""

    # Path format: /movies/{region_slug}/{slug}/buytickets/{event_code}/{dc}
    # If slug is absent, fallback to /movies/{region_slug}/buytickets/{event_code}
    path_parts = ["movies", region_slug]
    if slug and slug != "movie":
        path_parts.append(slug)
    path_parts.append("buytickets")
    path_parts.append(event_code)
    if dc:
        path_parts.append(dc)

    out_path = "/" + "/".join(path_parts)

    ref_event_out = ref_event
    if (ref_event.upper(), language.lower()) in KNOWN_MASTER_SHOWTIME_MAP:
        ref_event_out = KNOWN_MASTER_SHOWTIME_MAP[(ref_event.upper(), language.lower())]
    elif not ref_event_out:
        ref_event_out = event_code

    query_params = {
        "etCodes": et_codes or "*",
        "language": language or "english",
        "refEventCode": ref_event_out or event_code,
    }
    qs_str = urllib.parse.urlencode(query_params, safe="*")
    return f"https://in.bookmyshow.com{out_path}?{qs_str}"


async def send_expo_alarm_push(
    tokens: list[str] | str,
    title: str,
    body: str,
    data: dict | None = None,
) -> dict:
    """
    Send high-priority mobile alarm push notification using Expo Push Service.
    POST https://exp.host/--/api/v2/push/send
    """
    if isinstance(tokens, str):
        target_tokens = [tokens.strip()] if tokens.strip() else []
        to_payload = tokens.strip()
    else:
        target_tokens = [t.strip() for t in tokens if isinstance(t, str) and t.strip()]
        to_payload = target_tokens

    if not target_tokens:
        add_log("WARN", "Expo push skipped: no device tokens provided.")
        return {"data": []}

    payload = {
        "to": to_payload,
        "title": title,
        "subtitle": "ShowDrop",
        "body": body,
        "priority": "high",
        "channelId": "showdrop-ticket-alarm",
        "sound": "alarm.wav",
        "badge": 1,
        "ttl": 300,
        "data": data or {},
    }

    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://exp.host/--/api/v2/push/send",
                json=payload,
                headers=headers,
            )

        try:
            resp_data = resp.json()
        except Exception:
            resp_data = {"text": resp.text, "status_code": resp.status_code}

        if resp.status_code != 200:
            add_log(
                "ERROR",
                f"Expo push failed with HTTP {resp.status_code}: {resp.text}",
                {"response": resp_data},
            )
            return resp_data

        tickets = resp_data.get("data")
        if isinstance(tickets, dict):
            tickets = [tickets]
        elif not isinstance(tickets, list):
            tickets = []

        for t in tickets:
            ticket_status = t.get("status")
            if ticket_status == "ok":
                add_log("SUCCESS", f"Expo push ticket success: id={t.get('id')}", {"ticket": t})
            elif ticket_status == "error":
                err_msg = t.get("message", "Expo push delivery error")
                details = t.get("details", {})
                add_log(
                    "ERROR",
                    f"Expo push ticket error: {err_msg} ({details.get('error', '')})",
                    {"ticket": t},
                )

        errors = resp_data.get("errors")
        if errors:
            add_log("ERROR", f"Expo push error response: {errors}", {"errors": errors})

        if not tickets and not errors:
            add_log("INFO", f"Expo push sent to {len(target_tokens)} token(s)", {"response": resp_data})

        return resp_data

    except Exception as exc:
        add_log("ERROR", f"Expo push request failed with exception: {exc}", {"error": str(exc)})
        return {"error": str(exc), "status": "error"}


async def notify_new_venues(
    label: str | None,
    url: str,
    emails: list[str],
    added: list[tuple[str, str]],
    date_code: str | None = None,
    movie_name: str | None = None,
    alarm_enabled: bool = False,
    device_tokens: list[str] | None = None,
    watch_id: str | None = None,
    job: dict | None = None,
) -> None:
    if not added:
        return
    watch_label = label or "ShowDrop Watch"
    date_formatted = ""
    if date_code and len(date_code) == 8:
        # e.g. 20261218 -> 2026-12-18
        date_formatted = f" ({date_code[:4]}-{date_code[4:6]}-{date_code[6:]})"
    
    title = f"New Theatre - {watch_label}{date_formatted}"
    summary = "; ".join(f"{name} ({code})" for code, name in added)
    m_name = movie_name or (label.split(" - ")[0] if label else "")
    job_rc = job.get("region_code") if job else None
    job_city = job.get("city") if job else None
    public_url = _format_public_bms_url(
        url,
        date_code=date_code,
        movie_name=m_name,
        region_code=job_rc,
        city=job_city,
    )
    email_body = (
        f"New theatre(s) added for {watch_label}{date_formatted}:\n\n"
        + "\n".join(f"- {name} ({code})" for code, name in added)
        + f"\n\nShowtimes URL: {public_url}"
    )

    # 1. Existing ntfy notification
    await send_ntfy_notification(title, summary)

    # Resolve alarm push settings from job or explicit kwargs
    is_alarm = False
    tokens: list[str] = []
    w_id = watch_id or ""

    if job:
        is_alarm = bool(job.get("alarm_enabled"))
        raw_tokens = job.get("device_tokens") or []
        tokens = [t.strip() for t in raw_tokens if isinstance(t, str) and t.strip()]
        if not w_id:
            w_id = job.get("_id", "")
    else:
        is_alarm = bool(alarm_enabled)
        raw_tokens = device_tokens or []
        tokens = [t.strip() for t in raw_tokens if isinstance(t, str) and t.strip()]

    # 2. Spawn Expo alarm push concurrently if alarm_enabled and device_tokens are present
    push_task = None
    if is_alarm and tokens:
        push_body = f"New theatre(s) added: {summary}"
        push_data = {
            "watch_id": w_id,
            "label": watch_label,
            "date_code": date_code or "",
            "venues": [
                {
                    "code": code,
                    "name": name,
                    "venue_code": code,
                    "venue_name": name,
                }
                for code, name in added
            ],
            "showtimes_url": public_url,
        }

        async def _safe_push():
            try:
                await send_expo_alarm_push(
                    tokens=tokens,
                    title=title,
                    body=push_body,
                    data=push_data,
                )
            except Exception as exc:
                print(f"[WARN] Expo alarm push dispatch failed: {exc}")

        push_task = asyncio.create_task(_safe_push())

    # 3. Existing Brevo email delivery (must run alongside push without failing or blocking)
    try:
        await send_brevo_email(emails, title, email_body)
    except Exception as exc:
        print(f"[WARN] Brevo email delivery failed: {exc}")

    # Await push task if scheduled so it completes cleanly
    if push_task:
        try:
            await push_task
        except Exception as exc:
            print(f"[WARN] Expo push task exception: {exc}")


async def send_watch_registration_email(
    emails: list[str],
    label: str,
    movie_name: str,
    city: str,
    start_date: str | None,
    end_date: str | None,
    url: str,
    initial_theatres_count: int,
    region_code: str | None = None,
) -> None:
    if not emails:
        return
    
    date_str = ""
    if start_date and end_date and start_date != end_date:
        date_str = f"{start_date} to {end_date}"
    elif start_date:
        date_str = start_date
    else:
        date_str = "Selected date(s)"

    m_name = movie_name or (label.split(" - ")[0] if label else "")
    public_url = _format_public_bms_url(
        url,
        movie_name=m_name,
        region_code=region_code,
        city=city,
    )
    subject = f"Notification Alert Set: {label}"
    text_body = (
        f"Hello,\n\n"
        f"You have been registered to receive ShowDrop ticket alerts for:\n\n"
        f"• Movie / Event: {movie_name or label}\n"
        f"• Watch Label: {label}\n"
        f"• Area / City: {city or 'Not specified'}\n"
        f"• Date Range: {date_str}\n"
        f"• Currently Open Theatres: {initial_theatres_count}\n"
        f"• Showtimes URL: {public_url}\n\n"
        f"You will receive an instant email whenever new theatres or screens open up for these dates!\n\n"
        f"— ShowDrop"
    )
    await send_brevo_email(emails, subject, text_body)
