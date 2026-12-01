"""Jeden przebieg: Librus -> baza -> propozycje wpisów -> (tryb auto) kalendarz."""
import json
import re
import threading
from datetime import date, timedelta

from . import ai, config, db, gcal, librus, rules, settings

RUN_LOCK = threading.Lock()


def mode() -> str:
    return db.get_setting("mode", config.MODE)


# ---------- nadawcy ----------
def _norm(name: str) -> str:
    name = re.sub(r"\(.*?\)", "", name or "")
    return re.sub(r"\s+", " ", name).strip()


def _surname_set(name: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż-]{3,}", name)}


def add_sender(name: str, source: str) -> None:
    name = _norm(name)
    if not name or name.lower() == "unknown":
        return
    # ta sama osoba zapisana jako "Imię Nazwisko" i "Nazwisko Imię"
    for r in db.q("SELECT name FROM senders"):
        if _surname_set(r["name"]) == _surname_set(name):
            return
    db.x("INSERT OR IGNORE INTO senders (name, source, allowed, manual, updated_at) VALUES (?,?,1,0,?)",
         (name, source, db.now()))


def sender_allowed(author: str) -> bool:
    words = _surname_set(_norm(author))
    for r in db.q("SELECT name, allowed FROM senders"):
        s = _surname_set(r["name"])
        if s and s <= words:
            return bool(r["allowed"])
    return False


# ---------- wydarzenia ----------
def upsert_event(key: str, source: str, payload: dict | None, summary: dict) -> None:
    """Zapisuje propozycję. Nowe -> create, zmienione -> update, payload None -> cancel."""
    row = db.q1("SELECT * FROM events WHERE key=?", (key,))
    if payload is None:
        if row and row["status"] not in ("cancelled", "skipped"):
            if row["gcal_id"]:
                db.x("UPDATE events SET status='proposed', action='cancel', updated_at=? WHERE key=?",
                     (db.now(), key))
                summary["cancel"] += 1
            else:
                db.x("UPDATE events SET status='cancelled', action='cancel', updated_at=? WHERE key=?",
                     (db.now(), key))
        return
    h = rules.payload_hash(payload)
    if row is None:
        db.x("INSERT INTO events (key, source, date, time, kind, payload, hash, status, action,"
             " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
             (key, source, payload["date"], payload["time"], payload["kind"],
              json.dumps(payload, ensure_ascii=False), h, "proposed", "create", db.now(), db.now()))
        summary["new"] += 1
    elif row["hash"] != h:
        if row["status"] == "skipped":
            new_status, action = "skipped", row["action"]
        elif row["status"] == "merged":
            # ręczny wpis rodzica – nie nadpisujemy, tylko pokazujemy zmianę w panelu
            new_status, action = "merged", "update-info"
        elif row["gcal_id"]:
            new_status, action = "proposed", "update"
        else:
            new_status, action = "proposed", "create"
        db.x("UPDATE events SET payload=?, hash=?, date=?, time=?, kind=?, status=?, action=?, updated_at=?"
             " WHERE key=?", (json.dumps(payload, ensure_ascii=False), h, payload["date"],
                              payload["time"], payload["kind"], new_status, action, db.now(), key))
        summary["changed"] += 1


def _is_duplicate_of_agenda(p: dict) -> bool:
    for r in db.q("SELECT payload FROM events WHERE date=? AND key NOT LIKE 'msg:%' "
                  "AND status!='cancelled'", (p["date"],)):
        if rules.similar(json.loads(r["payload"])["title"], p["title"]):
            return True
    return False


def send_event(key: str) -> None:
    row = db.q1("SELECT * FROM events WHERE key=?", (key,))
    if not row:
        return
    try:
        status, gid, link = gcal.push(row)
        db.x("UPDATE events SET status=?, gcal_id=?, gcal_link=COALESCE(NULLIF(?,''), gcal_link),"
             " error=NULL, sent_at=?, updated_at=? WHERE key=?",
             (status, gid, link, db.now(), db.now(), key))
        db.log(f"Kalendarz: {status} – {json.loads(row['payload'])['title']}")
    except Exception as e:  # noqa: BLE001
        db.x("UPDATE events SET status='error', error=?, updated_at=? WHERE key=?",
             (str(e)[:500], db.now(), key))
        db.log(f"Błąd wysyłki {key}: {e}", "error")


