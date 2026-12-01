# app/main.py
import asyncio
import re
import urllib.parse
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from curl_cffi.requests import AsyncSession
from fastapi import FastAPI, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, HttpUrl

from app.bms_client import (
    _build_bms_headers,
    build_api_url,
    close_bms_session,
    extract_url_info,
    fetch_synopsis,
    fetch_venues_direct,
    get_bms_session,
    parse_page_cta_from_html,
    parse_release_date,
    parse_venues_and_dates,
    replace_url_date,
    warmup_bms_session,
)
from app.config import (
    API_BASE_URL,
    CITIES,
    CORS_ORIGINS,
    DEFAULT_HEADERS,
    IST_TZ,
    SYNOPSIS_API_URL,
    SYNOPSIS_STATIC_API_URL,
    resolve_region,
)
from app.db import init_db, record_venues_and_get_new, update_watch_available_dates
from app.logger import get_logs
from app.notifier import (
    _format_public_bms_url,
    send_expo_alarm_push,
    send_watch_registration_email,
)
from app.poller import get_poll_date_codes, poll_loop

TEMPLATES_DIR = Path(__file__).parent / "templates"
INDEX_HTML_PATH = TEMPLATES_DIR / "index.html"
CREATE_HTML_PATH = TEMPLATES_DIR / "create.html"

# ─────────────────────────── BMS URL builder ────────────────────────────────

def _build_bms_url_from_parts(
    ref_event_code: str,
    et_codes: str,
    language: str,
    date_code: str,
    format_event_code: str | None = None,
    region_code: str = "CHEN",
) -> str:
    """Build a synthetic BMS showtimes API URL from picked movie parts."""
    rc = resolve_region(region_code)["code"]
    params = {
        "etCodes": et_codes,
        "dateCode": date_code,
        "isDesktop": "false",
        "regionCode": rc,
        "xLocationShared": "false",
        "memberId": "",
        "lsId": "",
        "subCode": "",
        "appCode": "WEBV2",
        "language": language.lower(),
        "refEventCode": ref_event_code,
    }
    if format_event_code:
        params["formatEventCode"] = format_event_code
    return f"{API_BASE_URL}?{urllib.parse.urlencode(params)}"


# ─────────────────────────── Pydantic models ─────────────────────────────────

class WatchCreateRequest(BaseModel):
    url: Optional[HttpUrl] = None          # legacy: raw BMS URL (still accepted)
    # New structured fields (used when url is absent)
    ref_event_code: Optional[str] = None   # e.g. ET00526306
    et_codes: Optional[str] = "*"          # etCodes param
    language: Optional[str] = "english"
    city: Optional[str] = None
    region_code: Optional[str] = None
    # common
    interval_minutes: int = 10
    label: str
    emails: list[str] = []
    start_date: Optional[str] = None       # YYYY-MM-DD
    end_date: Optional[str] = None         # YYYY-MM-DD
    include_preview: bool = False          # include releaseDate-1 date
    alarm_enabled: bool = False
    device_tokens: list[str] = []


class DeviceTokenRequest(BaseModel):
    token: str


# ─────────────────────────── App lifespan ────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    client, watches_col, seen_col = await init_db()
    app.state.watches_col = watches_col
    app.state.seen_col = seen_col
    await get_bms_session()
    poll_task = asyncio.create_task(poll_loop(watches_col, seen_col))
    try:
        yield
    finally:
        poll_task.cancel()
        try:
            await poll_task
        except asyncio.CancelledError:
            pass
        await close_bms_session()
        await client.close()


