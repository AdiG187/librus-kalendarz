"""Ustawienia edytowane w panelu (zakładka Ustawienia).

Kolejność: wartość zapisana w panelu → zmienna środowiskowa (docker-compose) → wartość domyślna.
Dzięki temu repozytorium nie zawiera żadnych danych konkretnej rodziny.
"""
from . import config, db

# kolory wydarzeń Google Calendar (colorId)
COLORS = {
    "": "kolor kalendarza", "1": "Lawenda", "2": "Szałwia", "3": "Winogrono", "4": "Flaming",
    "5": "Banan", "6": "Mandarynka", "7": "Paw", "8": "Grafit", "9": "Borówka", "10": "Bazylia",
    "11": "Pomidor",
}

# rodzaje wpisów i ich domyślne przypomnienia (minuty przed początkiem dnia wydarzenia)
# całodniowe: 420 = dzień wcześniej 17:00, 900 = dzień wcześniej 9:00, 2340 = 2 dni wcześniej 9:00
REMINDER_KINDS = {
    "sprawdzian": ("Sprawdzian", "2340,420"),
    "kartkowka": ("Kartkówka", "420"),
    "zadanie": ("Zadanie domowe", "420"),
    "wycieczka": ("Wycieczka / wyjście", "900"),
    "wydarzenie": ("Wydarzenie", "900"),
    "wplata": ("Wpłata", "2340,420"),
    "zebranie": ("Zebranie (z godziną)", "1440,45"),
    "lektura": ("Lektura", "domyślne"),
    "wolne": ("Dzień wolny", "domyślne"),
    "przynies": ("Przynieść", "900"),
}

# pole: (etykieta, opis, zmienna środowiskowa, wartość domyślna)
FIELDS = {
    "child_prefix": ("Prefiks w tytule wpisu", "np. imię dziecka – „ZOSIA – Sprawdzian: …”. Puste = bez prefiksu.",
                     "CHILD_PREFIX", ""),
    "class_name": ("Klasa", "pokazywana w opisie wpisu, np. „2a”. Puste = sama „Szkoła”.", "CLASS_NAME", ""),
    "tutor": ("Wychowawca", "„Imię Nazwisko” – zawsze na liście dozwolonych nadawców wiadomości.", "TUTOR", ""),
    "login_url": ("Adres logowania do Librusa",
                  "Puste = zwykłe logowanie (Librus Rodzina / Synergia). Jeśli logujesz się przez stronę miasta "
                  "(np. VULCAN), wpisz https://synergia.librus.pl/loguj/<miasto> – „<miasto>” odczytasz z adresu "
                  "strony logowania (parametr wtrealm).", "LIBRUS_LOGIN_URL", ""),
    "color_id": ("Kolor wpisów", "", "COLOR_ID", ""),
    "lookahead_days": ("Ile dni do przodu", "zakres Terminarza i zadań domowych.", "LOOKAHEAD_DAYS", "28"),
    "messages_max_age_days": ("Wiadomości z ostatnich (dni)", "starszych Claude nie analizuje.",
                              "MESSAGES_MAX_AGE_DAYS", "21"),
}


def get(key: str):
    if key in FIELDS:
        _, _, env_name, default = FIELDS[key]
        v = db.get_setting("s_" + key)
        if v is None:
            v = config.env(env_name, default)
            if key == "login_url" and v.lower() in ("portal", "-", "none"):
                v = ""
        if key in ("lookahead_days", "messages_max_age_days"):
            try:
                return max(1, min(int(v), 120))
            except (TypeError, ValueError):
                return int(default)
        return (v or "").strip()
    raise KeyError(key)


def reminders(kind: str):
    """Lista minut albo None (= domyślne przypomnienia kalendarza)."""
    raw = db.get_setting("r_" + kind)
    if raw is None:
        raw = REMINDER_KINDS.get(kind, ("", "domyślne"))[1]
    return parse_reminders(raw)


def reminders_text(kind: str) -> str:
    r = reminders(kind)
    return "domyślne" if r is None else ",".join(str(m) for m in r)


def parse_reminders(raw: str):
    raw = (raw or "").strip().lower()
    if raw in ("", "domyślne", "domyslne", "default"):
        return None
    if raw in ("brak", "0", "nie"):
        return []
    out = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit() and 0 < int(part) <= 40320:
            out.append(int(part))
    return out[:5] or None


def human(minutes, timed: bool = False) -> str:
    """420 -> „dzień wcześniej 17:00” (wpis całodniowy); przy wydarzeniu z godziną: „45 min przed”."""
    if minutes is None:
        return "domyślne kalendarza"
    if minutes == []:
        return "bez przypomnień"
    if timed:
        return ", ".join(f"{m // 60} h przed" if m % 60 == 0 else
                         (f"{m} min przed" if m < 60 else f"{m // 60} h {m % 60} min przed") for m in minutes)
    out = []
    for m in minutes:
        days, rest = divmod(m, 1440)
        if rest == 0:
            out.append(f"{days} dni przed (północ)" if days > 1 else "dzień wcześniej 0:00")
            continue
        day_before = days + 1
        h, mi = divmod(1440 - rest, 60)
        when = "dzień wcześniej" if day_before == 1 else f"{day_before} dni wcześniej"
        out.append(f"{when} {h}:{mi:02d}")
    return ", ".join(out)


def save(form: dict) -> None:
    for key in FIELDS:
        if key in form:
            db.set_setting("s_" + key, str(form[key]).strip())
    for kind in REMINDER_KINDS:
        if "r_" + kind in form:
            db.set_setting("r_" + kind, str(form["r_" + kind]).strip())


def description_line() -> str:
    c = get("class_name")
    return f"Szkoła, klasa {c}" if c else "Szkoła"


def title_prefix() -> str:
    p = get("child_prefix")
    return f"{p} – " if p else ""
