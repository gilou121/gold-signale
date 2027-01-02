"""Lässt die Checkliste über alte Kurse laufen und zählt, was herausgekommen wäre.

  python3 backtest.py --monate 12
  python3 backtest.py --bot forex --monate 6
"""
import argparse
import os
import sys
from datetime import timedelta
from math import sqrt

from daten import DatenFehler, kerzen, nur_handelszeit
from maerkte import BOTS
from signal_bot import in_stunden
from strategie import H4, M15, analysiere, jetzt_utc


def lade(symbol, intervall, ab):
    alle, bis = {}, None
    while True:
        teil = kerzen(symbol, intervall, 5000, bis)
        neu = [x for x in teil if x.zeit not in alle]
        alle.update((x.zeit, x) for x in neu)
        if not neu or teil[0].zeit <= ab or len(teil) < 4000:
            return [alle[t] for t in sorted(alle) if t >= ab]
        bis = teil[0].zeit


def bereich(r):
    n = len(r)
    mittel = sum(r) / n
    fehler = sqrt(sum((x - mittel) ** 2 for x in r) / max(n - 1, 1) / n)
    return mittel, mittel - 1.96 * fehler, mittel + 1.96 * fehler


def zeile(name, r):
    if not r:
        return f"| {name} | 0 | - | - | - | - |"
    return (f"| {name} | {len(r)} | {sum(x > 0 for x in r) / len(r):.0%} | "
            f"{sum(x <= -1 for x in r) / len(r):.0%} | "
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


def nur_eins_pro_richtung(setups):
    """Wie der Bot: kein neues Signal, solange eines mit derselben Dollar-Richtung läuft."""
    frei, aus = {}, []
    for m, z in sorted(setups, key=lambda t: t[1].zeit):
        d = m.dollar(z.seite)
        if d in frei and (frei[d] is None or z.zeit < frei[d]):
            continue
        frei[d] = z.ende_schutz or (z.ende_zeit if z.status == "abgelaufen" else None)
        aus.append((m, z))
    return aus


def bericht(titel, setups) -> str:
    """setups: Liste (Markt, Setup), beliebig gemischt"""
    setups = sorted(setups, key=lambda t: t[1].zeit)
    fertig = [(m, z) for m, z in setups if z.status == "fertig"]
    aus = [f"# {titel}", "",
           f"Setups: {len(setups)}, davon ausgeführt und beendet: {len(fertig)}", ""]
    if not fertig:
        return "\n".join(aus + ["Keine abgeschlossenen Trades."])
    teile = {"Je 1/3 bei TP1, TP2, TP3 (nach TP1 SL auf Einstand)": "r_geteilt",
             "Alles bei TP2, nach TP1 SL auf Einstand (so rechnet der Bot)": "r_schutz",
             "Alles bei TP2, SL bleibt stehen": "r_tp2"}
    for name, feld in teile.items():
        netto = [(m, z, getattr(z, feld) - m.spread / z.risiko) for m, z in fertig]
        r = [x for _, _, x in netto]
        _, lo, hi = bereich(r)
        aus += [f"## {name}", "", "| | Trades | im Plus | voller SL | Schnitt pro Trade | Summe |",
                "|---|---|---|---|---|---|", zeile("**Alle**", r)]
        aus += [zeile(s, [x for _, z, x in netto if z.seite == s]) for s in ("BUY", "SELL")]
        maerkte = list(dict.fromkeys(m.broker for m, _, _ in netto))
        if len(maerkte) > 1:
            aus += [zeile(n, [x for m, _, x in netto if m.broker == n]) for n in maerkte]
        arten = sorted({z.art for _, z, _ in netto})
        if len(arten) > 1:
            aus += [zeile(a, [x for _, z, x in netto if z.art == a]) for a in arten]
        aus += [zeile(str(j), [x for _, z, x in netto if z.zeit.year == j])
                for j in sorted({z.zeit.year for _, z in fertig})]
        aus += ["", f"- **Urteil: {urteil(r)}**",
                f"- Schnitt pro Trade, 95-%-Bereich: {lo:+.2f} R bis {hi:+.2f} R",
                f"- Grösster Rückgang: {rueckgang(r):.1f} R", ""]
    for m in dict.fromkeys(m for m, _ in fertig):
        q = sorted(z.risiko for n, z in fertig if n == m)
        a = q[len(q) // 2]
        kurs = fertig[-1][1].einstieg if len(q) == len(fertig) else next(
            z.einstieg for n, z in reversed(fertig) if n == m)
        aus.append(f"- {m.broker}: mittlerer SL-Abstand {m.abstand(a)} = "
                   f"{m.usd(a, kurs):.2f} USD bei 0.01 Lot, Spread {m.spread:g}")
    aus += ["", "## Letzte Signale", "", "| Zeit (UTC) | | Ergebnis |", "|---|---|---|"]
    for m, z in setups[-15:]:
        stand = z.status if z.r_schutz is None else f"{z.r_schutz:+.1f} R"
        aus.append(f"| {z.zeit:%d.%m. %H:%M} | {m.broker} {z.seite} {z.art} | {stand} |")
    return "\n".join(aus + ["", "Ohne Swap und Slippage. Nachrichten sind nicht "
                            "herausgefiltert. 1 R = der Betrag, den du pro Trade riskierst."])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--bot", choices=sorted(BOTS), default="gold")
    p.add_argument("--monate", type=int, default=12)
    o = p.parse_args()
    art, jetzt = BOTS[o.bot], jetzt_utc()
    ab = jetzt - timedelta(days=30.5 * o.monate)
    alle = []
    try:
        for m in art.maerkte:
            # H4 braucht Vorlauf für den Jahrestrend
            h4 = nur_handelszeit(lade(m.symbol, "4h", ab - timedelta(days=400)), 16, m.pause)
            m15 = nur_handelszeit(lade(m.symbol, "15min", ab), 1, m.pause)
            alle += rechne(m, art, m15, h4, jetzt)
    except DatenFehler as e:
        print(f"FEHLER: {e}")
        return 1
    text = bericht(f"Backtest {art.name}, {ab:%d.%m.%Y} bis {jetzt:%d.%m.%Y}",
                   nur_eins_pro_richtung(alle))
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")
    return 0


def rechne(m, art, m15, h4, jetzt):
    m15 = [x for x in m15 if x.zeit + M15 <= jetzt]
    h4 = [x for x in h4 if x.zeit + H4 <= jetzt]
    return [(m, z) for z in analysiere(m15, h4, art.regeln) if in_stunden(z, art)]


if __name__ == "__main__":
    sys.exit(main())
