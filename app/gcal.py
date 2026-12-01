"""Google Calendar przez OAuth (Twoje konto Google).

Dlaczego nie konto usługi: przypomnienia w Google Calendar są zapisywane dla konta, które tworzy
wydarzenie. Konto usługi ustawiłoby przypomnienia sobie, a nie Tobie.

Logowanie bez publicznego adresu: link -> zgoda Google -> przekierowanie na http://localhost
(strona się nie otworzy) -> wklejasz ten adres w panelu.
"""
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config, db, rules, settings

SCOPES = ["https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/calendar.calendarlist.readonly"]
REDIRECT = "http://localhost:8765/"


# ---------- logowanie ----------
def client_ready() -> bool:
    return Path(config.GOOGLE_CLIENT_FILE).exists()


def connected() -> bool:
    return config.DEMO or Path(config.GOOGLE_TOKEN_FILE).exists()


def _flow(code_verifier=None):
    from google_auth_oauthlib.flow import Flow
    return Flow.from_client_secrets_file(config.GOOGLE_CLIENT_FILE, scopes=SCOPES,
                                         redirect_uri=REDIRECT, code_verifier=code_verifier,
                                         autogenerate_code_verifier=code_verifier is None)


def auth_url() -> str:
    flow = _flow()
    url, state = flow.authorization_url(access_type="offline", prompt="consent")
    db.set_setting("oauth_pending", {"verifier": flow.code_verifier, "state": state})
    return url


def finish_auth(pasted_url: str) -> None:
    from urllib.parse import parse_qs, urlparse
    pending = db.get_setting("oauth_pending") or {}
    code = parse_qs(urlparse(pasted_url.strip()).query).get("code", [None])[0]
    if not code:
        raise ValueError("W wklejonym adresie nie ma parametru code=…")
    flow = _flow(pending.get("verifier"))
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    flow.fetch_token(code=code)
    Path(config.GOOGLE_TOKEN_FILE).write_text(flow.credentials.to_json())
    os.chmod(config.GOOGLE_TOKEN_FILE, 0o600)
    db.set_setting("oauth_pending", None)


def _service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(config.GOOGLE_TOKEN_FILE, SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        Path(config.GOOGLE_TOKEN_FILE).write_text(creds.to_json())
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def calendars() -> list[dict]:
    if config.DEMO:
        return [{"id": "demo", "summary": "Kalendarz rodziny (demo)"}]
    items = _service().calendarList().list().execute().get("items", [])
    return [{"id": c["id"], "summary": c.get("summary", c["id"])} for c in items
            if c.get("accessRole") in ("owner", "writer")]


def calendar_id() -> str:
    return db.get_setting("calendar_id") or config.GCAL_CALENDAR_ID


# ---------- wydarzenia ----------
def _body(p: dict, marker_only_desc: str | None = None) -> dict:
    d = date.fromisoformat(p["date"])
    body = {
        "summary": p["title"], "description": p["description"],
        "transparency": "transparent" if p["transparent"] else "opaque",
        "extendedProperties": {"private": {"librus": p["marker"]}},
    }
    if p.get("colorId"):
        body["colorId"] = p["colorId"]
    if p.get("time"):
        h, m = map(int, p["time"].split(":"))
        start = datetime(d.year, d.month, d.day, h, m)
        body["start"] = {"dateTime": start.isoformat(), "timeZone": config.TZ}
        body["end"] = {"dateTime": (start + timedelta(hours=1)).isoformat(), "timeZone": config.TZ}
    else:
        last = date.fromisoformat(p["end_date"]) if p.get("end_date") else d
        body["start"] = {"date": d.isoformat()}
        body["end"] = {"date": (last + timedelta(days=1)).isoformat()}
    if p["reminders"] is None:
        body["reminders"] = {"useDefault": True}
    else:
        body["reminders"] = {"useDefault": False,
                             "overrides": [{"method": "popup", "minutes": m} for m in p["reminders"]]}
    return body


def _day_events(svc, cal, iso: str) -> list[dict]:
    d = date.fromisoformat(iso)
    tmin = datetime(d.year, d.month, d.day) - timedelta(days=1)
    tmax = tmin + timedelta(days=3)
    return svc.events().list(calendarId=cal, timeMin=tmin.isoformat() + "Z",
                             timeMax=tmax.isoformat() + "Z", singleEvents=True,
                             maxResults=100).execute().get("items", [])


def push(ev_row) -> tuple[str, str, str]:
    """Wysyła jedno wydarzenie. Zwraca (status, gcal_id, link).
    status: sent (nowe/zaktualizowane) | merged (dołączono do ręcznego wpisu rodzica)."""
    p = json.loads(ev_row["payload"])
    if config.DEMO:
        st = "cancelled" if ev_row["action"] == "cancel" else "sent"
        return (st, ev_row["gcal_id"] or f"demo-{ev_row['key']}", "")
    svc, cal = _service(), calendar_id()
    if not cal:
        raise RuntimeError("Nie wybrano kalendarza (Ustawienia)")

    gid = ev_row["gcal_id"]
    if not gid:  # szukamy po znaczniku, potem ręcznego wpisu z tego dnia
        found = svc.events().list(calendarId=cal, privateExtendedProperty=f"librus={p['marker']}",
                                  maxResults=5).execute().get("items", [])
        if found:
            gid = found[0]["id"]
        else:
            for e in _day_events(svc, cal, p["date"]):
                start = e.get("start", {}).get("date") or e.get("start", {}).get("dateTime", "")[:10]
                if (start == p["date"] and e.get("summary", "").startswith(settings.title_prefix())
                        and "librus" not in (e.get("extendedProperties", {}).get("private", {}))
                        and rules.similar(e["summary"], p["title"])):
                    desc = (e.get("description") or "").rstrip() + f"\n\n🔗 librus:{p['marker']}"
                    svc.events().patch(calendarId=cal, eventId=e["id"], body={
                        "description": desc,
                        "extendedProperties": {"private": {"librus": p["marker"]}}}).execute()
                    return ("merged", e["id"], e.get("htmlLink", ""))

    if ev_row["action"] == "cancel" and gid:
        e = svc.events().get(calendarId=cal, eventId=gid).execute()
        title = e.get("summary", "")
        if not title.startswith("❌"):
            svc.events().patch(calendarId=cal, eventId=gid,
                               body={"summary": "❌ " + title}).execute()
        return ("cancelled", gid, e.get("htmlLink", ""))

    body = _body(p)
    if gid:
        e = svc.events().patch(calendarId=cal, eventId=gid, body=body).execute()
    else:
        e = svc.events().insert(calendarId=cal, body=body).execute()
    return ("sent", e["id"], e.get("htmlLink", ""))
