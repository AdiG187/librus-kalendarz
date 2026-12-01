"""Claude czyta TYLKO nowe wiadomości od nauczycieli dziecka i wyciąga z nich terminy (JSON).
Terminarz i zadania domowe są przetwarzane regułami – bez Claude.
"""
import json
import os
import re
import subprocess
from datetime import date

from . import config, db, settings

SYSTEM = """Jesteś asystentem rodzica. Z wiadomości od nauczyciela (szkoła podstawowa, Librus) wyciągasz
TYLKO konkretne terminy, które rodzic powinien mieć w kalendarzu. Odpowiadasz wyłącznie JSON-em:
{"events": [{"type": "...", "date": "YYYY-MM-DD", "time": "HH:MM lub pusty", "name": "krótka nazwa",
             "amount": "np. 15 zł lub pusty", "details": ["krótkie punkty: co przynieść, gdzie, zakres"]}],
 "summary": "1 zdanie po polsku: o czym jest wiadomość"}
type: sprawdzian | kartkowka | zadanie | wycieczka | wydarzenie | wplata | zebranie | lektura | wolne | przynies
Zasady:
- Data bez roku -> najbliższy przyszły termin względem daty wiadomości.
- "Do dnia X" (wpłata, oddanie zgody) -> wydarzenie w dniu X.
- Wpłata -> type "wplata", name np. "Mikołajki: 15 zł".
- Jedno zdarzenie z kilkoma rzeczami do przyniesienia -> jedno wydarzenie, rzeczy w details.
- Bez konkretnej daty -> nie twórz wydarzenia. Brak terminów -> "events": [].
- name bez prefiksu dziecka; przy type wydarzenie/wycieczka/przynies możesz dodać na końcu JEDNO pasujące emoji (np. 🎅 📸 🧚). Nie wymyślaj niczego, czego nie ma w wiadomości."""


def _prompt(msg: dict, content: str) -> str:
    return (f"Dzisiaj: {date.today().isoformat()}\nKlasa: {settings.get('class_name') or '—'}\n"
            f"Od: {msg['author']}\nData wiadomości: {msg['date']}\nTemat: {msg['title']}\n\n"
            f"Treść:\n{content[:6000]}")


def _parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"Brak JSON w odpowiedzi: {text[:200]}")
    data = json.loads(m.group())
    data.setdefault("events", [])
    return data


def _record(href, backend, model, usage, cost, ok, note=""):
    db.x("INSERT INTO ai_calls (ts, backend, model, message_href, input_tokens, cache_read_tokens,"
         " output_tokens, cost_usd, ok, note) VALUES (?,?,?,?,?,?,?,?,?,?)",
         (db.now(), backend, model, href,
          (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0),
          usage.get("cache_read_input_tokens", 0), usage.get("output_tokens", 0), cost, int(ok), note))


def _cli(msg, content) -> dict:
    cmd = ["claude", "-p", _prompt(msg, content), "--model", config.AI_MODEL,
           "--output-format", "json", "--max-turns", "1",
           "--system-prompt", SYSTEM, "--tools", ""]   # bez narzędzi – sama odpowiedź JSON
    env = dict(os.environ, HOME=f"{config.DATA_DIR}/claude-home")
    os.makedirs(env["HOME"], exist_ok=True)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=240, env=env,
                       cwd=env["HOME"])
    if r.returncode != 0 and not r.stdout:
        raise RuntimeError((r.stderr or "claude zakończył się błędem")[-400:])
    out = json.loads(r.stdout)
    usage = out.get("usage", {})
    cost = out.get("total_cost_usd") or 0
    if out.get("is_error"):
        _record(msg["href"], "cli", config.AI_MODEL, usage, cost, False, str(out.get("result"))[:300])
        raise RuntimeError(str(out.get("result"))[:300])
    data = _parse(out.get("result", ""))
    _record(msg["href"], "cli", config.AI_MODEL, usage, cost, True)
    return data


def _api(msg, content) -> dict:
    import anthropic
    model = {"sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5",
             "opus": "claude-opus-5-5"}.get(config.AI_MODEL, config.AI_MODEL)
    client = anthropic.Anthropic()
    resp = client.messages.create(model=model, max_tokens=1500, system=SYSTEM,
                                  messages=[{"role": "user", "content": _prompt(msg, content)}])
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
    data = _parse(text)
    _record(msg["href"], "api", model, usage, None, True)
    return data


def _demo(msg, content) -> dict:
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", content)
    events = []
    if len(dates) >= 2:
        events = [
            {"type": "wydarzenie", "date": dates[0], "name": "Mikołajki klasowe 🎅",
             "details": ["Przynieść czerwoną czapkę"]},
            {"type": "wplata", "date": dates[1], "name": "Mikołajki: 15 zł", "amount": "15 zł",
             "details": ["Oddać wychowawczyni"]},
        ]
    _record(msg["href"], "demo", "demo", {"input_tokens": 0, "output_tokens": 0}, 0, True)
    return {"events": events, "summary": "Mikołajki klasowe i wpłata 15 zł."}


def extract(msg: dict, content: str) -> dict:
    if config.DEMO:
        return _demo(msg, content)
    if config.AI_BACKEND == "api":
        return _api(msg, content)
    if config.AI_BACKEND == "cli":
        return _cli(msg, content)
    return {"events": [], "summary": "(Claude wyłączony – AI_BACKEND=off)"}
