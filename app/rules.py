"""Reguły: z pozycji Librusa robią wpis do kalendarza.

Tytuł:  "<PREFIKS> – Sprawdzian: Matematyka 📝"   (prefiks z Ustawień, może być pusty)
Opis:   "📝 SPRAWDZIAN – 3 grudnia\nSzkoła, klasa <klasa>\n\n- szczegóły\n\n🔗 librus:agenda:123"
Całodniowe, „wolny”; kolor i przypomnienia wg Ustawień.
"""
import hashlib
import json
import re
from datetime import date

from . import settings

MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca",
          "sierpnia", "września", "października", "listopada", "grudnia"]

# rodzaj: (etykieta w tytule, NAPIS W OPISIE, emoji, przypomnienia popup [min przed])
# całodniowe: 420 = dzień wcześniej 17:00, 900 = dzień wcześniej 9:00, 2340 = 2 dni wcześniej 9:00
KINDS = {
    "sprawdzian": ("Sprawdzian", "SPRAWDZIAN", "📝", [2340, 420]),
    "kartkowka": ("Kartkówka", "KARTKÓWKA", "📝", [420]),
    "zadanie": ("Zadanie", "ZADANIE DOMOWE", "✏️", [420]),
    "wycieczka": ("", "WYCIECZKA", "🚌", [900]),
    "wydarzenie": ("", "WYDARZENIE", "🎒", [900]),
    "wplata": ("", "WPŁATA", "💰", [2340, 420]),
    "zebranie": ("", "ZEBRANIE", "👥", [1440, 45]),   # wydarzenie z godziną
    "lektura": ("Lektura", "LEKTURA", "📖", None),       # None = domyślne przypomnienia
    "wolne": ("", "DZIEŃ WOLNY", "🏖️", None),
    "przynies": ("", "PRZYNIEŚĆ", "🎒", [900]),
}

SKIP = ("zastępstw", "nieobecność nauczyciela", "nieobecnosc nauczyciela", "odwołane zajęcia",
        "przesunięcie", "zmiana sali")


def nice_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {MONTHS[d.month - 1]}"


def classify(text: str) -> str | None:
    t = text.lower()
    if any(s in t for s in SKIP) or t.startswith("nieobecność"):
        return None
    if "kartków" in t or "kartkow" in t:
        return "kartkowka"
    if "sprawdzian" in t or "praca klasowa" in t or re.search(r"\btest\b", t):
        return "sprawdzian"
    if re.search(r"dzie[ńn] wolny|dni wolne|wolne od zaj|przerwa świąteczna|przerwa wiosenna|ferie|"
                 r"boże narodzenie|wielkanoc|święto|dzień edukacji narodowej", t):
        return "wolne"
    if "zebrani" in t or "wywiadówk" in t or "konsultacj" in t:
        return "zebranie"
    if "lektur" in t:
        return "lektura"
    if "wycieczk" in t or "wyjści" in t or "wyjazd" in t:
        return "wycieczka"
    return "wydarzenie"


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip(" -–,.")


def _ends_with_emoji(s: str) -> bool:
    s = (s or "").rstrip().rstrip("\ufe0f")
    return bool(s) and ord(s[-1]) >= 0x2600


def clean_free_name(name: str) -> str:
    """'Zimowa przerwa świąteczna: PSP' -> 'Zimowa przerwa świąteczna' (skrót szkoły na końcu)."""
    return re.sub(r"\s*:\s*[A-ZĄĆĘŁŃÓŚŹŻ0-9 .]{2,8}$", "", name or "").strip()


def build(kind: str, iso_date: str, name: str, details: list[str], marker: str,
          time: str = "", end_date: str = "") -> dict:
    label, caps, emoji, _ = KINDS[kind]
    reminders = settings.reminders(kind)
    P = settings.title_prefix()                # "ZOSIA – " albo ""
    name = _clean(name)
    if kind in ("sprawdzian", "kartkowka", "zadanie"):
        title = f"{P}{label}: {name} {emoji}" if name else f"{P}{label} {emoji}"
    elif kind == "lektura":
        title = f"{P}Lektura: {name} {emoji}"
    elif kind == "zebranie":
        title = f"{P}{name or 'Zebranie'}" + (f" ({time})" if time else "") + f" {emoji}"
    elif kind == "wolne":
        title = f"{P}{name or 'Dzień wolny od zajęć'} {emoji}"
    elif kind == "wplata":
        title = f"{P}{name}"            # np. „Wycieczka: 1. rata 150 zł” – bez emoji
    elif _ends_with_emoji(name):
        title = f"{P}{name}"            # emoji dobrane do treści (🎅, 🧚, 📸…)
    else:
        title = f"{P}{name} {emoji}"

    span = nice_date(iso_date) + (f" – {nice_date(end_date)}" if end_date and end_date != iso_date else "")
    lines = [f"{emoji} {caps} – {span}" + (f", {time}" if time else ""),
             settings.description_line(), ""]
    lines += [f"- {_clean(d)}" for d in details if _clean(d)]
    lines += ["", f"🔗 librus:{marker}"]

    payload = {
        "title": title, "description": "\n".join(lines).replace("\n\n\n", "\n\n"),
        "date": iso_date, "time": time if kind == "zebranie" else "",
        "end_date": end_date if end_date and end_date != iso_date else "",
        "reminders": reminders, "colorId": settings.get("color_id"),
        "transparent": not (kind == "zebranie" and time),
        "marker": marker, "kind": kind,
    }
    return payload


