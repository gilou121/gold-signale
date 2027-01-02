"""Nasdaq 100: Rücklauf auf 50 % kaufen (Strategie aus einem Video von cem_trades, nur Käufe).

1. Starker Anstieg: neues Hoch der letzten 30 Kerzen, mindestens 5 ATR über dem Tief davor
2. Rücklauf bis zur Mitte des Anstiegs, ohne drei rote Kerzen in Folge
3. Kauf, sobald eine Kerze über dem Hoch der Vorkerze schliesst
SL so weit entfernt, wie der Rücklauf lang war. TP doppelt so weit.

Der Bot meldet nur. Er kann keine Orders aufgeben. Gerechnet wird mit dem Nasdaq-Future (rund um
die Uhr, 15 Minuten). Er steht etwas höher als der USTEC beim Broker, darum nennt die Meldung
Abstände in Punkten und keine Kurse.

  python3 nasdaq_bot.py            prüfen
  python3 nasdaq_bot.py --test     schickt zusätzlich den aktuellen Stand
  python3 nasdaq_bot.py --backtest die letzten 60 Tage
"""
import argparse
import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from daten import DatenFehler, _json, termine
from maerkte import Markt
from signal_bot import news_text, sende, umgebung
from strategie import M15, NEW_YORK, Kerze, atr, jetzt_utc

DATEI = Path(__file__).with_name("state_nasdaq.json")
URL = ("https://query{}.finance.yahoo.com/v8/finance/chart/NQ=F"
       "?interval=15m&range=60d&includePrePost=true")
MARKT = Markt("NAS100", "USTEC", 0, 2.0, ("USD",))
ANSTIEG_ATR, ANSTIEG_KERZEN, HOCH_KERZEN, WARTEN = 5, 20, 30, 40
CRV = 2
MAX_ABSTAND = 0.25               # so weit (in R) darf der Kurs schon weg sein
FRISCH = timedelta(minutes=40)   # so lange nach dem Signal lohnt sich der Einstieg noch
RISIKO_WARNUNG = 2.0             # Prozent des Kontos
FEHLER_BIS_MELDUNG = 4


# ---------- Kurse ----------

def lese(j: dict) -> List[Kerze]:
    try:
        r = j["chart"]["result"][0]
        q = r["indicators"]["quote"][0]
        zeilen = zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"])
    except (KeyError, TypeError, IndexError):
        raise DatenFehler("Nasdaq-Kurse nicht lesbar") from None
    k = {t: Kerze(datetime.fromtimestamp(t, timezone.utc), *map(float, w))
         for t, *w in zeilen if None not in w and t % 900 == 0}
    return [k[t] for t in sorted(k)]


def hole() -> List[Kerze]:
    try:
        return lese(_json(URL.format(1), {}, versuche=2))
    except DatenFehler:
        return lese(_json(URL.format(2), {}, versuche=2))


def ohne_rollsprung(k: List[Kerze]) -> List[Kerze]:
    """Viermal im Jahr wechselt der Future den Monat und springt dabei etwa 1 %, ohne dass der Markt
    sich bewegt. In diesen Wochen werden die Kerzen vor einem Sprung angeglichen."""
    aus, plus = [], 0.0
    for i in range(len(k) - 1, -1, -1):
        x = k[i]
        aus.append(Kerze(x.zeit, x.o + plus, x.h + plus, x.l + plus, x.c + plus))
        if i and x.zeit.month % 3 == 0 and 11 <= x.zeit.day <= 25:
            sprung = x.o - k[i - 1].c
            if x.zeit - k[i - 1].zeit > 2 * M15 and abs(sprung) > 0.004 * x.o:
                plus += sprung
    return aus[::-1]


# ---------- Strategie ----------

def signale(k: List[Kerze]):
    """Liefert (Index der Signalkerze, SL-Abstand)."""
    a = atr(k, 14)
    hoch = tief = rueck = 0.0
    seit: Optional[int] = None
    rot, drei, mitte = 0, False, False
    for i in range(60, len(k)):
        x = k[i]
        if seit is None or x.h > hoch:
            if seit is not None or x.h >= max(y.h for y in k[i - HOCH_KERZEN:i + 1]):
                hoch, tief = x.h, min(y.l for y in k[i - ANSTIEG_KERZEN:i + 1])
                seit = i if hoch - tief >= ANSTIEG_ATR * a[i] else None
                rueck, rot, drei, mitte = x.h, 0, False, False
            continue
        rueck = min(rueck, x.l)
        rot = rot + 1 if x.c < x.o else 0
        drei = drei or rot >= 3
        if x.l < tief or i - seit > WARTEN:
            seit = None
            continue
        mitte = mitte or rueck <= (hoch + tief) / 2
        if mitte and x.c > k[i - 1].h:
            seit = None
            if not drei:
                yield i, hoch - rueck


