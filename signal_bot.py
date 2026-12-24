"""Prüft XAU/USD gegen die Checkliste und meldet Treffer per Telegram.

Der Bot meldet nur. Er kann keine Orders aufgeben.

  python3 signal_bot.py          normaler Lauf
  python3 signal_bot.py --test   schickt zusätzlich eine Testnachricht
"""
import html
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from daten import DatenFehler, kerzen, nur_handelszeit, us_termine
from strategie import (M15, Regeln, Zone, analysiere, ergebnis, h4_trend,
                       H4, jetzt_utc, markt_offen)

ZUERICH = ZoneInfo("Europe/Zurich")
STATE = Path(__file__).with_name("state.json")
NICHT_MEHR_MELDEN = timedelta(minutes=90)  # ältere Ereignisse nicht nachreichen
VERSPAETET = timedelta(minutes=20)
NEWS_VORHER = timedelta(minutes=60)
NEWS_NACHHER = timedelta(minutes=30)
USD_PRO_PUNKT = 1.0   # Gold, 0.01 Lot = 1 Unze: 1 USD Kursbewegung = 1 USD
RISIKO_WARNUNG = 2.0  # Prozent des Kontos


def umgebung(name: str, ersatz: str = "") -> str:
    return os.environ.get(name, "").strip() or ersatz


def sende(text: str) -> None:
    token, chat = umgebung("TELEGRAM_TOKEN"), umgebung("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise DatenFehler("Secret TELEGRAM_TOKEN oder TELEGRAM_CHAT_ID fehlt")
    daten = json.dumps({"chat_id": chat, "text": text, "parse_mode": "HTML",
                        "disable_web_page_preview": True}).encode()
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     daten, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=25):
            return
    except urllib.error.HTTPError as e:
        hilfe = {400: "Chat-ID falsch, oder dem Bot wurde noch kein /start geschickt",
                 401: "Token falsch", 403: "Bot ist blockiert", 404: "Token falsch"}
        grund = f"HTTP {e.code}: {hilfe.get(e.code, 'unbekannter Grund')}"
    except (OSError, ValueError) as e:
        grund = type(e).__name__  # der volle Fehlertext könnte den Token enthalten
    raise DatenFehler(f"Telegram: {grund}")


def lade_state() -> dict:
    try:
        s = json.loads(STATE.read_text())
        return s if isinstance(s.get("gemeldet"), dict) else {"gemeldet": {}}
    except (OSError, ValueError, AttributeError):
        return {"gemeldet": {}}


def speichere_state(s: dict, jetzt: datetime) -> None:
    grenze = (jetzt - timedelta(days=7)).isoformat()
    s["gemeldet"] = {k: v for k, v in s["gemeldet"].items() if v > grenze}
    # Ändert sich jede Woche, damit GitHub den Zeitplan nicht wegen Inaktivität abschaltet.
    s["woche"] = f"{jetzt:%G-W%V}"
    STATE.write_text(json.dumps(s, indent=2, sort_keys=True) + "\n")


# ---------- Texte ----------

def uhr(t: datetime) -> str:
    return t.astimezone(ZUERICH).strftime("%d.%m. %H:%M")


def news_text(termine, jetzt: datetime) -> str:
    if termine is None:
        return "⚠️ Nachrichtenkalender nicht erreichbar. Bitte selbst prüfen."
    nah = [(t, n) for t, n in termine if jetzt - NEWS_NACHHER <= t <= jetzt + NEWS_VORHER]
    if not nah:
        return "🗞 Keine wichtigen US-Nachrichten in den nächsten 60 Minuten."
    zeilen = [f"• {uhr(t)} {html.escape(n)}" for t, n in nah]
    return "⛔️ <b>US-NACHRICHTEN: laut deiner Regel nicht handeln</b>\n" + "\n".join(zeilen)


