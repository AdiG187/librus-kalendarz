"""Logowanie do Librus Synergia przez zewnętrzne logowanie miasta/gminy (np. VULCAN ADFS).

Przebieg (WS-Federation):
  synergia.librus.pl/loguj/<miasto>  ->  strona logowania miasta, np. VULCAN ADFS  (login + hasło)
  ->  automatyczny formularz z tokenem (wresult)  ->  synergia.librus.pl  ->  ciasteczka DZIENNIKSID / SDZIENNIKSID

Formularze są wypełniane ogólnie (pola ukryte + pole tekstowe + pole hasła), więc drobne zmiany
nazw pól po stronie VULCAN nie psują logowania. Hasło jest wysyłane tylko raz na przebieg.
"""
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
SKIP_TYPES = {"submit", "button", "image", "reset", "file"}


class SSOError(RuntimeError):
    pass


DEBUG = []   # strony z ostatniego logowania (bez haseł), podgląd: /debug/sso


def _dbg(r, note=""):
    html = r.content.decode(r.encoding or "utf-8", "replace")
    html = re.sub(r'(name="(?:wresult|__VIEWSTATE|__EVENTVALIDATION|SAMLResponse)"\s+value=")[^"]*', r"\1…", html)
    DEBUG.append({"url": r.url.split("?")[0], "status": r.status_code, "note": note,
                  "cookies": sorted({c.name for c in r.cookies}), "html": html[:60000]})


def _cookie(s: requests.Session, name: str):
    for c in s.cookies:
        if c.name == name and "librus.pl" in (c.domain or ""):
            return c.value
    return None


def _error_text(soup: BeautifulSoup) -> str:
    for sel in ['[class*="error"]', '[class*="Error"]', '[class*="validation"]', '[id*="rror"]', ".alert"]:
        for el in soup.select(sel):
            t = el.get_text(" ", strip=True)
            if t:
                return t[:200]
    m = re.search(r"(Nieprawidłow[^.<]{0,120}|Błędn[^.<]{0,120}|zablokowan[^.<]{0,120})", soup.get_text(" "))
    return m.group(1).strip() if m else ""


def _form_data(form) -> tuple[dict, object, object, object]:
    data, text_field, pass_field, submit = {}, None, None, None
    for i in form.find_all(["input", "button", "select", "textarea"]):
        name = i.get("name")
        typ = (i.get("type") or ("submit" if i.name == "button" else "text")).lower()
        if not name:
            continue
        if typ in SKIP_TYPES:
            if submit is None and typ in ("submit", "image") and i.name in ("input", "button"):
                submit = i
            continue
        if typ in ("checkbox", "radio"):
            if i.has_attr("checked"):
                data[name] = i.get("value", "on")
            continue
        if typ == "password":
            pass_field = pass_field or i
        elif typ in ("text", "email") and text_field is None:
            text_field = i
        data[name] = i.get("value", "")
    return data, text_field, pass_field, submit


JS_REDIRECT = re.compile(
    r"""(?:window\.|document\.|top\.|self\.)?location(?:\.href)?\s*(?:=|\.replace\(|\.assign\()\s*([^;\n}]+)""")
JS_STRING = re.compile(r"'((?:[^'\\]|\\.)*)'" + r'|"((?:[^"\\]|\\.)*)"')


def _js_concat(expr: str) -> str:
    """'/loguj?' + "a=1\\u0026b=2"  ->  /loguj?a=1&b=2  (sklejenie literałów JS)."""
    import json
    parts = []
    for a, b in JS_STRING.findall(expr):
        raw = a if a else b
        try:
            parts.append(json.loads('"' + raw.replace('"', '\\"') + '"'))
        except ValueError:
            parts.append(raw)
    return "".join(parts)


def _next_hops(r) -> list[str]:
    """Adresy, na które strona przekierowuje przez meta refresh, JavaScript albo link „tutaj”."""
    soup = BeautifulSoup(r.content, "html.parser")
    out = []
    meta = soup.find("meta", attrs={"http-equiv": re.compile("refresh", re.I)})
    if meta and "url=" in (meta.get("content") or "").lower():
        out.append(re.split(r"(?i)url=", meta["content"], maxsplit=1)[1].strip(" '\""))
    for sc in soup.find_all("script"):
        out += [u for u in (_js_concat(e) for e in JS_REDIRECT.findall(sc.string or "")) if u]
    for a in soup.find_all("a", href=True):
        if re.search(r"tutaj|dalej|kontynuuj", a.get_text(" ", strip=True), re.I):
            out.append(a["href"])
    seen, res = set(), []
    for u in out:
        u = urljoin(r.url, u)
        if u not in seen and not u.lower().startswith("javascript"):
            seen.add(u)
            res.append(u)
    return res


