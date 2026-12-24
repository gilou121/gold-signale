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
from strategie import H4, M15, Regeln, analysiere, jetzt_utc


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


def bereich(r):
    n = len(r)
    mittel = sum(r) / n
    fehler = sqrt(sum((x - mittel) ** 2 for x in r) / max(n - 1, 1) / n)
    return mittel, mittel - 1.96 * fehler, mittel + 1.96 * fehler


def zeile(name, r):
    if not r:
        return f"| {name} | 0 | - | - | - |"
    return (f"| {name} | {len(r)} | {sum(x > 0 for x in r) / len(r):.0%} | "
            f"{sum(r) / len(r):+.2f} R | {sum(r):+.1f} R |")


def rueckgang(r):
    stand = hoch = tief = 0.0
    for x in r:
        stand += x
        hoch = max(hoch, stand)
        tief = max(tief, hoch - stand)
    return tief


def urteil(r):
    _, lo, hi = bereich(r)
    if len(r) < 30:
        return "zu wenige Trades für eine Aussage"
    if lo > 0:
        return "im Test leicht positiv, keine Garantie für die Zukunft"
    if hi < 0:
        return "im Test klar negativ, so nicht handeln"
    return "nicht von Zufall zu unterscheiden"


def bericht(m15, setups, spread) -> str:
    fertig = [z for z in setups if z.status == "fertig"]
    kopf = [f"# Backtest {m15[0].zeit:%d.%m.%Y} bis {m15[-1].zeit:%d.%m.%Y}", "",
            f"Setups: {len(setups)}, davon ausgeführt und beendet: {len(fertig)}", ""]
    if not fertig:
        return "\n".join(kopf + ["Keine abgeschlossenen Trades."])
    teile = {"Je 1/3 bei TP1, TP2, TP3 (nach TP1 SL auf Einstand)": "r_geteilt",
             "Alles bei TP2 (geht mit 0.01 Lot)": "r_tp2"}
    aus = kopf
    for titel, feld in teile.items():
        netto = [(z, getattr(z, feld) - spread / z.risiko) for z in fertig]
        r = [x for _, x in netto]
        _, lo, hi = bereich(r)
        aus += [f"## {titel}", "", "| | Trades | im Plus | Schnitt pro Trade | Summe |",
                "|---|---|---|---|---|", zeile("**Alle**", r)]
        aus += [zeile(s, [x for z, x in netto if z.seite == s]) for s in ("BUY", "SELL")]
        aus += [zeile(str(j), [x for z, x in netto if z.zeit.year == j])
                for j in sorted({z.zeit.year for z in fertig})]
        aus += ["", f"- **Urteil: {urteil(r)}**",
                f"- Schnitt pro Trade, 95-%-Bereich: {lo:+.2f} R bis {hi:+.2f} R",
                f"- Grösster Rückgang: {rueckgang(r):.1f} R", ""]
    risiken = sorted(z.risiko for z in fertig)
    return "\n".join(aus + [
        f"Mittlerer SL-Abstand: {risiken[len(risiken) // 2]:.2f} USD "
        "(= Risiko in USD bei 0.01 Lot). "
        f"Gerechnet mit {spread:.2f} USD Spread, ohne Kommission, Swap und Slippage. "
        "US-Nachrichten sind nicht herausgefiltert. "
        "1 R = der Betrag, den du pro Trade riskierst."])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--monate", type=int, default=12)
    p.add_argument("--spread", type=float, default=0.30)
    p.add_argument("--mit-sweep", action="store_true")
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
    text = bericht(m15, analysiere(m15, h4, Regeln(sweep_noetig=o.mit_sweep)), o.spread)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
