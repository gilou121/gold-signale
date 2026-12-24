"""Holt Kurse (Twelve Data) und US-Termine (Forex-Factory-Kalender). Nur Lesezugriff."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from strategie import M15, Kerze, markt_offen

KALENDER = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


class DatenFehler(Exception):
    """Fehlertext ist für Menschen gedacht und enthält nie einen Schlüssel."""


def _json(url: str, kopf: dict, versuche: int = 3):
    for n in range(versuche):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **kopf})
            with urllib.request.urlopen(req, timeout=25) as antwort:
                return json.load(antwort)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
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
        d = _json(url, kopf)
        if d.get("code") != 429 or versuch == 2:
            break
        time.sleep(61)  # Gratis-Limit: 8 Abfragen pro Minute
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


def nur_handelszeit(k: List[Kerze], viertelstunden: int = 1) -> List[Kerze]:
    """Twelve Data liefert auch Wochenendkerzen, die es beim Broker nicht gibt.

    Eine Kerze bleibt, wenn der Markt in mindestens einer ihrer Viertelstunden offen war.
    """
    return [x for x in k if any(markt_offen(x.zeit + n * M15)
                                for n in range(viertelstunden))]


def us_termine(jetzt: datetime) -> Optional[list]:
    """Wichtige US-Termine der Woche als (Zeit, Titel). None = Kalender unbrauchbar."""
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
    return sorted((t, e["title"]) for t, e in alle
                  if e["country"] == "USD" and e["impact"] == "High")