def begruendung(z: Zone) -> str:
    long = z.seite == "LONG"
    zeilen = [f"• H4-Trend {'aufwärts' if long else 'abwärts'}: Kurs "
              f"{'&gt; EMA50 &gt; EMA200' if long else '&lt; EMA50 &lt; EMA200'}"]
    if z.sweep_preis is not None:
        zeilen.append(f"• Sweep: {'Tief' if long else 'Hoch'} {z.sweep_preis:.2f} "
                      f"geholt ({uhr(z.sweep_zeit)})")
    zeilen += [f"• Impulskerze {z.impuls_x:.1f} ATR", f"• FVG {z.luecke_x:.1f} ATR"]
    return "\n".join(zeilen)


def setup_text(z: Zone, news: str) -> str:
    pfeil = "🟢" if z.seite == "LONG" else "🔴"
    return (f"👀 <b>Setup gebildet: Gold {z.seite}</b> {pfeil}\n"
            f"<b>Noch nicht einsteigen.</b> Auf den Rücklauf warten.\n\n"
            f"Zone: {z.unten:.2f} bis {z.oben:.2f}\n"
            f"50-%-Marke: {z.mitte:.2f}\n"
            f"Zeit: {uhr(z.zeit)}\n\n{begruendung(z)}\n\n{news}")


def risiko_text(z: Zone) -> str:
    usd = z.risiko * USD_PRO_PUNKT
    text = f"Risiko: {z.risiko:.2f} USD Kursabstand = {usd:.2f} USD bei 0.01 Lot"
    try:
        konto = float(umgebung("KONTO_USD", "0").replace(",", "."))
    except ValueError:
        konto = 0
    if konto > 0:
        prozent = usd / konto * 100
        text += f" ({prozent:.1f} % vom Konto)"
        if prozent > RISIKO_WARNUNG:
            text += f"\n⚠️ Über {RISIKO_WARNUNG:.0f} % Risiko. 0.01 Lot ist hier zu gross."
    return text


