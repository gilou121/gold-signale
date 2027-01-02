"""Prüft Gold oder Währungspaare gegen die Regeln und meldet Treffer per Telegram.

Der Bot meldet nur. Er kann keine Orders aufgeben.

  python3 signal_bot.py                 Gold
  python3 signal_bot.py --bot forex     Währungspaare
  python3 signal_bot.py --test          schickt zusätzlich eine Testnachricht
"""
import argparse
import html
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import protokoll
from daten import DatenFehler, h4_kerzen, kerzen, nur_handelszeit, termine
from maerkte import BOTS, USD_KURS, BotArt, Markt
from strategie import (H4, M15, NEW_YORK, Regeln, Setup, analysiere, h4_trend, jahres_trend,
                       jetzt_utc, markt_offen)

ZUERICH = ZoneInfo("Europe/Zurich")
NICHT_MEHR_MELDEN = timedelta(minutes=90)  # ältere Ereignisse nicht nachreichen
VERSPAETET = timedelta(minutes=20)
NEWS_VORHER = timedelta(minutes=60)
NEWS_NACHHER = timedelta(minutes=30)
AUSBRUCH_FRISCH = timedelta(minutes=20)  # Einstieg zum Marktpreis: später nicht mehr melden
MAX_ABSTAND = 0.25  # so weit (in R) darf der Kurs beim Ausbruch schon weg sein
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


def state_datei(art: BotArt) -> Path:
    return Path(__file__).with_name(f"state{art.datei}.json")


def lade_state(art: BotArt) -> dict:
    try:
        s = json.loads(state_datei(art).read_text())
        return s if isinstance(s.get("gemeldet"), dict) else {"gemeldet": {}}
    except (OSError, ValueError, AttributeError):
        return {"gemeldet": {}}


def speichere_state(s: dict, jetzt: datetime, art: BotArt) -> None:
    grenze = (jetzt - timedelta(days=7)).isoformat()
    s["gemeldet"] = {k: v for k, v in s["gemeldet"].items() if v > grenze}
    # Ändert sich jede Woche, damit GitHub den Zeitplan nicht wegen Inaktivität abschaltet.
    s["woche"] = f"{jetzt:%G-W%V}"
    state_datei(art).write_text(json.dumps(s, indent=2, sort_keys=True) + "\n")


# ---------- Texte ----------

def uhr(t: datetime) -> str:
    return t.astimezone(ZUERICH).strftime("%d.%m. %H:%M")


def news_text(alle, jetzt: datetime, m: Markt) -> str:
    if alle is None:
        return "⚠️ Nachrichtenkalender nicht erreichbar. Bitte selbst prüfen."
    nah = [(t, w, n) for t, w, n in alle if w in m.waehrungen
           and jetzt - NEWS_NACHHER <= t <= jetzt + NEWS_VORHER]
    if not nah:
        return (f"🗞 Keine wichtigen Nachrichten ({'/'.join(m.waehrungen)}) "
                "in den nächsten 60 Minuten.")
    zeilen = [f"• {uhr(t)} {w}: {html.escape(n)}" for t, w, n in nah]
    return "⛔️ <b>WICHTIGE NACHRICHTEN: laut deiner Regel nicht handeln</b>\n" + "\n".join(zeilen)


def risiko_text(z: Setup, m: Markt) -> str:
    usd = m.usd(z.risiko, z.sl)
    text = f"💰 Risiko bei 0.01 Lot: {usd:.2f} USD, SL-Abstand {m.abstand(z.risiko)}"
    try:
        konto = float(umgebung("KONTO_USD", "0").replace(",", "."))
    except ValueError:
        konto = 0
    if konto > 0:
        prozent = usd / konto * 100
        text += f"\n📐 Das sind {prozent:.1f} % vom Konto"
        if prozent > RISIKO_WARNUNG:
            text += f"\n⚠️ Über {RISIKO_WARNUNG:.0f} % Risiko, für dein Konto zu gross"
    return text


def gueltig_bis(z: Setup, pause: bool = True) -> datetime:
    """Zählt nur Kerzen, in denen gehandelt wird (Tagespause und Wochenende nicht)."""
    t, rest = z.zeit, Regeln().max_alter
    while rest:
        rest -= markt_offen(t, pause)
        t += M15
    return t


