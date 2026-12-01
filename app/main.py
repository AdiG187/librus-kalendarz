"""Panel WWW + harmonogram."""
import base64
import json
import secrets
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import config, db, gcal, settings as S, sync

app = FastAPI(title="Librus → Kalendarz")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

STATUS_PL = {"proposed": "do wysłania", "sent": "w kalendarzu", "merged": "połączono z Twoim wpisem",
             "skipped": "pominięte", "cancelled": "odwołane", "error": "błąd"}
ACTION_PL = {"create": "nowe", "update": "zmiana", "cancel": "odwołanie", "update-info": "zmiana w Librusie"}
KIND_PL = {"sprawdzian": "Sprawdzian", "kartkowka": "Kartkówka", "zadanie": "Zadanie domowe",
           "wycieczka": "Wycieczka", "wydarzenie": "Wydarzenie", "wplata": "Wpłata", "zebranie": "Zebranie",
           "lektura": "Lektura", "wolne": "Dzień wolny", "przynies": "Przynieść"}


# ---------- ochrona panelu (opcjonalna) ----------
@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if config.UI_USER and config.UI_PASSWORD and request.url.path != "/health":
        h = request.headers.get("authorization", "")
        ok = False
        if h.startswith("Basic "):
            u, _, p = base64.b64decode(h[6:]).decode().partition(":")
            ok = secrets.compare_digest(u, config.UI_USER) and secrets.compare_digest(p, config.UI_PASSWORD)
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="librus"'})
    return await call_next(request)


# ---------- harmonogram ----------
def settings() -> dict:
    return {
        "mode": sync.mode(),
        "interval": int(db.get_setting("interval", config.CHECK_INTERVAL_MIN)),
        "hours": db.get_setting("hours", config.ACTIVE_HOURS),
        "calendar_id": gcal.calendar_id(),
        "calendar_name": db.get_setting("calendar_name", ""),
    }


def next_run() -> datetime | None:
    st = settings()
    a, b = (int(x) for x in st["hours"].split("-"))
    last = db.q1("SELECT started FROM runs ORDER BY id DESC LIMIT 1")
    t = datetime.fromisoformat(last["started"]) + timedelta(minutes=st["interval"]) if last else datetime.now()
    t = max(t, datetime.now().replace(second=0, microsecond=0))
    for _ in range(48 * 4):
        if a <= t.hour <= b:
            return t
        t = (t + timedelta(hours=1)).replace(minute=0)
    return None


def scheduler():
    time.sleep(5)
    while True:
        try:
            nr = next_run()
            if nr and datetime.now() >= nr:
                sync.run("harmonogram")
        except Exception as e:  # noqa: BLE001
            db.log(f"Harmonogram: {e}", "error")
        time.sleep(30)


@app.on_event("startup")
def startup():
    db.db()
    if config.DEMO:
        db.log("Tryb DEMO – dane testowe, bez Librusa i Google")
    threading.Thread(target=scheduler, daemon=True).start()


# ---------- widoki ----------
def _events(where="1=1", args=()):
    out = []
    for r in db.q(f"SELECT * FROM events WHERE {where} ORDER BY date, time", args):
        e = dict(r)
        e["p"] = json.loads(r["payload"])
        out.append(e)
    return out


def _usage():
    rows = db.q("SELECT substr(ts,1,7) m, COUNT(*) n, SUM(input_tokens) i, SUM(cache_read_tokens) c,"
                " SUM(output_tokens) o, SUM(cost_usd) cost FROM ai_calls GROUP BY m ORDER BY m DESC")
    return [dict(r) for r in rows]


