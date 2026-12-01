"""Konfiguracja ze zmiennych środowiskowych (docker-compose). Część da się zmienić w panelu."""
import os


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


DATA_DIR = env("DATA_DIR", "/data")
DEMO = env("DEMO", "0") == "1"                 # dane testowe, bez Librusa i bez Google

# Librus – konto RODZICA
LIBRUS_USERNAME = env("LIBRUS_USERNAME")
LIBRUS_PASSWORD = env("LIBRUS_PASSWORD")
# Dane dziecka, szkoły, adres logowania, kolor i przypomnienia ustawia się w panelu (Ustawienia).
# Zmienne CHILD_PREFIX, CLASS_NAME, TUTOR, LIBRUS_LOGIN_URL, COLOR_ID, LOOKAHEAD_DAYS,
# MESSAGES_MAX_AGE_DAYS są tylko wartościami startowymi – patrz app/settings.py.

# Google Calendar (OAuth – konto Google rodzica, żeby przypomnienia działały na jego koncie)
GCAL_CALENDAR_ID = env("GCAL_CALENDAR_ID")
GOOGLE_CLIENT_FILE = env("GOOGLE_CLIENT_FILE", f"{DATA_DIR}/google-client.json")
GOOGLE_TOKEN_FILE = f"{DATA_DIR}/google-token.json"

# Claude – tylko do czytania wiadomości od nauczycieli
#   cli: Claude Code + CLAUDE_CODE_OAUTH_TOKEN (subskrypcja, `claude setup-token`)
#   api: ANTHROPIC_API_KEY (płatność za tokeny)
#   off: bez Claude – wiadomości tylko do podglądu
AI_BACKEND = env("AI_BACKEND", "cli")
AI_MODEL = env("AI_MODEL", "sonnet")

# Harmonogram (domyślne – można zmienić w panelu)
CHECK_INTERVAL_MIN = int(env("CHECK_INTERVAL_MIN", "60"))
ACTIVE_HOURS = env("ACTIVE_HOURS", "7-21")
MODE = env("MODE", "review")                  # review = wysyłka po zatwierdzeniu, auto = od razu

# Ochrona panelu hasłem (opcjonalnie)
UI_USER = env("UI_USER")
UI_PASSWORD = env("UI_PASSWORD")
TZ = env("TZ", "Europe/Warsaw")