def einstieg_text(z: Zone, kurs: float, danach: list, jetzt: datetime, news: str) -> str:
    alter = jetzt - z.einstieg_zeit
    minuten = int(alter.total_seconds() // 60)
    richtung = 1 if z.seite == "LONG" else -1
    vorsprung = (kurs - z.einstieg) * richtung
    schon = ergebnis(z, danach)
    if schon:
        kopf = f"❌ <b>Verpasst: {schon} wurde schon erreicht. Nicht mehr einsteigen.</b>\n"
    elif vorsprung > 0.25 * z.risiko:
        kopf = "⚠️ <b>Der Kurs ist schon weggelaufen. Nicht hinterherlaufen.</b>\n"
    elif alter > VERSPAETET:
        kopf = f"⚠️ <b>Meldung ist {minuten} Minuten alt. Chart prüfen.</b>\n"
    else:
        kopf = ""
    pfeil = "🟢" if z.seite == "LONG" else "🔴"
    return (f"🎯 <b>Einstieg: Gold {z.seite}</b> {pfeil}\n{kopf}\n"
            f"Einstieg: <b>{z.einstieg:.2f}</b>\n"
            f"SL: <b>{z.sl:.2f}</b>\n"
            f"TP: <b>{z.tp:.2f}</b> (2:1)\n"
            f"Kurs jetzt: {kurs:.2f}\n"
            f"{risiko_text(z)}\n"
            f"Signalkerze geschlossen: {uhr(z.einstieg_zeit)} (vor {minuten} Min.)\n\n"
            f"{begruendung(z)}\n"
            f"• Rücklauf bis {z.mitte:.2f}, Kerze schliesst in Trendrichtung\n\n"
            f"{news}\n"
            f"Spread und Kurs bei IC Markets selbst prüfen. Kein Auto-Trade.")


def test_text(m15, h4, zonen, jetzt: datetime) -> str:
    trend = {1: "aufwärts (nur Long)", -1: "abwärts (nur Short)", 0: "unklar (nichts tun)"}
    fertig = [x for x in h4 if x.zeit + H4 <= jetzt]
    aktiv = [z for z in zonen if z.status == "aktiv"]
    termine = us_termine(jetzt)
    kommend = [(t, n) for t, n in termine or [] if t > jetzt]
    if termine is None:
        naechster = "Kalender gerade nicht erreichbar"
    elif kommend:
        naechster = f"{uhr(kommend[0][0])} {html.escape(kommend[0][1])}"
    else:
        naechster = "diese Woche keiner mehr"
    return (f"✅ <b>Bot läuft</b>\n\n"
            f"Gold: {m15[-1].c:.2f} (Kerze von {uhr(m15[-1].zeit)})\n"
            f"H4-Trend: {trend[h4_trend(fertig, Regeln())[-1]]}\n"
            f"Markt: {'offen' if markt_offen(jetzt) else 'geschlossen'}\n"
            f"Aktive Zonen: {len(aktiv)}\n"
            f"Nächster wichtiger US-Termin: {naechster}")


# ---------- Ablauf ----------

def meldungen(zonen, m15, jetzt: datetime, state: dict):
    """Liefert (Schlüssel, Art, Zone) für alles, was frisch und noch nicht gemeldet ist."""
    for z in zonen:
        if z.status == "einstieg" and jetzt - z.einstieg_zeit <= NICHT_MEHR_MELDEN:
            art = "einstieg"
        elif z.status == "aktiv" and jetzt - z.zeit <= NICHT_MEHR_MELDEN:
            art = "setup"
        else:
            continue
        schluessel = f"{art}-{z.id}"
        if schluessel not in state["gemeldet"]:
            yield schluessel, art, z


def lauf(test: bool, state: dict, jetzt: datetime) -> None:
    if not markt_offen(jetzt) and not test:
        print("Markt geschlossen, nichts zu tun.")
        return
    symbol = umgebung("SYMBOL", "XAU/USD")
    regeln = Regeln(sweep_noetig=umgebung("REQUIRE_SWEEP", "true").lower() != "false")
    m15 = nur_handelszeit(kerzen(symbol, "15min", 1000))
    h4 = nur_handelszeit(kerzen(symbol, "4h", 1000), 16)
    if len(m15) < 100 or len(h4) <= regeln.ema_vorlauf:
        raise DatenFehler(f"Zu wenig Kursdaten (M15: {len(m15)}, H4: {len(h4)})")
    fertig = [x for x in m15 if x.zeit + M15 <= jetzt]
    zonen = analysiere(fertig, h4, regeln)
    print(f"Letzte Kerze {m15[-1].zeit:%d.%m. %H:%M} UTC, Kurs {m15[-1].c:.2f}, "
          f"aktive Zonen: {sum(z.status == 'aktiv' for z in zonen)}")

    if test:
        sende(test_text(m15, h4, zonen, jetzt))
        print("Testnachricht gesendet.")
    elif jetzt - m15[-1].zeit > timedelta(minutes=60):
        print("Kursdaten sind über 60 Minuten alt (Feiertag oder Störung).")

    offen = list(meldungen(zonen, m15, jetzt, state))
    if offen:
        news = news_text(us_termine(jetzt), jetzt)
        for schluessel, art, z in offen:
            if art == "setup":
                sende(setup_text(z, news))
            else:
                danach = m15[z.einstieg_index + 1:]
                sende(einstieg_text(z, m15[-1].c, danach, jetzt, news))
            state["gemeldet"][schluessel] = jetzt.isoformat()
            print(f"Gesendet: {schluessel}")
    state.pop("stoerung", None)


def main() -> int:
    jetzt, state = jetzt_utc(), lade_state()
    test = "--test" in sys.argv
    try:
        lauf(test, state, jetzt)
        return 0
    except DatenFehler as e:
        print(f"FEHLER: {e}")
        # Höchstens alle 6 Stunden melden, sonst kommt bei Störungen alle 15 Min. etwas.
        if state.get("stoerung", "") < (jetzt - timedelta(hours=6)).isoformat():
            try:
                sende(f"🛠 <b>Bot-Störung</b>\n{html.escape(str(e))}\n"
                      "Bis das behoben ist, kommen keine Signale.")
                state["stoerung"] = jetzt.isoformat()
            except DatenFehler as f:
                print(f"FEHLER: {f}")
        return 1
    finally:
        speichere_state(state, jetzt)


if __name__ == "__main__":
    sys.exit(main())
