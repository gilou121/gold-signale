<img src="assets/icon.svg" width="64" height="64" alt="">

# Gold-Signale aufs Handy

Prüft XAU/USD etwa alle 15 Minuten gegen eine feste Checkliste und meldet Treffer per Telegram.
**Der Bot handelt nie selbst.** Er kann keine Orders aufgeben.

## Regeln für Gold: Ausbruch im Jahrestrend

1. **Jahrestrend:** Kurs höher als vor einem Jahr = nur Buy, tiefer = nur Sell.
2. **Ausbruch:** Eine 15-Minuten-Kerze schliesst über dem Hoch (Sell: unter dem Tief) der letzten 55 Stunden.

- **Entry:** sofort zum Marktpreis, aber nur nahe am gemeldeten Kurs
- **SL:** 4 ATR (15 Minuten)

Im Backtest 2011 bis 2025 mit Spread und Übernachtkosten: 1219 Trades, 30 % TP2, 23 % ohne Verlust,
46 % SL, im Schnitt +0.09 R, grösster Rückgang 35 R. Zufällige Einstiege im gleichen Trend: -0.01 R.
Die Jahre 2017, 2018, 2021 und 2022 waren im Minus. In den starken Goldjahren 2023 bis 2026 lief es besser (+0.23 R, ohne Übernachtkosten).

## Regeln für Währungen: Ausbruch beim Yen

Gleiche Idee wie bei Gold, für USD/JPY und EUR/JPY, aber:

- **Nur Käufe.** Verkäufe verloren im Test und kosten jede Nacht Zinsen.
- **SL:** 6 ATR (15 Minuten)

Im Backtest 2011 bis 2025 mit Spread und geschätzten Übernachtkosten: 674 Trades, 29 % TP2, 27 % ohne Verlust,
44 % SL, im Schnitt +0.12 R, grösster Rückgang 17 R. Zufällige Einstiege im gleichen Trend: -0.02 R.
Vorsicht: Paare, Richtung und SL sind nach dem Test ausgewählt. Erwarte in Zukunft weniger.

Die frühere FVG-Checkliste verlor auf denselben Kursen (2011 bis 2022) bei allen sechs Dollar-Paaren, im Schnitt -0.09 R.

## Für beide gilt

- **TP1, TP2, TP3:** 1, 2 und 3 mal der SL-Abstand
- **Nach TP1:** SL auf den Entry ziehen. Der Bot schickt dafür eine Nachricht.
- **Nur ein Signal pro Richtung:** Solange eines läuft oder wartet, kommt kein zweites. USD/JPY und
  EUR/JPY zählen dabei zusammen, weil beide auf einen fallenden Yen setzen.

H4- und Monatstrend, M15-Trend und ADX werden geprüft und angezeigt, entscheiden aber nicht mit.
Bei wichtigen US-Nachrichten (60 Minuten vorher bis 30 Minuten nachher) steht eine Warnung dabei.

## Erfolgskontrolle

Der Bot verfolgt jedes gemeldete Signal bis TP2, Entry (nach TP1), SL oder Ablauf, schickt das Ergebnis und
führt Buch in `protokoll.json`. Freitags ab 21 Uhr (im Sommer 22 Uhr) kommt die Wochenbilanz.
Gerechnet wird mit Kursen von Twelve Data, dein Broker kann leicht abweichen.

## Bedienung am Handy

- **Testnachricht:** Actions → Gold-Scan → Run workflow
- **Backtest:** Actions → Backtest → Run workflow, danach den Lauf öffnen und nach unten scrollen
- **Bot anhalten:** Actions → Gold-Scan → ⋯ → Disable workflow
- **Wecker:** Der Job „Gold-Scan“ auf cron-job.org startet den Bot alle 15 Minuten. Läuft der GitHub-Schlüssel „Wecker“ ab, dort im Job unter Headers einen neuen eintragen.

## Zweiter Bot: Währungen (Testbetrieb)

USD/JPY und EUR/JPY, mit eigenem Spread, Pips, Nachrichten beider Währungen und nur von 2 bis 16 Uhr
New York (etwa 8 bis 22 Uhr Zürich). Etwa ein Signal pro Woche. Die Regeln sind neu und live noch nicht bewiesen.

