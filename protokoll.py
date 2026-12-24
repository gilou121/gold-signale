"""Führt Buch über jedes gemeldete Signal: Was wäre daraus geworden?

Gerechnet wird mit den gemeldeten Preisen, nicht mit neu berechneten.
"""
import json
from datetime import datetime, timedelta
from math import sqrt
from pathlib import Path

from maerkte import BOTS, GOLD, BotArt, Markt
from strategie import M15, Regeln, Setup, verfolge

MAERKTE = {m.symbol: m for art in BOTS.values() for m in art.maerkte}


def datei(art: BotArt) -> Path:
    return Path(__file__).with_name(f"protokoll{art.datei}.json")


def lade(art: BotArt) -> list:
    # Eine kaputte Datei soll auffallen und nicht still überschrieben werden
    d = datei(art)
    return json.loads(d.read_text()) if d.exists() else []


def speichere(eintraege: list, art: BotArt) -> None:
    datei(art).write_text(json.dumps(eintraege, indent=1, ensure_ascii=False) + "\n")


def markt(e: dict) -> Markt:
    return MAERKTE[e.get("symbol", GOLD.symbol)]


def neuer_eintrag(z: Setup, m: Markt) -> dict:
    return {"id": z.id, "symbol": m.symbol, "seite": z.seite, "zeit": z.zeit.isoformat(),
            "unten": round(z.unten, 5), "oben": round(z.oben, 5), "sl": round(z.sl, 5),
            "checks": [name for name, ok in z.pruefungen if ok],
            "status": "wartet", "ziele": 0, "r_tp2": None, "r_geteilt": None,
            "gemeldet": False}


def als_setup(e: dict) -> Setup:
    return Setup(e["seite"], -1, datetime.fromisoformat(e["zeit"]),
                 e["unten"], e["oben"], e["sl"], [])


def ist_offen(e: dict) -> bool:
    return e["status"] in ("wartet", "offen")


def aktualisiere(eintraege: list, m: Markt, m15: list) -> None:
    """Rechnet alle offenen Signale dieses Marktes mit den fertigen Kerzen neu durch."""
    stelle = {x.zeit + M15: i for i, x in enumerate(m15)}
    for e in filter(ist_offen, eintraege):
        z = als_setup(e)
        if markt(e) != m:
            continue
        if z.zeit not in stelle:
            continue  # Startkerze nicht in den Daten: lieber nichts behaupten
        z.index = stelle[z.zeit]
        verfolge(z, m15, Regeln().max_alter)
        e.update(status=z.status, ziele=z.ziele, r_tp2=z.r_tp2, r_geteilt=z.r_geteilt)


def netto(e: dict) -> float:
    return e["r_tp2"] - markt(e).spread / als_setup(e).risiko


def ergebnis_text(e: dict) -> str:
    z, m = als_setup(e), markt(e)
    p = f".{m.stellen}f"
    if e["status"] == "abgelaufen":
        return (f"⌛️ <b>{m.broker} {z.seite} abgelaufen</b>\n"
                f"Die Limit-Order bei {z.einstieg:{p}} wurde nicht erreicht. "
                "Bitte in MetaTrader löschen.")
    ziel = z.tp(2) if e["r_tp2"] > 0 else z.sl
    usd = m.usd(abs(ziel - z.einstieg), ziel)
    if e["r_tp2"] > 0:
        kopf = f"✅ <b>{m.broker} {z.seite} aufgegangen: TP2 erreicht</b>"
        zeile = f"{ziel:{p}} erreicht: <b>+{usd:.2f} USD</b> bei 0.01 Lot (+2 R)"
    else:
        kopf = f"❌ <b>{m.broker} {z.seite} nicht aufgegangen: SL erreicht</b>"
        zeile = f"{ziel:{p}} erreicht: <b>-{usd:.2f} USD</b> bei 0.01 Lot (-1 R)"
        if e["ziele"]:
            zeile += f"\nTP{e['ziele']} war vorher erreicht."
    return f"{kopf}\nEntry war {z.einstieg:{p}}\n{zeile}"


def zu_melden(eintraege: list):
    for e in eintraege:
        if not e["gemeldet"] and (e["status"] == "abgelaufen" or e["r_tp2"] is not None):
            yield e


def _zeile(titel: str, eintraege: list) -> str:
    fertig = [e for e in eintraege if e["r_tp2"] is not None]
    if not fertig:
        return f"{titel}: noch nichts abgeschlossen"
    gut = sum(e["r_tp2"] > 0 for e in fertig)
    return (f"{titel}: {gut} von {len(fertig)} aufgegangen ({gut / len(fertig):.0%}), "
            f"Summe {sum(map(netto, fertig)):+.1f} R")


def wochenbericht(eintraege: list, jetzt: datetime, art: BotArt) -> str:
    ab = (jetzt - timedelta(days=7)).isoformat()
    woche = [e for e in eintraege if e["zeit"] > ab]
    fertig = [netto(e) for e in eintraege if e["r_tp2"] is not None]
    n = len(fertig)
    if n < 30:
        fazit = f"Noch {30 - n} abgeschlossene Signale, bis man etwas ablesen kann."
    else:
        mittel = sum(fertig) / n
        fehler = 1.96 * sqrt(sum((x - mittel) ** 2 for x in fertig) / (n - 1) / n)
        fazit = f"Schnitt {mittel:+.2f} R pro Trade (Backtest: {art.test_schnitt:+.2f} R). "
        if mittel + fehler < 0:
            fazit += "⛔️ Klar im Minus: nicht mehr nach den Signalen handeln."
        elif mittel - fehler > 0:
            fazit += "Bisher klar im Plus."
        else:
            fazit += "Das kann noch Zufall sein."
    teile = [("BUY", [e for e in eintraege if e["seite"] == "BUY"]),
             ("SELL", [e for e in eintraege if e["seite"] == "SELL"])]
    if len(art.maerkte) > 1:
        teile += [(m.broker, [e for e in eintraege if markt(e) == m]) for m in art.maerkte]
    gruppen = "\n".join(_zeile(*t) for t in teile)
    return (f"📊 <b>Wochenbilanz {art.name}</b>\n\n"
            f"Neue Signale: {len(woche)}\n"
            f"Nicht ausgeführt: {sum(e['status'] == 'abgelaufen' for e in woche)}\n"
            f"Laufen noch: {sum(map(ist_offen, eintraege))}\n"
            f"{_zeile('Diese Woche', woche)}\n\n"
            f"<b>Seit Start</b>\n{_zeile('Alle', eintraege)}\n"
            f"{gruppen}\n\n"
            f"{fazit}\n\n"
            f"<i>Gerechnet: alles bei TP2, SL bleibt stehen, mit Spread. "
            f"Zum Vergleich: Im Backtest gingen {art.test_treffer} % auf.</i>")
