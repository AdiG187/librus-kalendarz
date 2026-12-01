"""Odczyt z Librusa (librus-apix) – tylko odczyt, nic nie wysyła.

Zwraca znormalizowane słowniki, żeby reszta aplikacji nie zależała od biblioteki.
W trybie DEMO zwraca dane testowe.
"""
import hashlib
import re
from datetime import date, timedelta

from . import config, settings

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _k(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


class LibrusSource:
    def __init__(self):
        from librus_apix.client import Token, new_client
        if not (config.LIBRUS_USERNAME and config.LIBRUS_PASSWORD):
            raise RuntimeError("Brak LIBRUS_USERNAME / LIBRUS_PASSWORD")
        login_url = settings.get("login_url")
        if login_url:
            # logowanie przez stronę miasta/gminy (np. VULCAN ADFS)
            import librus_apix.urls as lurls
            from .sso import UA, login
            sess = login(login_url, config.LIBRUS_USERNAME, config.LIBRUS_PASSWORD)
            lurls.HEADERS["User-Agent"] = UA           # ta sama przeglądarka co przy logowaniu
            jar = {c.name: c.value for c in sess.cookies if "librus.pl" in (c.domain or "")}
            self.client = new_client(token=Token(dzienniks=jar["DZIENNIKSID"], sdzienniks=jar["SDZIENNIKSID"]))
            from requests.utils import cookiejar_from_dict
            self.client.cookies = cookiejar_from_dict(jar)  # wszystkie ciasteczka sesji, nie tylko dwa
        else:
            self.client = new_client()
            self.client.get_token(config.LIBRUS_USERNAME, config.LIBRUS_PASSWORD)

    def student(self) -> dict:
        from librus_apix.student_information import get_student_information
        s = get_student_information(self.client)
        return {"name": s.name, "class_name": s.class_name, "tutor": s.tutor}

    def agenda(self, d_from: date, d_to: date) -> list[dict]:
        from librus_apix.schedule import get_schedule
        out, seen = [], set()
        month = d_from.replace(day=1)
        while month <= d_to:
            sched = get_schedule(self.client, f"{month.month:02d}", str(month.year))
            for day, events in sched.items():
                d = month.replace(day=int(day))
                if not (d_from <= d <= d_to):
                    continue
                for e in events:
                    data = {k: v for k, v in (e.data or {}).items() if v and v != "unknown"}
                    key = e.href or _k(d, e.subject, e.title)
                    if key in seen:
                        key = _k(key, e.title, len(seen))
                    seen.add(key)
                    out.append({
                        "key": key, "date": d.isoformat(),
                        "subject": e.subject if e.subject != "unspecified" else "",
                        "title": e.title, "teacher": data.get("Nauczyciel", ""),
                        "description": data.get("Opis", ""),
                        "hour": "" if e.hour == "unknown" else e.hour.strip(),
                        "lesson_no": "" if e.number == "unknown" else str(e.number),
                        "data": data,
                    })
            month = (month + timedelta(days=32)).replace(day=1)
        return out

    def homework(self, d_from: date, d_to: date) -> list[dict]:
        from librus_apix.homework import get_homework
        out = []
        # Librus przyjmuje zakres maks. ~1 miesiąc – szukamy po dacie zadania z zapasem
        start = d_from - timedelta(days=21)
        for h in get_homework(self.client, start.isoformat(), d_to.isoformat()):
            due = DATE_RE.search(h.completion_date or "")
            given = DATE_RE.search(h.task_date or "")
            if not due:
                continue
            out.append({
                "key": h.href or _k(h.lesson, h.subject, due.group()),
                "date": due.group(), "lesson": h.lesson.strip(), "topic": h.subject.strip(),
                "teacher": h.teacher.strip(), "category": h.category.strip(),
                "given": given.group() if given else "",
            })
        return [h for h in out if d_from.isoformat() <= h["date"] <= d_to.isoformat()]

    def messages(self, pages: int = 2) -> list[dict]:
        from librus_apix.messages import get_received
        out = []
        for p in range(pages):
            for m in get_received(self.client, page=p):
                if m.href:
                    out.append({"href": m.href, "author": m.author.strip(),
                                "title": m.title.strip(), "date": m.date.strip(),
                                "unread": m.unread})
        return out

    def message_content(self, href: str) -> str:
        """UWAGA: otwarcie treści oznacza wiadomość w Librusie jako przeczytaną."""
        from librus_apix.messages import message_content
        return message_content(self.client, href).content.strip()


class DemoSource:
    """Dane testowe – podgląd panelu bez logowania do Librusa."""

    def __init__(self):
        self.t = date.today()

    def _d(self, n: int) -> str:
        return (self.t + timedelta(days=n)).isoformat()

    def student(self):
        return {"name": "Zosia Przykładowa", "class_name": "2a", "tutor": "Wiśniewska Anna"}

    def agenda(self, d_from, d_to):
        return [
            {"key": "a1", "date": self._d(3), "subject": "Edukacja matematyczna", "title": "Sprawdzian",
             "teacher": "Anna Wiśniewska", "description": "Dodawanie i odejmowanie do 1000",
             "hour": "", "lesson_no": "2", "data": {}},
            {"key": "a2", "date": self._d(5), "subject": "Język angielski", "title": "Kartkówka",
             "teacher": "Piotr Zieliński", "description": "Unit 4 – słówka", "hour": "", "lesson_no": "4",
             "data": {}},
            {"key": "a3", "date": self._d(9), "subject": "", "title": "Wycieczka do Teatru Powszechnego",
             "teacher": "Anna Wiśniewska", "description": "Zbiórka 8:00, powrót ok. 13:00",
             "hour": "", "lesson_no": "", "data": {}},
            {"key": "a4", "date": self._d(2), "subject": "Wychowanie fizyczne", "title": "Zastępstwo",
             "teacher": "Jan Nowak", "description": "", "hour": "", "lesson_no": "5", "data": {}},
            {"key": "a5", "date": self._d(12), "subject": "", "title": "Zebranie z rodzicami",
             "teacher": "Anna Wiśniewska", "description": "Sala 12", "hour": "17:00",
             "lesson_no": "", "data": {}},
        ]

    def homework(self, d_from, d_to):
        return [{"key": "h1", "date": self._d(4), "lesson": "Edukacja polonistyczna",
                 "topic": "Opisz swoje ulubione zwierzę (5 zdań)", "teacher": "Anna Wiśniewska",
                 "category": "Zadanie", "given": self._d(-1)}]

    def messages(self, pages=2):
        return [
            {"href": "m1", "author": "Wiśniewska Anna (Nauczyciel)", "title": "Wpłata na Mikołajki",
             "date": self._d(-1) + " 18:02", "unread": True},
            {"href": "m2", "author": "Sekretariat Szkoły", "title": "Komunikat dyrektora – ferie",
             "date": self._d(-2) + " 09:10", "unread": True},
        ]

    def message_content(self, href):
        if href == "m1":
            return (f"Szanowni Państwo, w dniu {self._d(6)} odbędą się klasowe Mikołajki. "
                    f"Proszę o wpłatę 15 zł do {self._d(4)} oraz o przyniesienie czerwonej czapki.")
        return "Treść komunikatu."


def source():
    return DemoSource() if config.DEMO else LibrusSource()
