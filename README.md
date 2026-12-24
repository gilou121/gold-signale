<img src="assets/icon.svg" width="64" height="64" alt="">

# Gold-Signale aufs Handy

Prüft XAU/USD etwa alle 15 Minuten gegen eine feste Checkliste und meldet Treffer per Telegram.
**Der Bot handelt nie selbst.** Er kann keine Orders aufgeben.

## Checkliste

1. **H4-Trend:** Kurs > EMA50 > EMA200 = nur Long, umgekehrt nur Short, sonst nichts.
2. **Sweep:** Ein Docht holt das Tief (Short: Hoch) der letzten 20 Kerzen, der Schluss liegt wieder zurück. Höchstens 12 Kerzen vor der FVG.
3. **Impulskerze:** mindestens 1.5 ATR von Hoch bis Tief, Schluss in Trendrichtung.
4. **FVG:** mindestens 0.3 ATR.
5. **Einstieg:** Eine Kerze läuft bis 50 % der Zone zurück und schliesst jenseits davon in Trendrichtung. SL hinter Zone und Docht plus 0.1 ATR, TP bei 2:1.
6. **Zone ungültig:** nach einem Schluss durch die Zone oder nach 60 Kerzen.
7. **US-Nachrichten:** Warnung bei wichtigen Terminen 60 Minuten vorher bis 30 Minuten nachher.

## Bedienung am Handy

- **Testnachricht:** Actions → Gold-Scan → Run workflow
- **Backtest:** Actions → Backtest → Run workflow, danach den Lauf öffnen und nach unten scrollen
- **Bot anhalten:** Actions → Gold-Scan → ⋯ → Disable workflow

## Einstellungen

Settings → Secrets and variables → Actions

| Art | Name | Inhalt |
|---|---|---|
| Secret | `TWELVEDATA_KEY` | Schlüssel von twelvedata.com |
| Secret | `TELEGRAM_TOKEN` | Token von BotFather |
| Secret | `TELEGRAM_CHAT_ID` | deine Chat-ID |
| Secret, freiwillig | `KONTO_USD` | Kontogrösse, dann steht das Risiko in % in der Meldung |
| Variable, freiwillig | `REQUIRE_SWEEP` | `false` = auch Setups ohne Sweep |

Schlüssel gehören nur dorthin, nie in eine Datei: Dieses Repository ist öffentlich.

## TradingView-Indikator

Am einfachsten im Browser am Computer. Der Indikator erscheint danach auch in der Handy-App.

1. In `fvg_checkliste.pine` oben auf das Kopieren-Symbol tippen.
2. Auf tradingview.com einen XAUUSD-Chart öffnen, 15 Minuten einstellen.
3. Pine Editor öffnen, alles darin löschen, einfügen, speichern, „Zum Chart hinzufügen“.
4. Alarm: Uhr-Symbol → Bedingung „FVG Checkliste“ → „Beliebiger alert()-Funktionsaufruf“ → Erstellen.

## Dateien

`strategie.py` Regeln · `daten.py` Kurse und Kalender · `signal_bot.py` Meldungen · `backtest.py` Auswertung · `tests/` Prüfungen