app = FastAPI(title="ShowDrop", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─────────────────────────── HTML pages ──────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    if INDEX_HTML_PATH.exists():
        return HTMLResponse(content=INDEX_HTML_PATH.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h2>index.html not found</h2>", status_code=500)


@app.get("/create", response_class=HTMLResponse)
def create_page() -> HTMLResponse:
    if CREATE_HTML_PATH.exists():
        return HTMLResponse(content=CREATE_HTML_PATH.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h2>create.html not found</h2>", status_code=500)


# ─────────────────────────── Health ──────────────────────────────────────────

@app.get("/health")
async def health_check(response: Response):
    try:
        await app.state.watches_col.database.client.admin.command("ping")
        active_watches = await app.state.watches_col.count_documents({"active": True})
        return {"status": "ok", "db": "connected", "active_watches": active_watches}
    except Exception as exc:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "error", "db": "disconnected", "detail": str(exc)}


# ─────────────────────────── BMS proxy endpoints ─────────────────────────────

def _extract_movie_cards(data: dict) -> list[dict]:
    movies: list[dict] = []
    seen_codes = set()
    for listing in data.get("listings", []):
        for card in listing.get("cards", []):
            analytics = card.get("analytics", {})
            ec = analytics.get("event_code", "")
            title = analytics.get("title", "")
            cta_url = card.get("ctaUrl", "")

            # Fallback for event code from ctaUrl (e.g. /ET00504901)
            if not ec and cta_url:
                m_ec = re.search(r"ET\d{8}", cta_url)
                if m_ec:
                    ec = m_ec.group(0)

            # Fallback for title from text components
            if not title:
                for text_item in card.get("text", []):
                    for comp in text_item.get("components", []):
                        if comp.get("text"):
                            title = comp.get("text")
                            break
                    if title:
                        break

            if not ec or not title:
                continue

            if ec in seen_codes:
                continue
            seen_codes.add(ec)

            poster = ""
            img = card.get("image", card.get("poster", {}))
            if isinstance(img, dict):
                poster = img.get("url", img.get("src", ""))
            elif isinstance(img, str):
                poster = img

            movies.append({
                "event_code": ec,
                "event_group": analytics.get("event_group", card.get("id", "")),
                "title": title,
                "language": analytics.get("language", ""),
                "genre": analytics.get("genre", ""),
                "cta_url": cta_url,
                "poster": poster,
            })
    return movies


@app.get("/api/bms/cities")
async def list_bms_cities():
    """Return the supported BookMyShow cities/regions for web & mobile clients."""
    return {"cities": CITIES}


@app.get("/api/bms/movies")
async def proxy_movies(region_code: str = "CHEN", city: Optional[str] = None):
    """
    Get movies for the selected BookMyShow city/region.
    Tries BMS CDN response cache, then discovery API, then explore HTML fallback.
    """
    region = resolve_region(region_code, city)
    rc = region["code"]
    rc_lower = rc.lower()
    region_slug = region["slug"]
    city_name = region["name"]

    if (s := await get_bms_session(rc)):
        await warmup_bms_session(s, region_code=rc, city=city_name)

        # Strategy 1: BMS CDN Response Cache for movies-{code}-web
        cdn_urls = [
            f"https://assets-in.bmscdn.com/discovery-catalog/response-cache/movies-{rc_lower}-web.json",
            f"https://in.bmscdn.com/discovery-catalog/response-cache/movies-{rc_lower}-web.json",
        ]
        for cdn_url in cdn_urls:
            try:
                resp = await s.get(cdn_url)
                if resp.status_code == 200:
                    movies = _extract_movie_cards(resp.json())
                    if movies:
                        return {"movies": movies, "count": len(movies), "region_code": rc, "city": city_name}
            except Exception:
                pass

        # Strategy 2: BMS discover API endpoint
        try:
            api_url = f"https://in.bookmyshow.com/api/explore/v1/discover/movies-{region_slug}"
            headers = {
                **_build_bms_headers(
                    referer=f"https://in.bookmyshow.com/explore/movies-{region_slug}",
                    region_code=rc,
                    city=city_name,
                ),
                "x-bms-id": "1",
            }
            resp = await s.get(api_url, headers=headers)
            if resp.status_code == 200:
                movies = _extract_movie_cards(resp.json())
                if movies:
                    return {"movies": movies, "count": len(movies), "region_code": rc, "city": city_name}
        except Exception:
            pass

        # Strategy 3: HTML SSR window.__INITIAL_STATE__ fallback
        try:
            html_url = f"https://in.bookmyshow.com/explore/movies-{region_slug}"
            html_headers = _build_bms_headers(
                referer="https://in.bookmyshow.com/",
                region_code=rc,
                city=city_name,
            )
            resp = await s.get(html_url, headers=html_headers)
            if resp.status_code == 200:
                html = resp.text
                m = re.search(r"window\.__INITIAL_STATE__\s*=\s*", html)
                if m:
                    end_script = html.find("</script>", m.start())
                    raw_json = html[m.end():end_script].strip().rstrip(";")
                    import json
                    state = json.loads(raw_json)
                    explore = state.get("exploreApi", {}).get("queries", {})
                    for key, val in explore.items():
                        if f"movies-{region_slug}" in key:
                            movies = _extract_movie_cards(val.get("data", {}))
                            if movies:
                                return {"movies": movies, "count": len(movies), "region_code": rc, "city": city_name}
        except Exception:
            pass

    return {"movies": [], "count": 0, "region_code": rc, "city": city_name}


@app.get("/api/bms/synopsis")
async def proxy_synopsis(
    eventcode: str,
    region_code: str = "CHEN",
    city: Optional[str] = None,
):
    """
    Proxy GET synopsis/init/dynamic for a given eventcode and city/region.
    Returns parsed language/format options (2D, IMAX 2D, Select all) + release metadata.
    Uses BMS mobile synopsis CDN cache first, then dynamic API (isdesktop=true), then HTML fallback.
    """
    region = resolve_region(region_code, city)
    rc = region["code"]
    rc_lower = rc.lower()
    region_slug = region["slug"]
    city_name = region["name"]

    ec_clean = eventcode.strip().upper()
    ec_lower = ec_clean.lower()
    headers = _build_bms_headers(
        referer="https://in.bookmyshow.com/",
        region_code=rc,
        city=city_name,
    )

    payload = None
    if (s := await get_bms_session(rc)):
        await warmup_bms_session(s, region_code=rc, city=city_name)

        # Strategy 1: BMS mobile synopsis CDN cache (contains exact pageCta language & format options)
        cdn_urls = [
            f"https://in.bmscdn.com/moviesmaster/movies-synopsis-dynamic/{rc_lower}-mob-{ec_lower}.json",
            f"https://assets-in.bmscdn.com/moviesmaster/movies-synopsis-dynamic/{rc_lower}-mob-{ec_lower}.json",
        ]
        for cdn_url in cdn_urls:
            try:
                resp = await s.get(cdn_url)
                if resp.status_code == 200:
                    payload = resp.json()
                    break
            except Exception:
                pass

        # Strategy 2: BMS dynamic synopsis API with isdesktop=true
        if not payload:
            try:
                params = {
                    "eventcode": ec_clean,
                    "channel": "web",
                    "isdesktop": "true",
                    "isRnROnly": "false",
                    "regionCode": rc,
                }
                api_url = f"{SYNOPSIS_API_URL}?{urllib.parse.urlencode(params)}"
                resp = await s.get(api_url, headers=headers)
                if resp.status_code == 200:
                    payload = resp.json()
            except Exception:
                pass

        # Probe showtimes endpoint to find active date strip & early opening dates
        available_dates: list[str] = []
        try:
            st_params = {
                "etCodes": "*",
                "dateCode": "",
                "isDesktop": "false",
                "regionCode": rc,
                "xLocationShared": "false",
                "memberId": "",
                "lsId": "",
                "subCode": "",
                "appCode": "WEBV2",
                "language": "english",
                "refEventCode": ec_clean,
            }
            st_url = f"{API_BASE_URL}?{urllib.parse.urlencode(st_params)}"
            st_resp = await s.get(st_url, headers=headers)
            if st_resp.status_code == 200:
                _, available_dates = parse_venues_and_dates(st_resp.json())
        except Exception:
            pass

        opening_date_8digit = available_dates[0] if available_dates else ""
        opening_date_iso = (
            f"{opening_date_8digit[:4]}-{opening_date_8digit[4:6]}-{opening_date_8digit[6:]}"
            if (opening_date_8digit and len(opening_date_8digit) == 8)
            else ""
        )
        opening_date_str = ""
        if opening_date_8digit and len(opening_date_8digit) == 8:
            try:
                opening_date_str = datetime.strptime(opening_date_8digit, "%Y%m%d").strftime("%b %d, %Y")
            except Exception:
                opening_date_str = ""

        if payload and "meta" in payload and "event" in payload.get("meta", {}):
            meta_event = payload.get("meta", {}).get("event", {})
            release_date_str = meta_event.get("releaseDate", "")
            release_date_obj = parse_release_date(release_date_str)
            release_date_iso = release_date_obj.isoformat() if release_date_obj else ""
            release_date_8digit = release_date_obj.strftime("%Y%m%d") if release_date_obj else ""

            if not opening_date_8digit:
                opening_date_8digit = release_date_8digit
                opening_date_iso = release_date_iso
                opening_date_str = release_date_str

            # Parse language + format options from pageCta
            options: list[dict] = []
            page_cta = payload.get("pageCta", []) or []
            movie_title = meta_event.get("eventName", "")
            if not page_cta and movie_title:
                slug = re.sub(r"[^\w\s-]", "", movie_title).strip().lower()
                slug = re.sub(r"[-\s]+", "-", slug)
                movie_page_urls = [
                    f"https://in.bookmyshow.com/movies/{region_slug}/{slug}/{ec_clean}",
                    f"https://in.bookmyshow.com/movies/{region_slug}/{ec_clean}",
                ]
                for p_url in movie_page_urls:
                    try:
                        p_resp = await s.get(p_url, headers=headers)
                        if p_resp.status_code == 200:
                            page_cta = parse_page_cta_from_html(p_resp.text)
                            if page_cta:
                                break
                    except Exception:
                        pass

            for cta in page_cta:
                meta = cta.get("meta", {})
                for opt in meta.get("options", []):
                    lang = opt.get("language", "")
                    formats = opt.get("formats", [])
                    has_select_all = False
                    for fmt in formats:
                        dim = fmt.get("dimension", "")
                        ev_code = fmt.get("eventCode", "") or ec_clean
                        ref_ev_code = fmt.get("refEventCode", "") or ev_code or ec_clean
                        if dim.lower() == "select all" or ev_code == "*":
                            has_select_all = True
                        options.append({
                            "language": lang,
                            "dimension": dim,
                            "event_code": ev_code,
                            "ref_event_code": ref_ev_code,
                            "label": f"{lang} – {dim}",
                        })
                    if formats and not has_select_all:
                        first_fmt_ref = (
                            formats[0].get("refEventCode")
                            or formats[0].get("eventCode")
                            or ec_clean
                        )
                        options.append({
                            "language": lang,
                            "dimension": "Select all",
                            "event_code": "*",
                            "ref_event_code": first_fmt_ref,
                            "label": f"{lang} – Select all",
                        })

            # If no options found in pageCta, derive from eventDimension & eventLanguage
            if not options and meta_event.get("eventDimension"):
                dims = [d.strip() for d in meta_event.get("eventDimension", "").split(",") if d.strip()]
                langs = meta_event.get("eventLanguage", []) or ["English"]
                if isinstance(langs, str):
                    langs = [langs]
                for l in langs:
                    lang_cap = l.capitalize()
                    for dim in dims:
                        options.append({
                            "language": lang_cap,
                            "dimension": dim,
                            "event_code": "*",
                            "ref_event_code": ec_clean,
                            "label": f"{lang_cap} – {dim}",
                        })
                    options.append({
                        "language": lang_cap,
                        "dimension": "Select all",
                        "event_code": "*",
                        "ref_event_code": ec_clean,
                        "label": f"{lang_cap} – Select all",
                    })

            if not options:
                options = [
                    {
                        "language": "All Languages",
                        "dimension": "All Formats",
                        "event_code": "*",
                        "ref_event_code": ec_clean,
                        "label": "All Formats (*)",
                    }
                ]

            return {
                "event_code": meta_event.get("eventCode", ec_clean),
                "movie_name": meta_event.get("eventName", ""),
                "release_date_str": release_date_str,
                "release_date_iso": release_date_iso,
                "release_date_8digit": release_date_8digit,
                "opening_date_str": opening_date_str,
                "opening_date_iso": opening_date_iso,
                "opening_date_8digit": opening_date_8digit,
                "available_dates": available_dates,
                "book_button": meta_event.get("bookButton", False),
                "options": options,
            }

        # Strategy 3: HTML fallback for movie page
        movie_name = ""
        release_date_str = ""
        release_date_iso = ""
        release_date_8digit = ""
        try:
            page_url = f"https://in.bookmyshow.com/movies/{region_slug}/{ec_clean}"
            page_resp = await s.get(page_url, headers=headers)
            if page_resp.status_code == 200:
                html = page_resp.text
                import json
                ld_matches = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.DOTALL)
                for item in ld_matches:
                    try:
                        obj = json.loads(item)
                        if obj.get("@type") == "Movie":
                            movie_name = obj.get("name", "")
                            pub = obj.get("datePublished", "")
                            if pub:
                                release_date_iso = pub
                                release_date_obj = parse_release_date(pub)
                                if release_date_obj:
                                    release_date_8digit = release_date_obj.strftime("%Y%m%d")
                                    release_date_str = release_date_obj.strftime("%b %d, %Y")
                                else:
                                    release_date_8digit = pub.replace("-", "")
                                    release_date_str = pub
                            break
                    except Exception:
                        pass

                if not movie_name:
                    m_title = re.search(r"<title>(.*?)(?:\s*-\s*Movie|\s*\||\s*-\s*BookMyShow)", html)
                    if m_title:
                        movie_name = m_title.group(1).strip()
        except Exception:
            pass

        if not opening_date_8digit:
            opening_date_8digit = release_date_8digit
            opening_date_iso = release_date_iso
            opening_date_str = release_date_str

        return {
            "event_code": ec_clean,
            "movie_name": movie_name or ec_clean,
            "release_date_str": release_date_str,
            "release_date_iso": release_date_iso,
            "release_date_8digit": release_date_8digit,
            "opening_date_str": opening_date_str,
            "opening_date_iso": opening_date_iso,
            "opening_date_8digit": opening_date_8digit,
            "available_dates": available_dates,
            "book_button": False,
            "options": [
                {
                    "language": "All Languages",
                    "dimension": "All Formats",
                    "event_code": "*",
                    "ref_event_code": ec_clean,
                    "label": "All Formats (*)",
                }
            ],
        }


# ─────────────────────────── Watches CRUD ────────────────────────────────────

@app.post("/watches", status_code=201)
async def create_watch(payload: WatchCreateRequest):
    if payload.interval_minutes < 1:
        raise HTTPException(status_code=400, detail="interval_minutes must be at least 1.")

    # ── Resolve URL / event info ──
    if payload.url:
        url_str = str(payload.url)
        info = extract_url_info(url_str)
        ref_event_code = info["event_code"]
        et_codes = info["et_codes"]
        language = info["language"]
        region = resolve_region(payload.region_code, payload.city or info.get("city"))
        rc = region["code"]
        city = region["name"]
    elif payload.ref_event_code:
        ref_event_code = payload.ref_event_code.strip()
        et_codes = (payload.et_codes or "*").strip()
        language = (payload.language or "english").strip().lower()
        region = resolve_region(payload.region_code, payload.city)
        rc = region["code"]
        city = region["name"]
        # Build a synthetic API URL — will be stored as job["url"]
        today_ist_code = datetime.now(IST_TZ).strftime("%Y%m%d")
        url_str = _build_bms_url_from_parts(
            ref_event_code,
            et_codes,
            language,
            (payload.start_date or "").replace("-", "") or today_ist_code,
            region_code=rc,
        )
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide either 'url' (BMS buytickets URL) or 'ref_event_code'."
        )

    # ── Dates ──
    start_date = payload.start_date
    if not start_date:
        if payload.url:
            info2 = extract_url_info(url_str)
            dc = info2.get("date_code", "")
            if dc and len(dc) == 8:
                start_date = f"{dc[:4]}-{dc[4:6]}-{dc[6:]}"
    end_date = payload.end_date or start_date

    if start_date and end_date:
        try:
            s_dt = datetime.strptime(start_date, "%Y-%m-%d")
            e_dt = datetime.strptime(end_date, "%Y-%m-%d")
            if e_dt < s_dt:
                raise ValueError("end_date cannot be earlier than start_date")
            if (e_dt - s_dt).days > 14:
                raise ValueError("Date range cannot exceed 14 days (2 weeks).")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # ── Synopsis for release date + movie name + format options ──
    synopsis = {}
    try:
        synopsis = await fetch_synopsis(ref_event_code, region_code=rc, city=city)
    except Exception as exc:
        print(f"[WARN] Synopsis fetch failed: {exc}")

    release_date_8digit = synopsis.get("release_date_8digit", "")
    movie_name = synopsis.get("movie_name", "") or payload.label

    # ── Resolve format-specific display_event_code for BookMyShow Showtimes URL ──
    display_event_code = None
    if et_codes and et_codes != "*":
        # When et_codes is a specific event code (or comma-separated list of codes, e.g. ET00526306)
        m = re.search(r"ET\d+", et_codes, re.IGNORECASE)
        if m:
            display_event_code = m.group(0).upper()
    else:
        # Wildcard "Select all" selected (et_codes == "*"):
        # Inspect the fetched synopsis options for the selected language and pick the first
        # non-wildcard format event_code (preferring one that differs from ref_event_code if multiple exist).
        options = synopsis.get("options", [])
        lang_opts = [
            opt for opt in options
            if (opt.get("language") or "").strip().lower() == language.lower()
        ] or options

        non_wildcards = [
            (opt.get("event_code") or "").strip()
            for opt in lang_opts
            if (opt.get("event_code") or "").strip() and (opt.get("event_code") or "").strip() != "*"
        ]
        # Prefer one differing from ref_event_code
        diff_codes = [c for c in non_wildcards if c.upper() != ref_event_code.upper()]
        if diff_codes:
            display_event_code = diff_codes[0]
        elif non_wildcards:
            display_event_code = non_wildcards[0]

    # If ref_event_code was provided (not legacy raw url), rebuild url_str with formatEventCode
    if payload.ref_event_code:
        today_ist_code = datetime.now(IST_TZ).strftime("%Y%m%d")
        url_str = _build_bms_url_from_parts(
            ref_event_code,
            et_codes,
            language,
            (payload.start_date or "").replace("-", "") or today_ist_code,
            format_event_code=display_event_code,
            region_code=rc,
        )

    # ── Determine initial date list to baseline ──
    initial_available_dates = synopsis.get("available_dates", [])
    doc_base = {
        "start_date": start_date,
        "end_date": end_date,
        "release_date_8digit": release_date_8digit,
        "available_dates": initial_available_dates,
    }
    date_codes_to_fetch = get_poll_date_codes(doc_base)

    if payload.include_preview and release_date_8digit and len(release_date_8digit) == 8:
        try:
            release_dt = datetime.strptime(release_date_8digit, "%Y%m%d").date()
            preview_dt = release_dt - timedelta(days=1)
            today = datetime.now(IST_TZ).date()
            preview_code = preview_dt.strftime("%Y%m%d")
            if preview_dt >= today and preview_code not in date_codes_to_fetch:
                date_codes_to_fetch = sorted(set(date_codes_to_fetch) | {preview_code})
        except ValueError:
            pass

    # ── Baseline fetch ──
    watch_id = str(uuid.uuid4())[:8]
    now_iso = datetime.now(timezone.utc).isoformat()
    cleaned_emails = [e.strip() for e in payload.emails if e and e.strip()]
    all_discovered_dates: set[str] = set(initial_available_dates)
    total_initial_venues = 0

    for i, d_code in enumerate(date_codes_to_fetch):
        if i > 0:
            await asyncio.sleep(1.0)
        try:
            initial_venues, discovered_dates = await fetch_venues_direct(
                url_str,
                date_code=d_code or None,
                max_retries=2,
                region_code=rc,
                city=city,
            )
            all_discovered_dates.update(discovered_dates)
            await record_venues_and_get_new(
                app.state.seen_col,
                watch_id,
                initial_venues,
                date_code=d_code,
                mark_notified=False,
            )
            total_initial_venues += len(initial_venues)
        except Exception as e:
            print(f"[WARN] Initial fetch for date {d_code} encountered error: {e}")

    merged_dates = sorted(all_discovered_dates | set(date_codes_to_fetch))

    doc = {
        "_id": watch_id,
        "url": url_str,
        "label": payload.label,
        "movie_name": movie_name,
        "ref_event_code": ref_event_code,
        "et_codes": et_codes,
        "language": language,
        "city": city,
        "region_code": rc,
        "interval_minutes": payload.interval_minutes,
        "start_date": start_date,
        "end_date": end_date,
        "emails": cleaned_emails,
        "active": True,
        "created_at": now_iso,
        "last_checked_at": now_iso,
        "last_error": None,
        "release_date_8digit": release_date_8digit,
        "available_dates": merged_dates,
        "dates_updated_at": now_iso,
        "alarm_enabled": False,
        "device_tokens": [],
    }

    await app.state.watches_col.insert_one(doc)

    if cleaned_emails:
        asyncio.create_task(
            send_watch_registration_email(
                emails=cleaned_emails,
                label=payload.label,
                movie_name=movie_name,
                city=city,
                start_date=start_date,
                end_date=end_date,
                url=url_str,
                initial_theatres_count=total_initial_venues,
                region_code=rc,
            )
        )

    return {**doc, "known_venue_count": total_initial_venues}