def send_all_proposed() -> int:
    rows = db.q("SELECT key FROM events WHERE status IN ('proposed','error') ORDER BY date")
    for r in rows:
        send_event(r["key"])
    return len(rows)


# ---------- przebieg ----------
def cleanup_demo() -> None:
    """Usuwa przykładowe dane z trybu DEMO po przejściu na prawdziwy Librus."""
    if config.DEMO or db.get_setting("demo_cleaned"):
        return
    demo_items = ["agenda:a1", "agenda:a2", "agenda:a3", "agenda:a4", "agenda:a5", "homework:h1"]
    for k in demo_items:
        db.x("DELETE FROM items WHERE id=?", (k,))
        db.x("DELETE FROM events WHERE key=? AND (gcal_id IS NULL OR gcal_id LIKE 'demo-%')", (k,))
    db.x("DELETE FROM events WHERE key LIKE 'msg:m1:%' OR key LIKE 'msg:m2:%'")
    db.x("DELETE FROM messages WHERE href IN ('m1','m2')")
    db.x("DELETE FROM ai_calls WHERE backend='demo'")
    db.x("DELETE FROM senders WHERE name IN ('Anna Kowalska','Jan Nowak','Anna Wiśniewska','Piotr Zieliński') "
         "AND manual=0")
    db.set_setting("demo_cleaned", True)
    db.log("Usunięto przykładowe dane z trybu DEMO")


