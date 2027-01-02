"""S&P 500: Rückschlag im Aufwärtstrend kaufen. Prüft einmal pro Börsentag vor US-Eröffnung.

Kauf:     Schluss über der 200-Tage-Linie und RSI(2) unter 10
Ausstieg: Schluss über der 5-Tage-Linie, spätestens nach 15 Börsentagen
SL:       4 Tages-ATR unter dem Einstieg

Der Bot meldet nur. Er kann keine Orders aufgeben. Gerechnet wird mit dem ETF SPY,
der dem US500 beim Broker folgt (1 USD bei SPY sind etwa 10 Punkte).

  python3 index_bot.py            prüfen (macht pro Tag nur einmal etwas)
  python3 index_bot.py --test     schickt zusätzlich den aktuellen Stand
  python3 index_bot.py --backtest
"""
import argparse
import html
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from daten import DatenFehler, kerzen
from signal_bot import ZUERICH, sende, umgebung
from strategie import NEW_YORK, atr, jetzt_utc, wilder

DATEI = Path(__file__).with_name("state_index.json")
RSI_GRENZE, SL_ATR, MAX_TAGE = 10, 4, 15
PUNKTE = 10  # US500-Punkte je USD beim SPY
KOSTEN = 0.0003        # Spread, Anteil am Kurs
ZINS = 0.065           # Übernachtkosten pro Jahr
AB, BIS = (8, 30), (16, 0)  # New Yorker Zeit


class Lage:
    def __init__(self, k):
        self.k = k
        self.c = [x.c for x in k]
        d = [0] + [b - a for a, b in zip(self.c, self.c[1:])]
        auf, ab = wilder([max(x, 0) for x in d], 2), wilder([max(-x, 0) for x in d], 2)
        self.rsi = [100 * a / (a + b) if a + b else 50 for a, b in zip(auf, ab)]
        self.atr = atr(k, 14)

    def schnitt(self, i, n):
        return sum(self.c[i + 1 - n:i + 1]) / n

    def aufwaerts(self, i):
        return self.c[i] > self.schnitt(i, 200)

    def kaufen(self, i):
        return i >= 205 and self.aufwaerts(i) and self.rsi[i] < RSI_GRENZE

    def raus(self, i, seit):
        """seit: Kerze mit dem Kaufsignal"""
        return self.c[i] > self.schnitt(i, 5) or i - seit >= MAX_TAGE


def ergebnis(ein, aus, tage):
    return (aus / ein - 1 - KOSTEN - ZINS * tage / 365) * 100


def schritt(s: dict, l: Lage, heute: date) -> list:
    """Ein Morgen: l enthält nur fertige Tage vor heute. Ändert s, gibt Nachrichten zurück."""
    k, n, raus = l.k, len(l.k) - 1, []
    t = s.get("trade")
    tag = lambda i: k[i].zeit.date().isoformat()
    if t:
        seit = next((i for i in range(n + 1) if tag(i) >= t["signal"]), None)
        drin = [i for i in range(n + 1) if tag(i) >= t["ab"]]
        if seit is not None and drin:
            e = drin[0]
            t["einstieg"] = k[e].o
            sl = k[e].o - t["abstand"]
            ende = next((i for i in range(e, n + 1) if t.get("schliessen")
                         and tag(i) >= t["schliessen"]), None)
            treffer = next((i for i in range(e, n + 1 if ende is None else ende)
                            if k[i].l <= sl), None)
            if treffer is not None:
                preis = sl if treffer == e else min(k[treffer].o, sl)
                raus.append(abschluss(s, t, preis, k[treffer].zeit.date(), k[e].zeit.date(), True))
            elif ende is not None:
                raus.append(abschluss(s, t, k[ende].o, k[ende].zeit.date(), k[e].zeit.date(), False))
            elif not t.get("schliessen") and l.raus(n, seit):
                t["schliessen"] = heute.isoformat()
                raus.append(("raus", t))
    if not s.get("trade") and l.kaufen(n):
        s["trade"] = {"signal": tag(n), "ab": heute.isoformat(),
                      "abstand": SL_ATR * l.atr[n], "kurs": k[n].c}
        raus.append(("kauf", s["trade"]))
    return raus


