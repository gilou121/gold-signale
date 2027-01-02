"""Führt Buch über jedes gemeldete Signal: Was wäre daraus geworden?

Gerechnet wird mit den gemeldeten Preisen, nicht mit neu berechneten.
"""
import json
from datetime import datetime, timedelta
from math import sqrt
from pathlib import Path

from maerkte import BOTS, FRUEHER, GOLD, BotArt, Markt
from strategie import M15, Regeln, Setup, verfolge

MAERKTE = {m.symbol: m for m in FRUEHER + tuple(
    m for art in BOTS.values() for m in art.maerkte)}


def datei(art: BotArt) -> Path:
    return Path(__file__).with_name(f"protokoll{art.datei}.json")


def lade(art: BotArt) -> list:
    # Eine kaputte Datei soll auffallen und nicht still überschrieben werden
    d = datei(art)
    eintraege = json.loads(d.read_text()) if d.exists() else []
    for e in eintraege:  # Einträge vor dem 28.12.2026: Ergebnis so lassen, wie es gemeldet wurde
        e.setdefault("r", e["r_tp2"])
        e.setdefault("tp1_gemeldet", False)
    return eintraege


def speichere(eintraege: list, art: BotArt) -> None:
    datei(art).write_text(json.dumps(eintraege, indent=1, ensure_ascii=False) + "\n")


def markt(e: dict) -> Markt:
    return MAERKTE[e.get("symbol", GOLD.symbol)]


def neuer_eintrag(z: Setup, m: Markt) -> dict:
    return {"id": z.id, "symbol": m.symbol, "seite": z.seite, "zeit": z.zeit.isoformat(),
            "unten": round(z.unten, 5), "oben": round(z.oben, 5), "sl": round(z.sl, 5),
            "art": z.art, "checks": [name for name, ok in z.pruefungen if ok],
            "status": "wartet", "ziele": 0, "r": None, "r_tp2": None, "r_geteilt": None,
            "tp1_gemeldet": False, "gemeldet": False}


def als_setup(e: dict) -> Setup:
    return Setup(e["seite"], -1, datetime.fromisoformat(e["zeit"]),
                 e["unten"], e["oben"], e["sl"], [], art=e.get("art", "FVG"))


def ist_offen(e: dict) -> bool:
    """Noch weiter verfolgen (auch wenn der Trade mit SL auf Einstand schon beendet ist)."""
    return e["status"] in ("wartet", "offen")


def laeuft(e: dict) -> bool:
    """Order wartet oder Trade ist offen."""
    return ist_offen(e) and e["r"] is None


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
        e.update(status=z.status, ziele=z.ziele, r=z.r_schutz, r_tp2=z.r_tp2,
                 r_geteilt=z.r_geteilt)


def netto(e: dict) -> float:
    return e["r"] - markt(e).spread / als_setup(e).risiko


def ergebnis_text(e: dict) -> str:
    z, m = als_setup(e), markt(e)
    p = f".{m.stellen}f"
    if e["status"] == "abgelaufen":
        return (f"⌛️ <b>{m.broker} {z.seite} abgelaufen</b>\n"
                f"Die Limit-Order bei {z.einstieg:{p}} wurde nicht erreicht. "
                "Bitte in MetaTrader löschen.")
    if -1 < e["r"] <= 0:
        text = (f"🔒 <b>{m.broker} {z.seite} beendet, voller SL vermieden</b>\n"
                "TP1 war erreicht, danach kam der Kurs zurück zum Entry "
                f"{z.einstieg:{p}}.\n")
        if e["r"] < -0.05:
            verlust = m.usd(-e["r"] * z.risiko, z.einstieg)
            return text + f"Kleiner Verlust: etwa -{verlust:.2f} USD bei 0.01 Lot ({e['r']:.1f} R)"
        return text + "Ergebnis: etwa 0 USD, nur der Spread"
    ziel = z.tp(2) if e["r"] > 0 else z.sl
    usd = m.usd(abs(ziel - z.einstieg), ziel)
    if e["r"] > 0:
        kopf = f"✅ <b>{m.broker} {z.seite} aufgegangen: TP2 erreicht</b>"
        zeile = f"{ziel:{p}} erreicht: <b>+{usd:.2f} USD</b> bei 0.01 Lot (+2 R)"
    else:
        kopf = f"❌ <b>{m.broker} {z.seite} nicht aufgegangen: SL erreicht</b>"
        zeile = f"{ziel:{p}} erreicht: <b>-{usd:.2f} USD</b> bei 0.01 Lot (-1 R)"
    return f"{kopf}\nEntry war {z.einstieg:{p}}\n{zeile}"


def zu_melden(eintraege: list):
    for e in eintraege:
        if not e["gemeldet"] and (e["status"] == "abgelaufen" or e["r"] is not None):
            yield e


def tp1_erreicht(eintraege: list, m: Markt):
    """Trades, bei denen jetzt der SL auf Einstand gehört."""
    for e in eintraege:
        if markt(e) == m and laeuft(e) and e["ziele"] and not e["tp1_gemeldet"]:
            yield e


def tp1_text(e: dict) -> str:
    z, m = als_setup(e), markt(e)
    p = f".{m.stellen}f"
    return (f"🔒 <b>{m.broker} {z.seite}: TP1 erreicht</b>\n"
            f"Jetzt in MetaTrader den SL auf den Entry ziehen: <b>{z.einstieg:{p}}</b>\n"
            f"TP2 bleibt bei {z.tp(2):{p}}.\n\n"
            "Ist der Kurs schon wieder am Entry vorbei und MetaTrader nimmt den SL nicht an: "
            "Trade schliessen.")


def _zeile(titel: str, eintraege: list) -> str:
    fertig = [e for e in eintraege if e["r"] is not None]
    if not fertig:
        return f"{titel}: noch nichts abgeschlossen"
    gut, sl = sum(e["r"] > 0 for e in fertig), sum(e["r"] <= -1 for e in fertig)
    return (f"{titel}: {gut}x TP2, {len(fertig) - gut - sl}x SL vermieden, {sl}x SL. "
            f"Summe {sum(map(netto, fertig)):+.1f} R")


def wochenbericht(eintraege: list, jetzt: datetime, art: BotArt) -> str:
    # Nur die heutige Strategie zählen, sonst vermischen sich alte und neue Ergebnisse
    aktiv = {"FVG"} if art.regeln.fvg else {"Ausbruch"}
    eintraege = [e for e in eintraege if e.get("art", "FVG") in aktiv]
    ab = (jetzt - timedelta(days=7)).isoformat()
    woche = [e for e in eintraege if e["zeit"] > ab]
    fertig = [netto(e) for e in eintraege if e["r"] is not None]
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
            f"Laufen noch: {sum(map(laeuft, eintraege))}\n"
            f"{_zeile('Diese Woche', woche)}\n\n"
            f"<b>Seit Start</b>\n{_zeile('Alle', eintraege)}\n"
            f"{gruppen}\n\n"
            f"{fazit}\n\n"
            f"<i>Gerechnet: alles bei TP2, nach TP1 SL auf Entry, mit Spread. "
            f"Im Backtest: {art.test_quote[0]} % TP2, {art.test_quote[1]} % SL vermieden, "
            f"{art.test_quote[2]} % SL.</i>")