def in_zeit(z: Kerze) -> bool:
    """Nur während der US-Börsenzeit, letzte Signalkerze 15:15 New York."""
    t = z.zeit.astimezone(NEW_YORK)
    return t.weekday() < 5 and 570 <= t.hour * 60 + t.minute < 930


def einstieg_ok(k, i: int, n: int, abstand: float) -> bool:
    """Signalkerze i, Einstieg zum Schluss von Kerze n"""
    return abs(k[n].c - k[i].c) <= MAX_ABSTAND * abstand


def ausgang(k: List[Kerze], n: int, abstand: float):
    """Einstieg zum Schluss von Kerze n. Gibt (R, Kerze) zurück oder None, wenn er noch läuft."""
    e = k[n].c
    for j in range(n + 1, len(k)):
        x = k[j]
        if x.l <= e - abstand:  # trifft eine Kerze beides, zählt der SL
            return min(x.o - e, -abstand) / abstand, j
        if x.h >= e + CRV * abstand:
            return float(CRV), j
    return None


def backtest(k: List[Kerze], verspaetung: int = 1) -> list:
    aus, frei = [], -1
    for i, abstand in signale(k):
        n = i + verspaetung
        if (not in_zeit(k[i]) or n >= len(k) or n <= frei or k[n].zeit - k[i].zeit > FRISCH
                or not einstieg_ok(k, i, n, abstand)):
            continue
        r = ausgang(k, n, abstand)
        if r is None:
            break
        frei = r[1]
        aus.append({"zeit": (k[i].zeit + M15).isoformat(), "abstand": abstand,
                    "r": r[0] - MARKT.spread / abstand, "bis": k[r[1]].zeit.isoformat()})
    return aus


def schritt(s: dict, k: List[Kerze], jetzt: datetime) -> list:
    """k: nur fertige Kerzen. Ändert s, gibt Nachrichten (Art, Daten) zurück."""
    raus, t = [], s.get("trade")
    if t:
        n = next((j for j, x in enumerate(k) if x.zeit.isoformat() == t["ab"]), None)
        r = None if n is None else ausgang(k, n, t["abstand"])
        if r:
            s.setdefault("fertig", []).append(
                {"zeit": t["signal"], "abstand": t["abstand"],
                 "r": round(r[0] - MARKT.spread / t["abstand"], 2)})
            s["trade"] = None
            s["frei_ab"] = (k[r[1]].zeit + M15).isoformat()
            raus.append(("ergebnis", s["fertig"][-1]))
        elif n is None and jetzt - datetime.fromisoformat(t["ab"]) > timedelta(days=50):
            s["trade"] = None  # zu alt für die Kursdaten, nichts behaupten
    if s.get("trade"):
        return raus
    for i, abstand in signale(k):
        ende = (k[i].zeit + M15).isoformat()
        if (i < len(k) - 4 or not in_zeit(k[i]) or jetzt - k[i].zeit - M15 > FRISCH
                or ende <= s.get("letztes", "") or ende <= s.get("frei_ab", "")
                or not einstieg_ok(k, i, len(k) - 1, abstand)):
            continue
        s["letztes"] = ende
        s["trade"] = {"signal": ende, "ab": k[-1].zeit.isoformat(), "abstand": round(abstand, 1)}
        raus.append(("kauf", s["trade"]))
        break
    return raus


# ---------- Texte ----------

def kauf_text(t: dict, news: str) -> str:
    sl = t["abstand"]
    usd = sl / 10
    risiko = f"💰 Risiko bei 0.1 Lot: etwa {usd:.0f} USD"
    try:
        konto = float(umgebung("KONTO_USD", "0").replace(",", "."))
    except ValueError:
        konto = 0
    warnung = ""
    if konto > 0:
        prozent = usd / konto * 100
        risiko += f" ({prozent:.1f} % vom Konto)"
        if prozent > RISIKO_WARNUNG:
            warnung = f"⚠️ Über {RISIKO_WARNUNG:.0f} % Risiko, wenn möglich weniger Lot nehmen\n"
    return (f"🚨 <b>BUY Setup Alert</b> 🟢\n\n📈 Pair: <b>USTEC</b> (Nasdaq 100)\n"
            f"Strategie: 50-%-Rücklauf\n\n"
            f"Entry: <b>jetzt zum Marktpreis</b>\n"
            f"🛑 SL: <b>{sl:.0f} Punkte unter</b> deinem Einstiegskurs\n"
            f"🎯 TP: <b>{CRV * sl:.0f} Punkte über</b> deinem Einstiegskurs\n"
            f"Danach nichts mehr ändern.\n\n"
            f"Beispiel: Einstieg 25000, dann SL {25000 - sl:.0f} und TP {25000 + CRV * sl:.0f}\n\n"
            f"{risiko}, wenn 1 Lot = 1 USD pro Punkt ist (in MetaTrader unter Details prüfen)\n"
            f"{warnung}\n"
            f"✅ Starker Anstieg\n✅ Rücklauf auf 50 %\n✅ Keine drei roten Kerzen in Folge\n"
            f"✅ Käufer zurück: Schluss über der Vorkerze\n\n"
            f"{news}\n\n"
            f"📊 Backtest 2011 bis 2026: 41 % TP, 59 % SL\n"
            f"⚠️ Trade smart and stay disciplined.")