@app.get("/", response_class=HTMLResponse)
def index(request: Request, tab: str = "przeglad", msg: str = ""):
    today = date.today().isoformat()
    ctx = {
        "request": request, "tab": tab, "flash": msg, "cfg": config, "st": settings(), "S": S,
        "STATUS_PL": STATUS_PL, "ACTION_PL": ACTION_PL, "KIND_PL": KIND_PL,
        "google_client": gcal.client_ready(), "google_ok": gcal.connected(),
        "student": db.get_setting("student", {}), "last_ok": db.get_setting("last_ok"),
        "next_run": next_run(), "running": sync.RUN_LOCK.locked(),
        "runs": [dict(r) | {"s": _safe_json(r["summary"])} for r in
                 db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 30")],
        "counts": {r["status"]: r["c"] for r in db.q("SELECT status, COUNT(*) c FROM events GROUP BY status")},
        "upcoming": _events("date>=? AND status IN ('sent','merged','proposed')", (today,))[:8],
    }
    if tab == "kalendarz":
        groups = defaultdict(list)
        for e in _events("date>=?", ((date.today() - timedelta(days=14)).isoformat(),)):
            groups[e["status"]].append(e)
        ctx["groups"] = groups
    if tab == "librus":
        ctx["items"] = [dict(r) | {"raw": json.loads(r["raw"])} for r in
                        db.q("SELECT * FROM items ORDER BY date DESC LIMIT 200")]
        ctx["ev_by_source"] = {r["source"]: dict(r) for r in db.q("SELECT key, source, status FROM events")}
    if tab == "wiadomosci":
        ctx["messages"] = [dict(r) | {"ai": _safe_json(r["ai_result"])} for r in
                           db.q("SELECT * FROM messages ORDER BY first_seen DESC LIMIT 100")]
    if tab == "nadawcy":
        ctx["senders"] = [dict(r) for r in db.q("SELECT * FROM senders ORDER BY allowed DESC, name")]
    if tab == "zuzycie":
        ctx["usage"] = _usage()
        ctx["calls"] = [dict(r) for r in db.q("SELECT * FROM ai_calls ORDER BY id DESC LIMIT 50")]
    if tab == "log":
        ctx["log"] = [dict(r) for r in db.q("SELECT * FROM log ORDER BY id DESC LIMIT 300")]
    if tab == "ustawienia" and gcal.connected() and not config.DEMO:
        try:
            ctx["calendars"] = gcal.calendars()
        except Exception as e:  # noqa: BLE001
            ctx["calendars_error"] = str(e)
    if tab == "ustawienia" and config.DEMO:
        ctx["calendars"] = gcal.calendars()
    return templates.TemplateResponse(request, "index.html", ctx)


def _safe_json(s):
    try:
        return json.loads(s) if s else {}
    except Exception:  # noqa: BLE001
        return {"text": s}


def back(tab: str, msg: str = ""):
    from urllib.parse import quote
    return RedirectResponse(f"/?tab={tab}&msg={quote(msg)}", status_code=303)


# ---------- akcje ----------
@app.post("/run")
def run_now():
    threading.Thread(target=sync.run, args=("ręcznie",), daemon=True).start()
    return back("przeglad", "Sprawdzanie uruchomione – odśwież za chwilę.")


@app.post("/event/send")
def ev_send(key: str = Form(...)):
    sync.send_event(key)
    return back("kalendarz", "Wysłano.")


@app.post("/event/send-all")
def ev_send_all():
    n = sync.send_all_proposed()
    return back("kalendarz", f"Wysłano {n} wpisów.")


@app.post("/event/skip")
def ev_skip(key: str = Form(...)):
    db.x("UPDATE events SET status='skipped', updated_at=? WHERE key=?", (db.now(), key))
    return back("kalendarz", "Pominięto – nie trafi do kalendarza.")


@app.post("/event/restore")
def ev_restore(key: str = Form(...)):
    db.x("UPDATE events SET status='proposed', updated_at=? WHERE key=?", (db.now(), key))
    return back("kalendarz", "Przywrócono do wysłania.")


@app.post("/sender/toggle")
def sender_toggle(name: str = Form(...)):
    r = db.q1("SELECT allowed FROM senders WHERE name=?", (name,))
    if r:
        new = 0 if r["allowed"] else 1
        db.x("UPDATE senders SET allowed=?, manual=1, updated_at=? WHERE name=?", (new, db.now(), name))
        _recheck_messages()
    return back("nadawcy")


@app.post("/sender/add")
def sender_add(name: str = Form(...)):
    sync.add_sender(name, "ręcznie")
    db.x("UPDATE senders SET allowed=1, manual=1 WHERE name=?", (sync._norm(name),))
    _recheck_messages()
    return back("nadawcy", f"Dodano: {name}")


@app.post("/message/allow-author")
def msg_allow_author(href: str = Form(...)):
    m = db.q1("SELECT author FROM messages WHERE href=?", (href,))
    if m:
        sync.add_sender(m["author"], "ręcznie")
        name = sync._norm(m["author"])
        for r in db.q("SELECT name FROM senders"):
            if sync._surname_set(r["name"]) == sync._surname_set(name):
                db.x("UPDATE senders SET allowed=1, manual=1 WHERE name=?", (r["name"],))
        _recheck_messages()
    return back("wiadomosci", "Nadawca dozwolony – wiadomość zostanie przetworzona przy najbliższym sprawdzeniu.")


@app.post("/message/retry")
def msg_retry(href: str = Form(...)):
    db.x("UPDATE messages SET processed=0, allowed=1 WHERE href=?", (href,))
    return back("wiadomosci", "Wiadomość zostanie przetworzona przy najbliższym sprawdzeniu.")


def _recheck_messages():
    for m in db.q("SELECT href, author, allowed, processed FROM messages"):
        ok = sync.sender_allowed(m["author"])
        if ok and not m["allowed"] and m["processed"] == 2:
            db.x("UPDATE messages SET allowed=1, processed=0 WHERE href=?", (m["href"],))
        elif not ok and m["allowed"] and m["processed"] == 0:
            db.x("UPDATE messages SET allowed=0, processed=2 WHERE href=?", (m["href"],))


@app.post("/settings")
def save_settings(mode: str = Form(...), interval: int = Form(...), hours: str = Form(...),
                  calendar: str = Form("")):
    db.set_setting("mode", "auto" if mode == "auto" else "review")
    db.set_setting("interval", max(15, min(interval, 720)))
    if "-" in hours:
        db.set_setting("hours", hours.replace(" ", ""))
    if calendar:
        cid, _, name = calendar.partition("|")
        db.set_setting("calendar_id", cid)
        db.set_setting("calendar_name", name)
    return back("ustawienia", "Zapisano.")


@app.post("/settings/profile")
async def save_profile(request: Request):
    form = dict(await request.form())
    S.save(form)
    return back("ustawienia", "Zapisano dane i wygląd wpisów. Zmiany obejmą nowe i zmienione wpisy.")


@app.post("/google/client")
async def google_client(file: UploadFile = File(...)):
    data = await file.read()
    try:
        j = json.loads(data)
        assert "installed" in j or "web" in j
    except Exception:  # noqa: BLE001
        return back("ustawienia", "To nie jest plik klienta OAuth z Google Cloud (JSON).")
    Path(config.GOOGLE_CLIENT_FILE).write_bytes(data)
    return back("ustawienia", "Plik klienta zapisany. Teraz „Połącz z Google”.")


@app.get("/google/auth")
def google_auth():
    return RedirectResponse(gcal.auth_url())


@app.post("/google/finish")
def google_finish(url: str = Form(...)):
    try:
        gcal.finish_auth(url)
    except Exception as e:  # noqa: BLE001
        return back("ustawienia", f"Nie udało się: {e}")
    return back("ustawienia", "Połączono z Google. Wybierz kalendarz poniżej.")


@app.get("/debug/sso", response_class=HTMLResponse)
def debug_sso(i: int = -1):
    """Podgląd stron z ostatniego logowania przez VULCAN (bez haseł) – do diagnozy."""
    from html import escape
    from .sso import DEBUG
    if 0 <= i < len(DEBUG):
        return "<pre style='white-space:pre-wrap'>" + escape(DEBUG[i]["html"]) + "</pre>"
    rows = "".join(f"<li><a href='/debug/sso?i={n}'>{n}. {escape(d['note'])} – {d['status']} {escape(d['url'])}</a>"
                   f" ciasteczka: {escape(', '.join(d['cookies']))}</li>" for n, d in enumerate(DEBUG))
    return f"<h3>Ostatnie logowanie SSO</h3><ol>{rows or 'brak – uruchom sprawdzanie'}</ol>"


@app.get("/health")
def health():
    return {"ok": True, "last_ok": db.get_setting("last_ok")}