@app.get("/watches")
async def list_watches():
    watches = []
    async for doc in app.state.watches_col.find({}):
        count = await app.state.seen_col.count_documents({"watch_id": doc["_id"]})
        doc.setdefault("alarm_enabled", False)
        doc.setdefault("device_tokens", [])
        region = resolve_region(doc.get("region_code"), doc.get("city"))
        if not doc.get("city"):
            doc["city"] = region["name"]
        if not doc.get("region_code"):
            doc["region_code"] = region["code"]
        raw_emails = doc.get("emails") or doc.get("notify_emails") or []
        if isinstance(raw_emails, str):
            raw_emails = [raw_emails]
        if not raw_emails and doc.get("email"):
            raw_emails = [doc["email"]]
        doc["emails"] = [e.strip() for e in raw_emails if isinstance(e, str) and e.strip()]
        watches.append({**doc, "known_venue_count": count})
    return watches


@app.get("/watches/{watch_id}/venues")
async def list_watch_venues(watch_id: str):
    return [
        v async for v in app.state.seen_col.find({"watch_id": watch_id}, {"_id": 0})
    ]


@app.delete("/watches/{watch_id}")
async def delete_watch(watch_id: str):
    res = await app.state.watches_col.delete_one({"_id": watch_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Watch not found.")
    await app.state.seen_col.delete_many({"watch_id": watch_id})
    return {"deleted": watch_id}


# ─────────────────────── Device Registration & Alarms ─────────────────────────

@app.post("/watches/{watch_id}/devices")
async def register_watch_device(watch_id: str, payload: DeviceTokenRequest):
    token = payload.token.strip() if payload.token else ""
    if not (token.startswith("ExponentPushToken[") or token.startswith("ExpoPushToken[")):
        raise HTTPException(
            status_code=400,
            detail="Invalid push token. Token must start with 'ExponentPushToken[' or 'ExpoPushToken['.",
        )

    watch = await app.state.watches_col.find_one({"_id": watch_id})
    if not watch:
        raise HTTPException(status_code=404, detail="Watch not found.")

    await app.state.watches_col.update_one(
        {"_id": watch_id},
        {
            "$addToSet": {"device_tokens": token},
            "$set": {"alarm_enabled": True},
        },
    )

    updated_watch = await app.state.watches_col.find_one({"_id": watch_id})
    device_tokens = updated_watch.get("device_tokens", []) if updated_watch else []
    return device_tokens


@app.delete("/watches/{watch_id}/devices")
async def unregister_watch_device(watch_id: str, payload: DeviceTokenRequest):
    token = payload.token.strip() if payload.token else ""
    watch = await app.state.watches_col.find_one({"_id": watch_id})
    if not watch:
        raise HTTPException(status_code=404, detail="Watch not found.")

    await app.state.watches_col.update_one(
        {"_id": watch_id},
        {"$pull": {"device_tokens": token}},
    )

    updated_watch = await app.state.watches_col.find_one({"_id": watch_id})
    remaining_tokens = updated_watch.get("device_tokens", []) if updated_watch else []
    alarm_enabled = len(remaining_tokens) > 0

    await app.state.watches_col.update_one(
        {"_id": watch_id},
        {"$set": {"alarm_enabled": alarm_enabled}},
    )

    return {"status": "ok", "alarm_enabled": alarm_enabled, "device_tokens": remaining_tokens}


@app.post("/watches/{watch_id}/test-alarm")
async def trigger_test_alarm(watch_id: str):
    watch = await app.state.watches_col.find_one({"_id": watch_id})
    if not watch:
        raise HTTPException(status_code=404, detail="Watch not found.")

    tokens = watch.get("device_tokens", [])
    valid_tokens = [t.strip() for t in tokens if isinstance(t, str) and t.strip()]
    if not valid_tokens:
        raise HTTPException(
            status_code=400,
            detail="No devices linked to this watch.",
        )

    date_code = (
        watch.get("date_code")
        or (watch.get("available_dates", [""])[0] if watch.get("available_dates") else "")
        or ""
    )
    movie_name = watch.get("movie_name") or (watch.get("label", "").split(" - ")[0] if watch.get("label") else "")
    showtimes_url = _format_public_bms_url(
        watch.get("url", ""),
        date_code=date_code,
        movie_name=movie_name,
        region_code=watch.get("region_code"),
        city=watch.get("city"),
    )

    data = {
        "watch_id": watch_id,
        "label": watch.get("label", ""),
        "date_code": date_code,
        "venues": [
            {
                "code": "TEST",
                "name": "Test Theatre",
                "venue_code": "TEST",
                "venue_name": "Test Theatre",
            }
        ],
        "showtimes_url": showtimes_url,
    }

    title = f"Test Alarm - {watch.get('label', 'ShowDrop Watch')}"
    body = "ShowDrop test alarm notification for new theatre openings."

    ticket_response = await send_expo_alarm_push(
        tokens=valid_tokens,
        title=title,
        body=body,
        data=data,
    )
    return ticket_response


@app.get("/logs")
async def fetch_realtime_logs(limit: int = 50):
    return {"logs": get_logs(limit=limit)}