def run(trigger: str = "harmonogram") -> dict:
    if not RUN_LOCK.acquire(blocking=False):
        return {"busy": True}
    run_id = db.x("INSERT INTO runs (started, trigger, ok) VALUES (?,?,0)", (db.now(), trigger))
    s = {"new": 0, "changed": 0, "cancel": 0, "messages_new": 0, "messages_read": 0,
         "ai_calls": 0, "sent": 0, "errors": 0}
    try:
        cleanup_demo()
        src = librus.source()
        today = date.today()
        d_to = today + timedelta(days=settings.get("lookahead_days"))

        # wychowawca + uczeń
        try:
            st = src.student()
            db.set_setting("student", st)
            add_sender(st.get("tutor", ""), "wychowawca")
        except Exception as e:  # noqa: BLE001
            db.log(f"Dane ucznia: {e}", "warn")
        add_sender(settings.get("tutor"), "wychowawca")

        # Terminarz + zadania
        fetched = {}
        agenda = src.agenda(today, d_to)
        free = [it for it in agenda if rules.agenda_kind(it) == "wolne"]
        for g in rules.free_days(free):            # przerwa świąteczna itp. = jeden wpis kilkudniowy
            upsert_event(g["key"], g["key"], g["payload"], s)
        free_keys = {it["key"] for it in free}
        for kind, items in (("agenda", agenda), ("homework", src.homework(today, d_to))):
            for it in items:
                iid = f"{kind}:{it['key']}"
                fetched[iid] = it
                if kind == "agenda" and it["key"] in free_keys:
                    payload = None                     # już w zgrupowanym wpisie „dzień wolny”
                else:
                    payload = rules.from_agenda(it) if kind == "agenda" else rules.from_homework(it)
                if it.get("teacher") and payload:   # bez nauczycieli z zastępstw
                    add_sender(it["teacher"], "terminarz" if kind == "agenda" else "zadania")
                summary_txt = (f"{it.get('subject') or it.get('lesson', '')} – "
                               f"{it.get('title') or it.get('topic', '')}").strip(" –")
                h = rules.payload_hash(it)
                old = db.q1("SELECT hash FROM items WHERE id=?", (iid,))
                if old is None:
                    db.x("INSERT INTO items (id, kind, date, summary, raw, hash, status, first_seen, last_seen)"
                         " VALUES (?,?,?,?,?,?,'active',?,?)",
                         (iid, kind, it["date"], summary_txt, json.dumps(it, ensure_ascii=False), h,
                          db.now(), db.now()))
                else:
                    db.x("UPDATE items SET date=?, summary=?, raw=?, hash=?, status='active', last_seen=?"
                         " WHERE id=?", (it["date"], summary_txt, json.dumps(it, ensure_ascii=False), h,
                                         db.now(), iid))
                if payload:
                    upsert_event(iid, iid, payload, s)
                elif db.q1("SELECT 1 FROM events WHERE key=?", (iid,)):
                    upsert_event(iid, iid, None, s)      # reguła zmieniła zdanie (np. nieobecność nauczyciela)

        # zniknęły z Librusa (w oknie czasowym) -> odwołane
        for r in db.q("SELECT id FROM items WHERE status='active' AND date>=? AND date<=?",
                      (today.isoformat(), d_to.isoformat())):
            if r["id"] not in fetched:
                db.x("UPDATE items SET status='gone', last_seen=? WHERE id=?", (db.now(), r["id"]))
                upsert_event(r["id"], r["id"], None, s)

        # wiadomości
        for m in src.messages():
            if db.q1("SELECT 1 FROM messages WHERE href=?", (m["href"],)):
                continue
            allowed = sender_allowed(m["author"])
            db.x("INSERT INTO messages (href, author, title, date, allowed, processed, first_seen)"
                 " VALUES (?,?,?,?,?,?,?)", (m["href"], m["author"], m["title"], m["date"],
                                             int(allowed), 0 if allowed else 2, db.now()))
            s["messages_new"] += 1

        # wiadomości z błędem (np. zły token Claude) – ponowna próba raz na 12 h
        from datetime import datetime as _dt
        last = db.get_setting("errors_retry_at")
        if not last or (_dt.now() - _dt.fromisoformat(last)).total_seconds() > 12 * 3600:
            db.x("UPDATE messages SET processed=0 WHERE processed=3")
            db.set_setting("errors_retry_at", db.now())
        max_age = settings.get("messages_max_age_days")
        cutoff = (today - timedelta(days=max_age)).isoformat()
        for m in db.q("SELECT * FROM messages WHERE allowed=1 AND processed=0 ORDER BY first_seen"):
            if (m["date"] or "")[:10] and (m["date"] or "")[:10] < cutoff:
                # stara wiadomość – nie czytamy i nie wysyłamy do Claude
                db.x("UPDATE messages SET processed=2, ai_result=? WHERE href=?",
                     (json.dumps({"summary": f"Pominięta – starsza niż {max_age} dni"},
                                 ensure_ascii=False), m["href"]))
                continue
            process_message(src, dict(m), s)

        if mode() == "auto":
            s["sent"] = send_all_proposed()
        s["errors"] = db.q1("SELECT COUNT(*) c FROM events WHERE status='error'")["c"]
        db.x("UPDATE runs SET finished=?, ok=1, summary=? WHERE id=?",
             (db.now(), json.dumps(s, ensure_ascii=False), run_id))
        db.log(f"Przebieg OK ({trigger}): {s}")
        db.set_setting("last_ok", db.now())
    except Exception as e:  # noqa: BLE001
        db.x("UPDATE runs SET finished=?, ok=0, summary=? WHERE id=?", (db.now(), str(e)[:500], run_id))
        db.log(f"Przebieg nieudany ({trigger}): {e}", "error")
        s["error"] = str(e)
    finally:
        RUN_LOCK.release()
    return s


def process_message(src, m: dict, s: dict) -> None:
    try:
        if not m.get("content"):
            content = src.message_content(m["href"])   # oznacza jako przeczytaną w Librusie
            db.x("UPDATE messages SET content=?, fetched_at=? WHERE href=?",
                 (content, db.now(), m["href"]))
            s["messages_read"] += 1
        else:
            content = m["content"]
        result = ai.extract(m, content)
        s["ai_calls"] += 1
        for n, ev in enumerate(result.get("events", [])):
            p = rules.from_ai(ev, m["href"], n, _norm(m["author"]))
            if p is None:
                continue
            if _is_duplicate_of_agenda(p):
                result.setdefault("duplicates", []).append(p["title"])
                continue
            upsert_event(f"msg:{m['href']}:{n}", f"msg:{m['href']}", p, s)
        db.x("UPDATE messages SET processed=1, ai_result=? WHERE href=?",
             (json.dumps(result, ensure_ascii=False), m["href"]))
    except Exception as e:  # noqa: BLE001
        db.log(f"Wiadomość „{m['title']}”: {e}", "error")
        # processed=3: błąd – bez ponawiania co godzinę (koszt); ponowienie przyciskiem w panelu
        db.x("UPDATE messages SET processed=3, ai_result=? WHERE href=?",
             (json.dumps({"error": str(e)[:400]}, ensure_ascii=False), m["href"]))
