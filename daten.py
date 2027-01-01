"""Holt Kurse (Twelve Data) und wichtige Termine (Forex-Factory-Kalender). Nur Lesezugriff."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from strategie import H4, M15, Kerze, markt_offen

CACHE = Path(__file__).with_name(".cache")
KALENDER = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


PRO_MINUTE = 6  # Gratis-Plan erlaubt 8 pro Minute, 2 bleiben für den anderen Bot
_abfragen: List[float] = []


class DatenFehler(Exception):
    """Fehlertext ist für Menschen gedacht und enthält nie einen Schlüssel."""


def _json(url: str, kopf: dict, versuche: int = 3):
    for n in range(versuche):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **kopf})
            with urllib.request.urlopen(req, timeout=25) as antwort:
                return json.load(antwort)
        except urllib.error.HTTPError as e:
            # Bei 429 (Limit erreicht) entscheidet kerzen() anhand der Antwort, ob Warten hilft
            if e.code < 500 and (e.code != 429 or "twelvedata" in url):
                try:
                    return json.load(e)
                except ValueError:
                    raise DatenFehler(f"Server antwortet mit HTTP {e.code}") from None
            grund = f"HTTP {e.code}"
        except (OSError, ValueError) as e:
            grund = type(e).__name__
        if n < versuche - 1:
            time.sleep(5 * (n + 1))
    raise DatenFehler(f"Server nicht erreichbar ({grund})")


def _bremse() -> None:
    """Wartet, falls in der letzten Minute schon zu viele Abfragen liefen."""
    jetzt = time.monotonic()
    _abfragen[:] = [t for t in _abfragen if jetzt - t < 61]
    if len(_abfragen) >= PRO_MINUTE:
        time.sleep(61 - (jetzt - _abfragen[0]))
    _abfragen.append(time.monotonic())


def kerzen(symbol: str, intervall: str, anzahl: int,
           bis: Optional[datetime] = None) -> List[Kerze]:
    """Älteste Kerze zuerst, Zeiten in UTC. Die letzte kann noch unfertig sein."""
    schluessel = os.environ.get("TWELVEDATA_KEY", "").strip()
    if not schluessel:
        raise DatenFehler("Secret TWELVEDATA_KEY fehlt")
    p = {"symbol": symbol, "interval": intervall, "outputsize": anzahl, "timezone": "UTC"}
    if bis:
        p["end_date"] = bis.strftime("%Y-%m-%d %H:%M:%S")
    url = "https://api.twelvedata.com/time_series?" + urllib.parse.urlencode(p)
    kopf = {"Authorization": "apikey " + schluessel}  # nicht in die URL: die landet in Logs
    for versuch in range(3):
        _bremse()
        d = _json(url, kopf)
        # Minutenlimit: warten hilft. Tageslimit: warten hilft nicht.
        if d.get("code") != 429 or "minute" not in str(d.get("message")) or versuch == 2:
            break
        time.sleep(61)
    if d.get("status") == "error" or "values" not in d:
        text = str(d.get("message", "unbekannte Antwort")).replace(schluessel, "***")
        raise DatenFehler(f"Twelve Data {d.get('code', '')}: {text[:250]}")
    return lese_kerzen(d["values"])


def lese_kerzen(werte: list) -> List[Kerze]:
    aus = {}
    for v in werte:
        t = datetime.fromisoformat(v["datetime"]).replace(tzinfo=timezone.utc)
        aus[t] = Kerze(t, *(float(v[f]) for f in ("open", "high", "low", "close")))
    return [aus[t] for t in sorted(aus)]


def h4_kerzen(symbol: str, jetzt: datetime, merken: bool) -> List[Kerze]:
    """2500 H4-Kerzen, das reicht für den Jahrestrend. Mit merken wird erst neu geladen, wenn eine H4-Kerze fertig wurde."""
    datei = CACHE / (symbol.replace("/", "") + "_h4_lang.json")
    if merken:
        try:
            k = lese_kerzen(json.loads(datei.read_text()))
            # Die letzte Kerze lief beim Laden noch. Ist sie jetzt fertig, fehlt ihr Schluss.
            if k and k[-1].zeit <= jetzt < k[-1].zeit + H4:
                return k
        except (OSError, ValueError, KeyError, TypeError):
            pass
    k = kerzen(symbol, "4h", 2500)
    if merken:
        CACHE.mkdir(exist_ok=True)
        datei.write_text(json.dumps([
            {"datetime": f"{x.zeit:%Y-%m-%d %H:%M:%S}", "open": x.o, "high": x.h,
             "low": x.l, "close": x.c} for x in k]))
    return k


def nur_handelszeit(k: List[Kerze], viertelstunden: int = 1,
                    pause: bool = True) -> List[Kerze]:
    """Twelve Data liefert auch Wochenendkerzen, die es beim Broker nicht gibt.

    Eine Kerze bleibt, wenn der Markt in mindestens einer ihrer Viertelstunden offen war.
    """
    return [x for x in k if any(markt_offen(x.zeit + n * M15, pause)
                                for n in range(viertelstunden))]


def termine(jetzt: datetime) -> Optional[list]:
    """Wichtige Termine der Woche als (Zeit, Währung, Titel). None = Kalender unbrauchbar."""
    try:
        return lese_termine(_json(KALENDER, {}, versuche=2), jetzt)
    except (DatenFehler, KeyError, TypeError, ValueError):
        return None


def lese_termine(roh: list, jetzt: datetime) -> Optional[list]:
    alle = [(datetime.fromisoformat(e["date"]).astimezone(timezone.utc), e) for e in roh]
    # Am Wochenende steht dort evtl. noch die alte Woche: dann lieber "unbekannt".
    if not alle or not (min(t for t, _ in alle) - timedelta(days=2) <= jetzt
                        <= max(t for t, _ in alle) + timedelta(days=2)):
        return None
    return sorted((t, e["country"], e["title"]) for t, e in alle if e["impact"] == "High")