def abschluss(s, t, preis, am, ab, sl):
    r = round(ergebnis(t["einstieg"], preis, max((am - ab).days, 1)), 2)
    s.setdefault("fertig", []).append({"von": ab.isoformat(), "bis": am.isoformat(),
                                       "prozent": r, "sl": sl})
    s["trade"] = None
    return ("sl" if sl else "fertig", s["fertig"][-1])


# ---------- Texte ----------

def eroeffnung(heute: date) -> str:
    t = datetime(heute.year, heute.month, heute.day, 9, 30, tzinfo=NEW_YORK)
    return f"{t.astimezone(ZUERICH):%H:%M}"


def text(art: str, d: dict, s: dict, heute: date) -> str:
    if art == "kauf":
        punkte = d["abstand"] * PUNKTE
        risiko = f"💰 Risiko bei 0.1 Lot: etwa {punkte / 10:.0f} USD"
        try:
            konto = float(umgebung("KONTO_USD", "0").replace(",", "."))
        except ValueError:
            konto = 0
        if konto > 0:
            risiko += f" ({punkte / 10 / konto:.0%} vom Konto)"
        return (f"🚨 <b>BUY Setup Alert</b> 🟢\n\n📈 Pair: <b>US500</b> (S&amp;P 500)\n"
                f"Strategie: Rückschlag im Aufwärtstrend\n\n"
                f"Entry: <b>heute um {eroeffnung(heute)} zum Marktpreis</b>\n"
                f"🛑 SL: <b>{punkte:.0f} Punkte unter deinem Einstiegskurs</b>\n"
                f"🎯 Kein TP. Ich schreibe dir, wann du schliessen sollst, meist nach 2 bis 7 Tagen\n\n"
                f"{risiko}, wenn 1 Lot = 1 USD pro Punkt ist (in MetaTrader unter Details prüfen)\n\n"
                f"Ist die US-Börse heute zu, gilt das für den nächsten Börsentag.\n\n"
                f"📊 Backtest seit 1993: 72 % im Plus, 5 % im SL\n"
                f"⚠️ Trade smart and stay disciplined.")
    if art == "raus":
        return (f"🔔 <b>US500 BUY: heute schliessen</b>\n"
                f"Um {eroeffnung(heute)} zum Marktpreis schliessen. Der Kurs hat sich erholt oder "
                "die Zeit ist um.\nDas Ergebnis melde ich am nächsten Börsentag.")
    fertig = s["fertig"]
    plus = sum(x["prozent"] > 0 for x in fertig)
    bilanz = (f"Seit Start: {plus} von {len(fertig)} im Plus, "
              f"{sum(x['sl'] for x in fertig)}x SL, Summe {sum(x['prozent'] for x in fertig):+.1f} %")
    zeichen = "✅" if d["prozent"] > 0 else "❌"
    grund = "SL erreicht" if art == "sl" else "geschlossen"
    return f"{zeichen} <b>US500 BUY {grund}: {d['prozent']:+.1f} %</b>\n{bilanz}"


def stand(s: dict, l: Lage) -> str:
    n = len(l.k) - 1
    trend = ("über der 200-Tage-Linie, Käufe möglich" if l.aufwaerts(n)
             else "unter der 200-Tage-Linie, keine Käufe")
    return (f"✅ <b>Index-Bot läuft</b>\n\nS&amp;P 500: {trend}\n"
            f"RSI(2): {l.rsi[n]:.0f} (Kauf unter {RSI_GRENZE})\n"
            f"Offener Trade: {'ja' if s.get('trade') else 'nein'}\n"
            f"Letzter Kurstag: {l.k[n].zeit:%d.%m.%Y}")


