"""Lässt die Checkliste über alte Kurse laufen und zählt, was herausgekommen wäre.

  python3 backtest.py --monate 12 --spread 0.30
"""
import argparse
import os
import sys
import time
from datetime import timedelta
from math import sqrt

from daten import DatenFehler, kerzen, nur_handelszeit
from strategie import H4, M15, Regeln, analysiere, ergebnis, jetzt_utc


def lade(symbol, intervall, ab):
    alle, bis = {}, None
    while True:
        teil = kerzen(symbol, intervall, 5000, bis)
        neu = [x for x in teil if x.zeit not in alle]
        alle.update((x.zeit, x) for x in neu)
        if not neu or teil[0].zeit <= ab or len(teil) < 4000:
            return [alle[t] for t in sorted(alle) if t >= ab]
        bis = teil[0].zeit
        time.sleep(8)  # Gratis-Limit: 8 Abfragen pro Minute


def zeile(name, werte):
    """werte: Liste (gewonnen, Ergebnis in R nach Spread)"""
    n = len(werte)
    if not n:
        return f"| {name} | 0 | - | - | - |"
    r = [w[1] for w in werte]
    return (f"| {name} | {n} | {sum(w[0] for w in werte) / n:.0%} | "
            f"{sum(r) / n:+.2f} R | {sum(r):+.1f} R |")


def bericht(m15, zonen, spread) -> str:
    trades, offen = [], 0
    for z in zonen:
        if z.status != "einstieg":
            continue
        aus = ergebnis(z, m15[z.einstieg_index + 1:])
        if aus is None:
            offen += 1
            continue
        brutto = 2.0 if aus == "TP" else -1.0
        trades.append((z, (aus == "TP", brutto - spread / z.risiko)))
    kopf = [f"# Backtest {m15[0].zeit:%d.%m.%Y} bis {m15[-1].zeit:%d.%m.%Y}", "",
            f"Setups: {len(zonen)}, davon mit Einstieg: {len(trades) + offen}, "
            f"noch offen: {offen}", ""]
    if not trades:
        return "\n".join(kopf + ["Keine abgeschlossenen Trades."])
    alle = [w for _, w in trades]
    tab = ["| | Trades | Treffer | Schnitt pro Trade | Summe |", "|---|---|---|---|---|",
           zeile("**Alle**", alle)]
    for s in ("LONG", "SHORT"):
        tab.append(zeile(s, [w for z, w in trades if z.seite == s]))
    for q in sorted({(z.einstieg_zeit.year, (z.einstieg_zeit.month + 2) // 3)
                     for z, _ in trades}):
        tab.append(zeile(f"{q[0]} Q{q[1]}", [
            w for z, w in trades
            if (z.einstieg_zeit.year, (z.einstieg_zeit.month + 2) // 3) == q]))
    stand = hoch = tief = 0.0
    for r in (w[1] for _, w in sorted(trades, key=lambda t: t[0].einstieg_zeit)):
        stand += r
        hoch = max(hoch, stand)
        tief = max(tief, hoch - stand)
    n = len(alle)
    mittel = sum(w[1] for w in alle) / n
    fehler = sqrt(sum((w[1] - mittel) ** 2 for w in alle) / max(n - 1, 1) / n)
    lo, hi = mittel - 1.96 * fehler, mittel + 1.96 * fehler
    if n < 30:
        urteil = f"Nur {n} Trades: zu wenig für eine Aussage."
    elif lo > 0:
        urteil = "Im Test klar positiv. Das ist keine Garantie für die Zukunft."
    elif hi < 0:
        urteil = "Im Test klar negativ. So nicht handeln."
    else:
        urteil = "Nicht von Zufall zu unterscheiden. Ein Vorteil ist nicht belegt."
    risiken = sorted(z.risiko for z, _ in trades)
    return "\n".join(kopf + tab + [
        "", f"- **Urteil: {urteil}**",
        f"- Schnitt pro Trade, 95-%-Bereich: {lo:+.2f} R bis {hi:+.2f} R",
        f"- Grösster Rückgang: {tief:.1f} R",
        f"- Mittlerer SL-Abstand: {risiken[n // 2]:.2f} USD "
        "(= Risiko in USD bei 0.01 Lot)",
        f"- Gerechnet mit {spread:.2f} USD Spread, ohne Kommission, Swap und Slippage",
        "- 1 R = der Betrag, den du pro Trade riskierst. Bei 2:1 sind ohne Kosten "
        "33 % Treffer nötig, um nicht zu verlieren.",
        "- US-Nachrichten sind hier nicht herausgefiltert. Trifft eine Kerze SL und TP, "
        "zählt SL."])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--monate", type=int, default=12)
    p.add_argument("--spread", type=float, default=0.30)
    p.add_argument("--ohne-sweep", action="store_true")
    o = p.parse_args()
    jetzt = jetzt_utc()
    ab = jetzt - timedelta(days=30.5 * o.monate)
    symbol = os.environ.get("SYMBOL") or "XAU/USD"
    try:
        # H4 braucht Vorlauf für die EMA200
        h4 = nur_handelszeit(lade(symbol, "4h", ab - timedelta(days=130)), 16)
        m15 = nur_handelszeit(lade(symbol, "15min", ab))
    except DatenFehler as e:
        print(f"FEHLER: {e}")
        return 1
    m15 = [x for x in m15 if x.zeit + M15 <= jetzt]
    h4 = [x for x in h4 if x.zeit + H4 <= jetzt]
    text = bericht(m15, analysiere(m15, h4, Regeln(sweep_noetig=not o.ohne_sweep)), o.spread)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