def _page_info(r) -> str:
    soup = BeautifulSoup(r.content, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    form = soup.find("form")
    fdesc = ""
    if form:
        names = [i.get("name") for i in form.find_all("input") if i.get("name")][:8]
        fdesc = f"; formularz → {form.get('action')} pola {names}"
    text = re.sub(r"\s+", " ", soup.get_text(" "))[:160]
    hops = [urlparse(u).netloc + urlparse(u).path for u in _next_hops(r)][:5]
    links = [urlparse(urljoin(r.url, a["href"])).path for a in soup.find_all("a", href=True)][:8]
    scripts = [urlparse(urljoin(r.url, x["src"])).path for x in soup.find_all("script", src=True)][:5]
    return (f"{r.url.split('?')[0]} | „{title}”{fdesc} | {text} | przekierowania: {hops} | "
            f"linki: {links} | skrypty: {scripts}")


def login(start_url: str, username: str, password: str, timeout: int = 30) -> requests.Session:
    """Loguje i zwraca sesję requests z ciasteczkami Synergii (DZIENNIKSID, SDZIENNIKSID i pozostałe)."""
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "pl-PL,pl;q=0.9"})
    DEBUG.clear()
    r = s.get(start_url, timeout=timeout)
    _dbg(r, "start")
    sent_password = False
    trail = [urlparse(r.url).netloc]

    for _ in range(10):
        on_synergia = urlparse(r.url).netloc == "synergia.librus.pl"   # nie w parametrach adresu!
        if on_synergia and sent_password and _cookie(s, "DZIENNIKSID") and _cookie(s, "SDZIENNIKSID"):
            break
        soup = BeautifulSoup(r.content, "html.parser")
        forms = soup.find_all("form")
        if not forms:
            break
        # formularz logowania ma pole hasła; inaczej pierwszy formularz (auto-POST z tokenem)
        form = next((f for f in forms if f.find("input", {"type": "password"})), forms[0])
        data, text_field, pass_field, submit = _form_data(form)

        if pass_field is not None:
            if sent_password:
                raise SSOError("Logowanie odrzucone: " + (_error_text(soup) or "nieprawidłowy login lub hasło"))
            if text_field is not None:      # w drugim kroku login bywa już w polu ukrytym
                data[text_field["name"]] = username
            data[pass_field["name"]] = password
            sent_password = True
        elif text_field is not None and not sent_password and not (text_field.get("value") or ""):
            # logowanie dwuetapowe (Platforma VULCAN od 11.2025): najpierw sam login, potem hasło
            data[text_field["name"]] = username
        elif not data:
            break
        if submit is not None and submit.get("name"):
            data[submit["name"]] = submit.get("value", "")

        action = urljoin(r.url, form.get("action") or r.url)
        if (form.get("method") or "post").lower() == "get":
            r = s.get(action, params=data, timeout=timeout)
        else:
            r = s.post(action, data=data, timeout=timeout)
        trail.append(urlparse(r.url).netloc)
        _dbg(r, "po formularzu" + (" z hasłem" if pass_field is not None else ""))

    if not (_cookie(s, "DZIENNIKSID") and _cookie(s, "SDZIENNIKSID")):
        # czasem ciasteczka pojawiają się dopiero po wejściu na stronę główną dziennika
        for path in ("/rodzic/index", "/uczen/index"):
            s.get("https://synergia.librus.pl" + path, timeout=timeout)
            if _cookie(s, "DZIENNIKSID") and _cookie(s, "SDZIENNIKSID"):
                break
    # Synergia po powrocie z VULCAN pokazuje stronę „wymaga JavaScript” z przekierowaniem –
    # przechodzimy je tak, jak zrobiłaby przeglądarka
    for _ in range(4):
        hops = [u for u in _next_hops(r) if urlparse(u).netloc.endswith("librus.pl")]
        if not hops or urlparse(r.url).netloc != "synergia.librus.pl":
            break
        r = s.get(hops[0], timeout=timeout)
        trail.append(urlparse(r.url).netloc + urlparse(r.url).path)
        _dbg(r, "przekierowanie JS/link")

    dz, sdz = _cookie(s, "DZIENNIKSID"), _cookie(s, "SDZIENNIKSID")
    if dz and sdz:
        # sprawdź, czy sesja naprawdę ma dostęp do dziennika
        chk = s.get("https://synergia.librus.pl/terminarz", timeout=timeout)
        _dbg(chk, "test: terminarz")
        if "Brak dostępu" in chk.text or "loguj" in chk.url:
            raise SSOError("Zalogowano w VULCAN, ale Synergia nie wpuszcza (trasa: "
                           f"{' → '.join(trail)}). Ostatnia strona logowania: {_page_info(r)} "
                           f"|| Terminarz: {_page_info(chk)}")
        s.librus_ua = UA
        return s
    if not (dz and sdz):
        soup = BeautifulSoup(r.content, "html.parser")
        title = soup.title.get_text(strip=True) if soup.title else ""
        err = _error_text(soup)
        raise SSOError(f"Brak sesji Librusa po logowaniu (trasa: {' → '.join(trail)}; "
                       f"strona: {_page_info(r)}{'; ' + err if err else ''})")
