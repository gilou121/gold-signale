<img src="assets/icon.svg" width="64" height="64" alt="">

# Gold-Signale aufs Handy

Prüft XAU/USD etwa alle 15 Minuten gegen eine feste Checkliste und meldet Treffer per Telegram.
**Der Bot handelt nie selbst.** Er kann keine Orders aufgeben.

## Regeln für Gold: Ausbruch im Jahrestrend

1. **Jahrestrend:** Kurs höher als vor einem Jahr = nur Buy, tiefer = nur Sell.
2. **Ausbruch:** Eine 15-Minuten-Kerze schliesst über dem Hoch (Sell: unter dem Tief) der letzten 55 Stunden.

- **Entry:** sofort zum Marktpreis, aber nur nahe am gemeldeten Kurs
- **SL:** 4 ATR (15 Minuten)

Im Backtest Dezember 2022 bis Dezember 2026: 407 Trades, 34 % TP2, 23 % ohne Verlust, 43 % SL, im
Schnitt +0.23 R. Bekannte YouTube-Setups (ICT Silver Bullet,
TJR-Sweep, NY-Eröffnung) kamen im selben Zeitraum auf etwa null. Zufällige Einstiege im gleichen Trend kamen auf +0.06 R. Der Zeitraum war
ein Goldanstieg; in längeren Seitwärtsphasen (2012 bis 2019) brachte die Idee auf Tageskerzen nichts.

## Regeln für Währungen: FVG-Checkliste

Ein Signal kommt nur, wenn alle vier Punkte erfüllt sind (Sell jeweils umgekehrt):

1. **Trend:** H4-Kurs > EMA50 > EMA200 und höher als vor einem Monat und vor einem Jahr.
2. **Impulskerze:** mindestens 1.5 ATR, Schluss in Trendrichtung.
3. **FVG:** Lücke von mindestens 0.3 ATR. Sie ist die Entry-Zone.
4. **Strukturbruch:** Schluss über dem Hoch der 20 Kerzen vor dem Impuls.

- **Entry:** Limit-Order in der Mitte der Zone, gültig für 60 Kerzen (15 Handelsstunden)
- **SL:** hinter dem Extrem der letzten 13 Kerzen, mindestens 3 ATR vom Entry entfernt

## Für beide gilt

- **TP1, TP2, TP3:** 1, 2 und 3 mal der SL-Abstand
- **Nach TP1:** SL auf den Entry ziehen. Der Bot schickt dafür eine Nachricht.
- **Nur ein Signal pro Richtung:** Solange eines läuft oder wartet, kommt kein zweites. Bei Währungen
  zählt die Dollar-Richtung über alle Paare.

Sweep, M15-Trend, EMA 9/21, RSI, ADX, Handelszeit und Discount/Premium werden geprüft und
angezeigt, entscheiden aber nicht mit: Über 4 Jahre haben sie die Ergebnisse nicht verbessert.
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

FVG-Checkliste für EURUSD, USDJPY, GBPUSD, USDCHF, USDCAD und AUDUSD, mit eigenem Spread,
Pips, Nachrichten beider Währungen und nur von 2 bis 16 Uhr New York (etwa 8 bis 22 Uhr Zürich).

**Im Backtest über 4 Jahre kam er nur auf etwa null.** Seine Signale sind nur fürs Demokonto.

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

`strategie.py` Regeln · `maerkte.py` Märkte · `daten.py` Kurse und Kalender · `signal_bot.py` Meldungen · `protokoll.py` Erfolgskontrolle · `index_bot.py` S&P 500 · `backtest.py` Auswertung · `tests/` Prüfungen