- **Wecker:** Der Job „Forex-Scan“ auf cron-job.org startet ihn Montag bis Freitag alle 15 Minuten.
- **Anhalten:** Actions → Forex-Scan → ⋯ → Disable workflow
- **Testnachricht:** Actions → Forex-Scan → Run workflow

## Dritter Bot: S&P 500 (US500)

Kauft kurze Rückschläge im Aufwärtstrend, eine bekannte Regel von Larry Connors:

1. **Trend:** Tagesschluss über der 200-Tage-Linie.
2. **Rückschlag:** RSI(2) unter 10.

- **Entry:** zur US-Eröffnung (meist 15:30 Uhr in Zürich)
- **Ausstieg:** Schluss über der 5-Tage-Linie, spätestens nach 15 Börsentagen. Der Bot meldet sich.
- **SL:** 4 Tages-ATR unter dem Einstieg

Im Backtest 1993 bis 2026 mit Spread und Übernachtkosten: 271 Trades, 72 % im Plus, 5 % SL, im Schnitt
+0.43 % pro Trade, grösster Rückgang 8 %. Etwa 8 Signale pro Jahr. Er läuft im Gold-Scan mit.

## Vierter Bot: Nasdaq 100 (USTEC)

Aus einem Video von cem_trades, als feste Regeln nachgebaut und nur als Käufe:

1. **Starker Anstieg** auf 15-Minuten-Kerzen: neues Hoch, mindestens 5 ATR über dem Tief davor
2. **Rücklauf** auf 50 % des Anstiegs, ohne drei rote Kerzen in Folge
3. **Bestätigung:** Eine Kerze schliesst über dem Hoch der Vorkerze

- **Entry:** sofort zum Marktpreis, nur während der US-Börsenzeit
- **SL:** so weit weg, wie der Rücklauf lang war. **TP:** doppelt so weit. Danach nichts ändern.

Im Backtest 2011 bis November 2026 mit Spread und 15 Minuten Verspätung: 259 Trades, 41 % TP, im Schnitt
+0.16 R (nach geschätzten Übernachtkosten etwa +0.10 R), grösster Rückgang 19 R. Dieselbe Regel brachte bei
Gold, Währungen und europäischen Indizes nichts, und bei Verkäufen auch nicht. Der Nasdaq ist also nachträglich
ausgewählt. Er läuft im Gold-Scan mit und nutzt Gratis-Kurse des Nasdaq-Futures.

## Einstellungen

Settings → Secrets and variables → Actions

| Art | Name | Inhalt |
|---|---|---|
| Secret | `TWELVEDATA_KEY` | Schlüssel von twelvedata.com |
| Secret | `TELEGRAM_TOKEN` | Token von BotFather |
| Secret | `TELEGRAM_CHAT_ID` | deine Chat-ID |
| Secret, freiwillig | `KONTO_USD` | Kontogrösse, dann steht das Risiko in % in der Meldung |
| Secret, freiwillig | `TELEGRAM_TOKEN_FOREX` | eigener Telegram-Bot für die Währungen |

Schlüssel gehören nur dorthin, nie in eine Datei: Dieses Repository ist öffentlich.

## TradingView-Indikator

Am einfachsten im Browser am Computer. Der Indikator erscheint danach auch in der Handy-App.

1. In `fvg_checkliste.pine` oben auf das Kopieren-Symbol tippen.
2. Auf tradingview.com einen XAUUSD-Chart öffnen, 15 Minuten einstellen.
3. Pine Editor öffnen, alles darin löschen, einfügen, speichern, „Zum Chart hinzufügen“.
4. Alarm: Uhr-Symbol → Bedingung „FVG Checkliste“ → „Beliebiger alert()-Funktionsaufruf“ → Erstellen.

## Dateien

`strategie.py` Regeln · `maerkte.py` Märkte · `daten.py` Kurse und Kalender · `signal_bot.py` Meldungen · `protokoll.py` Erfolgskontrolle · `index_bot.py` S&P 500 · `nasdaq_bot.py` Nasdaq 100 · `backtest.py` Auswertung · `tests/` Prüfungen