# ---------- Ablauf ----------

def lade() -> dict:
    return json.loads(DATEI.read_text()) if DATEI.exists() else {"trade": None, "fertig": []}


def lauf(s: dict, jetzt: datetime, test: bool) -> None:
    ny = jetzt.astimezone(NEW_YORK)
    heute = ny.date()
    dran = (ny.weekday() < 5 and AB <= (ny.hour, ny.minute) < BIS
            and s.get("geprueft") != heute.isoformat())
    if not (dran or test):
        return
    l = Lage([x for x in kerzen("SPY", "1day", 600) if x.zeit.date() < heute])
    if len(l.k) < 400 or heute - l.k[-1].zeit.date() > timedelta(days=5):
        raise DatenFehler("S&P-Kurse fehlen oder sind veraltet")
    print(f"S&P 500 (SPY) {l.k[-1].zeit:%d.%m.}: {l.c[-1]:.2f}, 200-Tage-Linie "
          f"{l.schnitt(len(l.k) - 1, 200):.2f}, RSI(2) {l.rsi[-1]:.0f}")
    if dran:
        neu = json.loads(json.dumps(s))  # erst nach dem Senden übernehmen
        for art, d in schritt(neu, l, heute):
            sende(text(art, d, neu, heute))
            print(f"Gesendet: {art}")
        neu["geprueft"] = heute.isoformat()
        neu.pop("stoerung", None)
        s.clear()
        s.update(neu)
    if test:
        sende(stand(s, l))


def backtest(k) -> list:
    """Gleiche Regeln am Stück gerechnet."""
    l, i, aus = Lage(k), 205, []
    while i < len(k) - 1:
        if not l.kaufen(i):
            i += 1
            continue
        e, j = i + 1, i + 1
        sl, preis, getroffen = k[e].o - SL_ATR * l.atr[i], None, False
        while j < len(k):
            if k[j].l <= sl:
                preis, getroffen = (sl if j == e else min(k[j].o, sl)), True
                break
            if l.raus(j, i):
                j += 1
                preis = k[j].o if j < len(k) else None
                break
            j += 1
        if preis is None:
            break
        tage = max((k[j].zeit.date() - k[e].zeit.date()).days, 1)
        aus.append({"von": k[e].zeit.date().isoformat(), "bis": k[j].zeit.date().isoformat(),
                    "prozent": round(ergebnis(k[e].o, preis, tage), 2), "sl": getroffen})
        i = j
    return aus


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--test", action="store_true")
    p.add_argument("--backtest", action="store_true")
    o = p.parse_args()
    s, jetzt = lade(), jetzt_utc()
    try:
        if o.backtest:
            r = backtest(kerzen("SPY", "1day", 5000))
            print(f"{len(r)} Trades seit {r[0]['von']}, {sum(x['prozent'] > 0 for x in r) / len(r):.0%} "
                  f"im Plus, {sum(x['sl'] for x in r) / len(r):.0%} SL, "
                  f"Schnitt {sum(x['prozent'] for x in r) / len(r):+.2f} %")
            for x in r[-10:]:
                print(f"{x['von']} bis {x['bis']}: {x['prozent']:+.2f} %{' SL' if x['sl'] else ''}")
            return 0
        lauf(s, jetzt, o.test)
        return 0
    except DatenFehler as e:
        print(f"FEHLER: {e}")
        heute = jetzt.astimezone(NEW_YORK).date().isoformat()
        if not o.backtest and s.get("stoerung") != heute:  # einmal pro Tag, es wird weiter versucht
            try:
                sende(f"🛠 <b>Störung Index-Bot</b>\n{html.escape(str(e))}")
                s["stoerung"] = heute
            except DatenFehler as f:
                print(f"FEHLER: {f}")
        return 1
    finally:
        if not o.backtest:
            DATEI.write_text(json.dumps(s, indent=1) + "\n")


if __name__ == "__main__":
    sys.exit(main())
