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

import protokoll
from daten import DatenFehler, kerzen, nur_handelszeit, us_termine
from strategie import (H4, M15, Regeln, Setup, analysiere, h4_trend, jetzt_utc,
                       markt_offen)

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


def risiko_text(z: Setup) -> str:
    usd = z.risiko * USD_PRO_PUNKT
    text = f"💰 Risiko bei 0.01 Lot: {usd:.0f} USD"
    try:
        konto = float(umgebung("KONTO_USD", "0").replace(",", "."))
    except ValueError:
        konto = 0
    if konto > 0:
        prozent = usd / konto * 100
        text += f" ({prozent:.1f} % vom Konto)"
        if prozent > RISIKO_WARNUNG:
            text += f"\n⚠️ Über {RISIKO_WARNUNG:.0f} % Risiko, für dein Konto zu gross"
    return text


def gueltig_bis(z: Setup) -> datetime:
    """Zählt nur Kerzen, in denen gehandelt wird (Tagespause und Wochenende nicht)."""
    t, rest = z.zeit, Regeln().max_alter
    while rest:
        rest -= markt_offen(t)
        t += M15
    return t


def setup_text(z: Setup, kurs: float, jetzt: datetime, news: str, offen: int) -> str:
    kauf = z.seite == "BUY"
    alter = int((jetzt - z.zeit).total_seconds() // 60)
    bis = gueltig_bis(z)
    ja = sum(ok for _, ok in z.pruefungen)
    pruefung = "\n".join(f"{'✅' if ok else '➖'} {name}" for name, ok in z.pruefungen)
    warnung = ""
    if alter > VERSPAETET.total_seconds() / 60:
        warnung += f"⚠️ Meldung ist {alter} Minuten alt, Chart prüfen\n"
    if offen:
        warnung += "⚠️ Ein früheres Signal läuft noch, das Risiko addiert sich\n"
    return (f"🚨 <b>{z.seite} Setup Alert</b> {'🟢' if kauf else '🔴'}\n\n"
            f"{'📈' if kauf else '📉'} Pair: <b>XAUUSD</b>\n\n"
            f"Entry Zone: <b>{z.unten:.1f} - {z.oben:.1f}</b>\n"
            f"Limit-Order: <b>{z.einstieg:.1f}</b>\n\n"
            f"🛑 Stop Loss (SL): <b>{z.sl:.1f}</b>\n\n"
            f"✅ Take Profit Targets\n"
            f"TP1: <b>{z.tp(1):.1f}</b>\n"
            f"TP2: <b>{z.tp(2):.1f}</b>\n"
            f"TP3: <b>{z.tp(3):.1f}</b> oder offen\n\n"
            f"Kurs jetzt: {kurs:.1f}\n"
            f"Gültig bis etwa {uhr(bis)}\n"
            f"{risiko_text(z)}\n\n"
            f"🔎 <b>Strategie-Check: {ja} von {len(z.pruefungen)}</b>\n{pruefung}\n\n"
            f"{news}\n{warnung}\n"
            f"⚠️ Trade smart and stay disciplined.")


def test_text(m15, h4, setups, jetzt: datetime) -> str:
    trend = {1: "aufwärts (nur Long)", -1: "abwärts (nur Short)", 0: "unklar (nichts tun)"}
    fertig = [x for x in h4 if x.zeit + H4 <= jetzt]
    aktiv = [z for z in setups if z.status == "wartet"]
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
            f"Wartende Setups: {len(aktiv)}\n"
            f"Nächster wichtiger US-Termin: {naechster}")


# ---------- Ablauf ----------

def neue_setups(setups, jetzt: datetime, state: dict):
    """Frische Setups, die noch nicht gemeldet und nicht schon vorbei sind."""
    for z in setups:
        vorbei = z.status in ("fertig", "abgelaufen") or z.ziele > 0 or z.r_geteilt is not None
        if (f"setup-{z.id}" not in state["gemeldet"] and not vorbei
                and jetzt - z.zeit <= NICHT_MEHR_MELDEN):
            yield z


def bericht_faellig(jetzt: datetime, state: dict) -> bool:
    """Freitagabend, einmal pro Woche."""
    return (jetzt.weekday() == 4 and jetzt.hour >= 20
            and state.get("bericht") != f"{jetzt:%G-W%V}")


def lauf(test: bool, state: dict, buch: list, jetzt: datetime) -> None:
    if not markt_offen(jetzt) and not test:
        print("Markt geschlossen, nichts zu tun.")
        return
    symbol = umgebung("SYMBOL", "XAU/USD")
    regeln = Regeln(sweep_noetig=umgebung("REQUIRE_SWEEP", "false").lower() == "true")
    # Läuft ein altes Signal noch, weiter zurück laden (kostet gleich viel)
    alt = (jetzt - timedelta(days=8)).isoformat()
    lange = any(protokoll.ist_offen(e) and e["zeit"] < alt for e in buch)
    m15 = nur_handelszeit(kerzen(symbol, "15min", 5000 if lange else 1000))
    h4 = nur_handelszeit(kerzen(symbol, "4h", 1000), 16)
    if len(m15) < 100 or len(h4) <= regeln.ema_vorlauf:
        raise DatenFehler(f"Zu wenig Kursdaten (M15: {len(m15)}, H4: {len(h4)})")
    fertig = [x for x in m15 if x.zeit + M15 <= jetzt]
    setups = analysiere(fertig, h4, regeln)
    print(f"Letzte Kerze {m15[-1].zeit:%d.%m. %H:%M} UTC, Kurs {m15[-1].c:.2f}, "
          f"wartende Setups: {sum(z.status == 'wartet' for z in setups)}")

    if test:
        sende(test_text(m15, h4, setups, jetzt))
        print("Testnachricht gesendet.")
    elif jetzt - m15[-1].zeit > timedelta(minutes=60):
        print("Kursdaten sind über 60 Minuten alt (Feiertag oder Störung).")

    protokoll.aktualisiere(buch, fertig)
    for e in protokoll.zu_melden(buch):
        sende(protokoll.ergebnis_text(e))
        e["gemeldet"] = True
        print(f"Ergebnis gesendet: {e['id']}")

    neu = list(neue_setups(setups, jetzt, state))
    if neu:
        news = news_text(us_termine(jetzt), jetzt)
        for z in neu:
            sende(setup_text(z, m15[-1].c, jetzt, news, sum(map(protokoll.ist_offen, buch))))
            state["gemeldet"][f"setup-{z.id}"] = jetzt.isoformat()
            buch.append(protokoll.neuer_eintrag(z))
            print(f"Gesendet: {z.id}")

    if bericht_faellig(jetzt, state):
        sende(protokoll.wochenbericht(buch, jetzt))
        state["bericht"] = f"{jetzt:%G-W%V}"
        print("Wochenbilanz gesendet.")
    state.pop("stoerung", None)


def main() -> int:
    jetzt, state, buch = jetzt_utc(), lade_state(), protokoll.lade()
    test = "--test" in sys.argv
    try:
        lauf(test, state, buch, jetzt)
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
        protokoll.speichere(buch)


if __name__ == "__main__":
    sys.exit(main())