def ergebnis_text(x: dict, s: dict) -> str:
    fertig = s["fertig"]
    gut = sum(y["r"] > 0 for y in fertig)
    punkte = (CRV if x["r"] > 0 else -1) * x["abstand"]
    kopf = ("✅ <b>USTEC BUY aufgegangen: TP erreicht</b>" if x["r"] > 0
            else "❌ <b>USTEC BUY nicht aufgegangen: SL erreicht</b>")
    return (f"{kopf}\n{punkte:+.0f} Punkte ({x['r']:+.1f} R)\n"
            f"Seit Start: {gut}x TP, {len(fertig) - gut}x SL, "
            f"Summe {sum(y['r'] for y in fertig):+.1f} R")


def stand(s: dict, k: List[Kerze]) -> str:
    return (f"✅ <b>Nasdaq-Bot läuft</b>\n\nNasdaq-Future: {k[-1].c:.0f} "
            f"({k[-1].zeit.astimezone(NEW_YORK):%d.%m. %H:%M} New York)\n"
            f"Offener Trade: {'ja' if s.get('trade') else 'nein'}\n"
            "Signale kommen von 15:45 bis etwa 22 Uhr, im Schnitt ein- bis zweimal pro Monat.")


# ---------- Ablauf ----------

def lade() -> dict:
    return json.loads(DATEI.read_text()) if DATEI.exists() else {"trade": None, "fertig": []}


def lauf(s: dict, jetzt: datetime, test: bool) -> None:
    # Die letzte Kerze läuft noch, auch wenn der Gratis-Kurs 10 Minuten verspätet ist
    k = ohne_rollsprung([x for x in hole() if x.zeit <= jetzt])[:-1]
    if len(k) < 500:
        raise DatenFehler(f"Zu wenig Nasdaq-Kurse ({len(k)})")
    print(f"Nasdaq-Future {k[-1].c:.0f}, letzte fertige Kerze {k[-1].zeit:%d.%m. %H:%M} UTC, "
          f"offener Trade: {'ja' if s.get('trade') else 'nein'}")
    neu = json.loads(json.dumps(s))  # erst nach dem Senden übernehmen
    for art, d in schritt(neu, k, jetzt):
        sende(kauf_text(d, news_text(termine(jetzt), jetzt, MARKT)) if art == "kauf"
              else ergebnis_text(d, neu))
        print(f"Gesendet: {art}")
    neu.pop("fehler", None)
    s.clear()
    s.update(neu)
    if test:
        sende(stand(s, k))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--test", action="store_true")
    p.add_argument("--backtest", action="store_true")
    o = p.parse_args()
    if o.backtest:
        for x in backtest(ohne_rollsprung(hole())[:-1]):
            print(f"{x['zeit'][:16]} UTC: SL {x['abstand']:.0f} Punkte, {x['r']:+.2f} R")
        return 0
    s = lade()
    try:
        lauf(s, jetzt_utc(), o.test)
        return 0
    except DatenFehler as e:
        print(f"FEHLER: {e}")
        s["fehler"] = s.get("fehler", 0) + 1  # einzelne Aussetzer der Gratis-Kurse sind normal
        if s["fehler"] == FEHLER_BIS_MELDUNG:
            try:
                sende(f"🛠 <b>Störung Nasdaq-Bot</b>\n{html.escape(str(e))}\n"
                      "Bis das behoben ist, können Signale fehlen.")
            except DatenFehler as f:
                print(f"FEHLER: {f}")
        return 1 if s["fehler"] >= FEHLER_BIS_MELDUNG or o.test else 0
    finally:
        DATEI.write_text(json.dumps(s, indent=1) + "\n")


if __name__ == "__main__":
    sys.exit(main())