def setup_text(z: Setup, m: Markt, kurs: float, jetzt: datetime, news: str,
               hinweis: str = "") -> str:
    p = f".{m.stellen}f"
    kauf = z.seite == "BUY"
    alter = int((jetzt - z.zeit).total_seconds() // 60)
    bis = gueltig_bis(z, m.pause)
    ja = sum(ok for _, ok in z.pruefungen)
    pruefung = "\n".join(f"{'✅' if ok else '➖'} {name}" for name, ok in z.pruefungen)
    warnung = ""
    if alter > VERSPAETET.total_seconds() / 60:
        warnung += f"⚠️ Meldung ist {alter} Minuten alt, Chart prüfen\n"
    if z.art == "Ausbruch":
        grenze = z.einstieg + z.richtung * MAX_ABSTAND * z.risiko
        entry = (f"Entry: <b>jetzt zum Marktpreis</b>, etwa {z.einstieg:{p}}\n"
                 f"Nicht mehr einsteigen {'über' if kauf else 'unter'} <b>{grenze:{p}}</b>\n\n")
        dauer = ""
    else:
        entry = (f"Entry Zone: <b>{z.unten:{p}} - {z.oben:{p}}</b>\n"
                 f"Limit-Order: <b>{z.einstieg:{p}}</b>\n\n")
        dauer = f"Gültig bis etwa {uhr(bis)}\n"
    return (f"🚨 <b>{z.seite} Setup Alert</b> {'🟢' if kauf else '🔴'}\n\n"
            f"{'📈' if kauf else '📉'} Pair: <b>{m.broker}</b>\n"
            f"Strategie: {z.art}\n\n"
            f"{entry}"
            f"🛑 Stop Loss (SL): <b>{z.sl:{p}}</b>\n\n"
            f"✅ Take Profit Targets\n"
            f"TP1: <b>{z.tp(1):{p}}</b>\n"
            f"TP2: <b>{z.tp(2):{p}}</b>\n"
            f"TP3: <b>{z.tp(3):{p}}</b> oder offen\n"
            f"🔒 Bei TP1 den SL auf den Entry ziehen, ich melde mich dann\n\n"
            f"Kurs jetzt: {kurs:{p}}\n"
            f"{dauer}"
            f"{risiko_text(z, m)}\n\n"
            f"🔎 <b>Strategie-Check: {ja} von {len(z.pruefungen)}</b>\n{pruefung}\n\n"
            f"{news}\n{warnung}" + (f"{hinweis}\n" if hinweis else "") + "\n"
            f"⚠️ Trade smart and stay disciplined.")


def test_text(art: BotArt, zeilen: list, wartend: int, jetzt: datetime) -> str:
    alle = termine(jetzt)
    waehrungen = {w for m in art.maerkte for w in m.waehrungen}
    kommend = [x for x in alle or [] if x[0] > jetzt and x[1] in waehrungen]
    if alle is None:
        naechster = "Kalender gerade nicht erreichbar"
    elif kommend:
        naechster = f"{uhr(kommend[0][0])} {kommend[0][1]}: {html.escape(kommend[0][2])}"
    else:
        naechster = "diese Woche keiner mehr"
    offen = any(markt_offen(jetzt, m.pause) for m in art.maerkte)
    return (f"✅ <b>{art.name}-Bot läuft</b>\n\n" + "\n".join(zeilen) +
            f"\n\nMarkt: {'offen' if offen else 'geschlossen'}\n"
            f"Wartende Setups: {wartend}\n"
            f"Nächster wichtiger Termin: {naechster}")


# ---------- Ablauf ----------

def schluessel(z: Setup, m: Markt) -> str:
    return f"setup-{m.broker}-{z.id}"


def in_stunden(z: Setup, art: BotArt) -> bool:
    return art.stunden_ny[0] <= z.zeit.astimezone(NEW_YORK).hour < art.stunden_ny[1]


def neue_setups(setups, m: Markt, art: BotArt, jetzt: datetime, state: dict):
    """Frische Setups, die noch nicht gemeldet und nicht schon vorbei sind."""
    for z in setups:
        vorbei = z.status in ("fertig", "abgelaufen") or z.ziele > 0 or z.r_geteilt is not None
        if (schluessel(z, m) not in state["gemeldet"] and not vorbei and in_stunden(z, art)
                and jetzt - z.zeit <= NICHT_MEHR_MELDEN):
            yield z


def gleiche_wette(z: Setup, m: Markt, buch: list) -> list:
    """Laufende Signale mit derselben Dollar-Richtung. Sie landen oft zusammen im SL."""
    return [f"{protokoll.markt(e).broker} {e['seite']}" for e in buch if protokoll.laeuft(e)
            and protokoll.markt(e).dollar(e["seite"]) == m.dollar(z.seite)]


def bericht_faellig(jetzt: datetime, state: dict) -> bool:
    """Freitagabend, einmal pro Woche."""
    return (jetzt.weekday() == 4 and jetzt.hour >= 20
            and state.get("bericht") != f"{jetzt:%G-W%V}")


def pruefe_markt(m: Markt, art: BotArt, state: dict, buch: list, jetzt: datetime):
    """Ein Markt: Ergebnisse melden, neue Setups melden. Gibt (Statuszeile, wartend) zurück."""
    regeln = art.regeln
    # Läuft ein altes Signal noch, weiter zurück laden (kostet gleich viel)
    alt = (jetzt - timedelta(days=8)).isoformat()
    lange = any(protokoll.ist_offen(e) and protokoll.markt(e) == m and e["zeit"] < alt
                for e in buch)
    m15 = nur_handelszeit(kerzen(m.symbol, "15min", 5000 if lange else 1000), 1, m.pause)
    h4 = nur_handelszeit(h4_kerzen(m.symbol, jetzt, art.h4_merken), 16, m.pause)
    if len(m15) < 100 or len(h4) <= regeln.trend_jahr:
        raise DatenFehler(f"Zu wenig Kursdaten (M15: {len(m15)}, H4: {len(h4)})")
    fertig = [x for x in m15 if x.zeit + M15 <= jetzt]
    setups = analysiere(fertig, h4, regeln)
    kurs = m15[-1].c
    if m.symbol == "USD/JPY":
        USD_KURS["JPY"] = kurs
    wartend = sum(z.status == "wartet" and in_stunden(z, art) for z in setups)
    print(f"{m.broker}: letzte Kerze {m15[-1].zeit:%d.%m. %H:%M} UTC, "
          f"Kurs {kurs:.{m.stellen}f}, wartende Setups: {wartend}")
    if jetzt - m15[-1].zeit > timedelta(minutes=60):
        print(f"{m.broker}: Kursdaten über 60 Minuten alt (Feiertag oder Störung).")

    protokoll.aktualisiere(buch, m, fertig)
    for e in protokoll.zu_melden(buch):
        sende(protokoll.ergebnis_text(e))
        e["gemeldet"] = True
        print(f"Ergebnis gesendet: {protokoll.markt(e).broker} {e['id']}")

    for e in protokoll.tp1_erreicht(buch, m):
        sende(protokoll.tp1_text(e))
        e["tp1_gemeldet"] = True
        print(f"TP1 gemeldet: {m.broker} {e['id']}")

    neu = []
    for z in neue_setups(setups, m, art, jetzt, state):
        if z.art == "Ausbruch" and (jetzt - z.zeit > AUSBRUCH_FRISCH or abs(
                kurs - z.einstieg) > MAX_ABSTAND * z.risiko):
            continue
        gleich = gleiche_wette(z, m, buch)
        if gleich:
            if z.art == "FVG":
                state["gemeldet"][schluessel(z, m)] = jetzt.isoformat()  # auch später nicht senden
            print(f"Ausgelassen: {m.broker} {z.id}, es läuft schon {', '.join(gleich)}")
        else:
            neu.append(z)
            buch.append(protokoll.neuer_eintrag(z, m))
    if neu:
        news = news_text(termine(jetzt), jetzt, m)
        for z in neu:
            sende(setup_text(z, m, kurs, jetzt, news, art.hinweis))
            state["gemeldet"][schluessel(z, m)] = jetzt.isoformat()
            print(f"Gesendet: {m.broker} {z.id}")

    trend = {1: "aufwärts, nur Buy", -1: "abwärts, nichts tun" if regeln.nur_kauf else "abwärts, nur Sell", 0: "unklar, nichts tun"}
    fertig_h4 = [x for x in h4 if x.zeit + H4 <= jetzt]
    letzter = (h4_trend if regeln.fvg else jahres_trend)(fertig_h4, regeln)[-1]
    print(f"{m.broker}: Trend {trend[letzter]}")
    return f"{m.broker}: {kurs:.{m.stellen}f} (Trend {trend[letzter]})", wartend


def lauf(art: BotArt, test: bool, state: dict, buch: list, jetzt: datetime) -> None:
    offen = [m for m in art.maerkte if test or markt_offen(jetzt, m.pause)]
    if not offen:
        print("Markt geschlossen, nichts zu tun.")
        return
    zeilen, wartend, fehler = [], 0, []
    for m in offen:
        try:
            zeile, n = pruefe_markt(m, art, state, buch, jetzt)
            zeilen.append(zeile)
            wartend += n
        except DatenFehler as e:  # ein Markt darf die anderen nicht aufhalten
            fehler.append(f"{m.broker}: {e}")
            zeilen.append(f"{m.broker}: ⚠️ keine Daten")
    if test:
        sende(test_text(art, zeilen, wartend, jetzt))
        print("Testnachricht gesendet.")
    if bericht_faellig(jetzt, state):
        sende(protokoll.wochenbericht(buch, jetzt, art))
        state["bericht"] = f"{jetzt:%G-W%V}"
        print("Wochenbilanz gesendet.")
    if fehler:
        raise DatenFehler("\n".join(fehler))
    state.pop("stoerung", None)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--bot", choices=sorted(BOTS), default="gold")
    p.add_argument("--test", action="store_true")
    o = p.parse_args()
    art, jetzt = BOTS[o.bot], jetzt_utc()
    state, buch = lade_state(art), protokoll.lade(art)
    try:
        lauf(art, o.test, state, buch, jetzt)
        return 0
    except DatenFehler as e:
        print(f"FEHLER: {e}")
        # Höchstens alle 6 Stunden melden, sonst kommt bei Störungen alle 15 Min. etwas.
        if state.get("stoerung", "") < (jetzt - timedelta(hours=6)).isoformat():
            try:
                sende(f"🛠 <b>Störung {art.name}-Bot</b>\n{html.escape(str(e))}\n"
                      "Bis das behoben ist, können Signale fehlen.")
                state["stoerung"] = jetzt.isoformat()
            except DatenFehler as f:
                print(f"FEHLER: {f}")
        return 1
    finally:
        speichere_state(state, jetzt, art)
        protokoll.speichere(buch, art)


if __name__ == "__main__":
    sys.exit(main())