def payload_hash(p: dict) -> str:
    return hashlib.sha1(json.dumps(p, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def agenda_kind(it: dict) -> str | None:
    if (it.get("subject") or "").lower().startswith("nieobecność"):
        return None
    return classify(" ".join([it["subject"], it["title"], it["description"], " ".join(it["data"].values())]))


def free_days(items: list[dict]) -> list[dict]:
    """Łączy kolejne dni wolne (przerwa ≤ 3 dni, np. weekend) w jeden wpis kilkudniowy.
    Np. przerwa świąteczna 23–31.12 z Bożym Narodzeniem w środku = jeden wpis."""
    from collections import Counter
    from datetime import date as _d
    groups = []
    for it in sorted(items, key=lambda x: x["date"]):
        name = clean_free_name(it["title"] or it["subject"])
        g = groups[-1] if groups else None
        if g and (_d.fromisoformat(it["date"]) - _d.fromisoformat(g["end"])).days <= 3:
            g["end"] = it["date"]
            g["names"].append(name)
        else:
            groups.append({"start": it["date"], "end": it["date"], "names": [name]})
    out = []
    for g in groups:
        name = Counter(g["names"]).most_common(1)[0][0]
        others = [n for n in dict.fromkeys(g["names"]) if n != name]
        details = ["Dni wolne od zajęć dydaktycznych"] + ([f"W tym: {', '.join(others)}"] if others else [])
        marker = f"agenda:wolne:{g['start']}"
        out.append({"key": marker, "payload": build("wolne", g["start"], name, details, marker, end_date=g["end"])})
    return out


def from_agenda(it: dict) -> dict | None:
    kind = agenda_kind(it)
    if kind is None:
        return None
    subject = it["subject"] if it["subject"] and not it["subject"].isdigit() else ""
    details = []
    if kind in ("sprawdzian", "kartkowka"):
        name = subject or it["title"]
        if it["description"]:
            details.append(f"Zakres: {it['description']}")
    else:
        name = it["title"] if it["title"].lower() not in ("", subject.lower()) else subject
        if subject and subject != name:
            details.append(f"Przedmiot: {subject}")
        if it["description"]:
            details.append(it["description"])
    if it.get("lesson_no") and it["lesson_no"] not in ("0", "unknown"):
        details.append(f"Lekcja nr {it['lesson_no']}")
    if it["teacher"]:
        details.append(f"Nauczyciel: {it['teacher']}")
    time = it["hour"] if kind == "zebranie" and re.match(r"\d{1,2}:\d{2}", it["hour"] or "") else ""
    return build(kind, it["date"], name, details, f"agenda:{it['key']}", time)


def from_homework(h: dict) -> dict:
    details = [f"Temat: {h['topic']}"]
    if h["category"]:
        details.append(f"Kategoria: {h['category']}")
    if h["given"]:
        details.append(f"Zadane: {nice_date(h['given'])}")
    if h["teacher"]:
        details.append(f"Nauczyciel: {h['teacher']}")
    return build("zadanie", h["date"], h["lesson"], details, f"homework:{h['key']}")


def from_ai(ev: dict, href: str, n: int, author: str) -> dict | None:
    kind = ev.get("type", "wydarzenie")
    if kind not in KINDS:
        kind = "wydarzenie"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ev.get("date", "")):
        return None
    details = list(ev.get("details") or [])
    if ev.get("amount"):
        details.insert(0, f"Kwota: {ev['amount']}")
    details.append(f"Wiadomość od: {author}")
    time = ev.get("time") or ""
    if not re.fullmatch(r"\d{1,2}:\d{2}", time):
        time = ""
    if time and kind != "zebranie":
        details.insert(0, f"Godzina: {time}")
    return build(kind, ev["date"], ev.get("name", ""), details, f"msg:{href}:{n}", time)


def similar(a: str, b: str) -> bool:
    """Czy dwa tytuły opisują to samo (wpis dodany ręcznie vs wpis z Librusa)."""
    def words(s):
        pre = settings.get("child_prefix")
        if pre:
            s = re.sub(rf"^{re.escape(pre.lower())}\s*–\s*", "", s.lower())
        s = s.lower()
        return {w[:6] for w in re.findall(r"[a-ząćęłńóśźż]{4,}", s)}
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.5
