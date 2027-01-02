import dataclasses
import io
import json
import os
import random
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
import backtest
import daten
import protokoll
import signal_bot as bot
from maerkte import BOTS, FRUEHER, GOLD, USD_KURS
from strategie import H4, M15, Kerze, Regeln, analysiere, h4_trend, markt_offen, je_m15

GOLD_FVG = dataclasses.replace(BOTS["gold"], regeln=Regeln())  # Ablauf mit der FVG-Strategie prüfen
FX = {m.broker: m for m in BOTS["forex"].maerkte + FRUEHER}
# Ablauf mit vielen Paaren prüfen, unabhängig davon, welche der Bot gerade nutzt
FOREX_FVG = dataclasses.replace(BOTS["forex"], regeln=Regeln(), maerkte=tuple(
    FX[n] for n in ("EURUSD", "USDJPY", "GBPUSD", "USDCHF", "USDCAD", "AUDUSD")))
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def h4_reihe(richtung=1, n=1600):
    start = T0 - n * H4
    return [Kerze(start + i * H4, p, p + 2, p - 2, p + richtung)
            for i in range(n) for p in [9000 + richtung * i]]


def reihe(werte):
    return [Kerze(T0 + i * M15, *w) for i, w in enumerate(werte)]


def beispiel(richtung=1, danach=()):
    """30 ruhige Kerzen, Impuls mit Strukturbruch und FVG 100.5 bis 102.5, dann Rücklauf."""
    w = [(100, 100.2, 99.8, 100)] * 30
    w += [(100, 100.5, 98, 100),
          (100, 105, 100, 105),
          (105, 107, 102.5, 106),   # 32 Setup
          (106, 106.5, 104, 104.5),
          (104, 104, 101, 103)]     # 34 Order bei 101.5 gefüllt
    w += list(danach)
    if richtung < 0:
        w = [(200 - o, 200 - l, 200 - h, 200 - c) for o, h, l, c in w]
    return reihe(w)


class Strategie(unittest.TestCase):
    def test_buy_und_sell(self):
        for r, seite in ((1, "BUY"), (-1, "SELL")):
            z, = analysiere(beispiel(r), h4_reihe(r))
            self.assertEqual((z.seite, z.status, z.index, z.ende_wartend), (seite, "offen", 32, 34))
            self.assertAlmostEqual(z.oben - z.unten, 2)
            self.assertAlmostEqual(z.einstieg, 101.5 if r > 0 else 98.5)
            self.assertLess((z.sl - 100) * r, -2)  # hinter dem Extrem der letzten Kerzen
            for n in (1, 2, 3):
                self.assertAlmostEqual((z.tp(n) - z.einstieg) * r, n * z.risiko)

    def test_ausgaenge(self):
        # Risiko knapp 4: TP1 um 105.3, TP2 um 109.1, TP3 um 112.9
        faelle = [([(103, 103, 90, 95)], -1, -1, -1),
                  ([(103, 106, 102, 105), (105, 105, 101, 102), (102, 102, 90, 95)], 1 / 3, -1, 0),
                  # zurück, bevor der SL verschoben ist: zum Marktpreis raus
                  ([(103, 106, 100, 101), (101, 101, 100, 100), (99.5, 100, 90, 95)], 1 / 3, -1, -0.55),
                  ([(103, 106, 102, 105), (105, 105, 90, 95)], 1 / 3, -1, -1),
                  ([(103, 106, 102, 105), (105, 107, 104, 106), (106, 110, 103, 109), (105, 105, 101, 102)], 1, 2, 2),
                  ([(103, 110, 102, 109), (105, 105, 101, 102)], 1, 2, 2),
                  ([(103, 120, 102, 119)], 2, 2, 2),
                  ([(103, 120, 90, 119)], -1, -1, -1)]  # SL und TP in einer Kerze: SL
        for danach, geteilt, tp2, schutz in faelle:
            for r in (1, -1):
                z, = analysiere(beispiel(r, danach), h4_reihe(r))
                self.assertEqual(z.status, "fertig")
                self.assertAlmostEqual(z.r_geteilt, geteilt)
                self.assertAlmostEqual(z.r_tp2, tp2)
                self.assertAlmostEqual(z.r_schutz, schutz, delta=0.05)
                self.assertIsNotNone(z.ende_schutz)

    def test_falscher_trend(self):
        self.assertEqual(analysiere(beispiel(), h4_reihe(-1)), [])

    def test_ohne_strukturbruch(self):
        k = beispiel()
        k[15] = Kerze(k[15].zeit, 100, 110, 99, 100)
        self.assertEqual(analysiere(k, h4_reihe()), [])
        self.assertEqual(len(analysiere(k, h4_reihe(), Regeln(bruch_noetig=False))), 1)

    def test_jahres_und_monatstrend(self):
        r = Regeln()
        self.assertEqual(h4_trend(h4_reihe(), r)[-1], 1)
        self.assertEqual(h4_trend(h4_reihe(-1), r)[-1], -1)
        self.assertEqual(h4_trend(h4_reihe(n=1500), r)[-1], 0)  # zu kurz: nichts tun
        for zurueck in (r.trend_jahr, r.trend_monat):  # damals höher als heute: kein Buy
            h4 = h4_reihe()
            i = len(h4) - 1 - zurueck
            h4[i] = Kerze(h4[i].zeit, *[h4[-1].c + 1] * 4)
            self.assertEqual(h4_trend(h4, r)[-1], 0)

    def test_sl_mindestabstand(self):
        for r in (1, -1):
            normal, = analysiere(beispiel(r), h4_reihe(r))
            weit, = analysiere(beispiel(r), h4_reihe(r), Regeln(sl_min_atr=10))
            self.assertEqual(normal.einstieg, weit.einstieg)
            self.assertGreater(weit.risiko, normal.risiko * 2)
            self.assertLess((weit.sl - weit.einstieg) * r, 0)

    def test_sweep(self):
        k = beispiel()
        self.assertTrue(dict(analysiere(k, h4_reihe())[0].pruefungen)["Liquidity Sweep"])
        k[30] = Kerze(k[30].zeit, 100, 100.5, 99.9, 100)
        self.assertFalse(dict(analysiere(k, h4_reihe())[0].pruefungen)["Liquidity Sweep"])
        self.assertEqual(analysiere(k, h4_reihe(), Regeln(sweep_noetig=True)), [])

    def test_ablauf(self):
        k = beispiel()[:33] + [Kerze(T0 + i * M15, 106, 107, 105, 106) for i in range(33, 92)]
        self.assertEqual(analysiere(k, h4_reihe())[0].status, "wartet")
        k.append(Kerze(T0 + 92 * M15, 106, 107, 105, 106))
        self.assertEqual(analysiere(k, h4_reihe())[0].status, "abgelaufen")

    def test_h4_nur_fertige_kerzen(self):
        h4 = h4_reihe()
        letzte = h4[-1].zeit + H4
        # eine riesige Gegenkerze, die während der M15-Kerzen noch läuft
        h4.append(Kerze(letzte, 9000, 9000, 1, 1))
        k = [Kerze(letzte + i * M15, 1, 1, 1, 1) for i in range(17)]
        self.assertEqual(je_m15(k, h4, h4_trend(h4, Regeln(trend_jahr=400))), [1] * 16 + [-1])

    def test_kein_blick_in_die_zukunft(self):
        """Mit weniger Kerzen muss dasselbe herauskommen wie im Rückblick."""
        rnd, p, k = random.Random(3), 4000.0, []
        for i in range(3000):
            c = p + rnd.gauss(0.05, 3) * (4 if rnd.random() < .08 else 1)
            k.append(Kerze(T0 + i * M15, p, max(p, c) + rnd.random() * 2,
                           min(p, c) - rnd.random() * 2, c))
            p = c
        h4 = h4_reihe()
        ganz = analysiere(k, h4)
        self.assertGreater(sum(z.status == "fertig" for z in ganz), 10)
        for n in range(200, 3000, 137):
            bild = lambda z: (z.id, z.einstieg, z.sl, z.pruefungen)
            self.assertEqual([bild(z) for z in analysiere(k[:n], h4)],
                             [bild(z) for z in ganz if z.index < n])
        # Der Bot sieht nur die letzten 1000 Kerzen: gleiche Zonen am Ende
        kurz = {z.id for z in analysiere(k[-1000:], h4) if z.index > 700}
        lang = {z.id for z in ganz if z.index > 2700}
        self.assertEqual(kurz, lang)

    def test_handelszeit(self):
        u = lambda *a: datetime(*a, tzinfo=timezone.utc)
        self.assertTrue(markt_offen(u(2026, 12, 24, 11)))
        self.assertFalse(markt_offen(u(2026, 12, 24, 22, 30)))  # Tagespause Winter
        self.assertFalse(markt_offen(u(2026, 7, 1, 21, 30)))    # Tagespause Sommer
        self.assertFalse(markt_offen(u(2026, 12, 26, 12)))
        self.assertFalse(markt_offen(u(2026, 12, 27, 22, 30)))
        self.assertTrue(markt_offen(u(2026, 12, 27, 23, 5)))
        self.assertTrue(markt_offen(u(2026, 12, 27, 22, 30), pause=False))   # Forex früher
        self.assertTrue(markt_offen(u(2026, 12, 24, 22, 30), pause=False))
        self.assertFalse(markt_offen(u(2026, 12, 25, 22, 30), pause=False))


class Daten(unittest.TestCase):
    def test_limit(self):
        def fehler(text):
            return urllib.error.HTTPError("https://api.twelvedata.com/x", 429, "", {}, io.BytesIO(
                json.dumps({"code": 429, "status": "error", "message": text}).encode()))
        gut = io.BytesIO(json.dumps({"status": "ok", "values": [
            {"datetime": "2026-12-24 10:00:00", "open": "1", "high": "1", "low": "1", "close": "1"}]}).encode())
        with mock.patch.dict(os.environ, {"TWELVEDATA_KEY": "geheim"}), \
             mock.patch.object(daten.time, "sleep") as schlaf, \
             mock.patch.object(daten, "_bremse"), \
             mock.patch("urllib.request.urlopen") as url:
            url.side_effect = [fehler("run out of API credits for the current minute"), gut]
            self.assertEqual(len(daten.kerzen("EUR/USD", "15min", 1)), 1)
            schlaf.assert_called_once_with(61)
            schlaf.reset_mock()
            url.side_effect = [fehler("run out of API credits for the day geheim")]
            with self.assertRaises(daten.DatenFehler) as e:
                daten.kerzen("EUR/USD", "15min", 1)
            self.assertNotIn("geheim", str(e.exception))
            schlaf.assert_not_called()

    def test_h4_zwischenspeicher(self):
        import tempfile
        jetzt = T0 + timedelta(hours=1)
        k = h4_reihe()[-5:] + [Kerze(T0, 1, 2, 0, 1)]
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(daten, "CACHE", Path(d) / "c"), \
             mock.patch.object(daten, "kerzen", return_value=k) as holen:
            self.assertEqual(daten.h4_kerzen("EUR/USD", jetzt, True), k)
            self.assertEqual(daten.h4_kerzen("EUR/USD", jetzt, True), k)
            self.assertEqual(holen.call_count, 1)
            daten.h4_kerzen("EUR/USD", T0 + H4, True)  # Kerze jetzt fertig: neu laden
            self.assertEqual(holen.call_count, 2)
            daten.h4_kerzen("XAU/USD", jetzt, False)
            self.assertEqual(holen.call_count, 3)

    def test_wochenende_raus(self):
        fr = datetime(2026, 12, 18, 20, tzinfo=timezone.utc)  # Markt schliesst 22 Uhr UTC
        k = [Kerze(fr + i * H4, 1, 1, 1, 1) for i in range(14)]
        # Fr 20 Uhr bleibt, dann erst wieder So 20 Uhr (öffnet 23 Uhr) und Mo 0 Uhr
        self.assertEqual([x.zeit for x in daten.nur_handelszeit(k, 16)],
                         [k[0].zeit, k[12].zeit, k[13].zeit])

    def test_kerzen_lesen(self):
        roh = [{"datetime": "2026-12-24 10:15:00", "open": "2", "high": "3", "low": "1", "close": "2"},
               {"datetime": "2026-12-24 10:00:00", "open": "1", "high": "3", "low": "1", "close": "2"}]
        k = daten.lese_kerzen(roh)
        self.assertEqual([x.o for x in k], [1, 2])
        self.assertEqual(k[0].zeit.utcoffset(), timedelta(0))

    def test_termine(self):
        roh = [{"title": "CPI", "country": "USD", "date": "2026-12-01T08:30:00-05:00", "impact": "High"},
               {"title": "X", "country": "EUR", "date": "2026-12-01T08:30:00-05:00", "impact": "High"}]
        jetzt = datetime(2026, 12, 1, 13, 0, tzinfo=timezone.utc)
        t = daten.lese_termine(roh, jetzt)
        self.assertEqual(len(t), 2)
        self.assertIn("CPI", bot.news_text(t, jetzt, GOLD))
        self.assertNotIn("EUR", bot.news_text(t, jetzt, GOLD))
        self.assertIn("EUR: X", bot.news_text(t, jetzt, FX["EURUSD"]))
        self.assertIn("nicht handeln", bot.news_text(t, jetzt + timedelta(minutes=50), GOLD))
        self.assertIn("Keine", bot.news_text(t, jetzt - timedelta(hours=3), GOLD))
        self.assertIsNone(daten.lese_termine(roh, jetzt + timedelta(days=5)))
        self.assertIn("selbst prüfen", bot.news_text(None, jetzt, GOLD))


class Bot(unittest.TestCase):
    def lauf(self, jetzt, state, k=None, buch=None, art="gold"):
        gesendet = []
        with mock.patch.object(bot, "kerzen", side_effect=lambda s, i, n: self.lang(k)), \
             mock.patch.object(bot, "h4_kerzen", side_effect=lambda *a: h4_reihe()), \
             mock.patch.object(bot, "termine", return_value=[]), \
             mock.patch.object(bot, "nur_handelszeit", side_effect=lambda k, *a: k), \
             mock.patch.object(bot, "sende", gesendet.append), \
             mock.patch("builtins.print"):
            bot.lauf(GOLD_FVG if art == "gold" else FOREX_FVG, False, state, [] if buch is None else buch, jetzt)
        return gesendet

    def lang(self, k):
        k = k or beispiel()
        davor = [Kerze(T0 - i * M15, 100, 100.2, 99.8, 100) for i in range(100, 0, -1)]
        return [x for x in davor + k]

    def test_setup_nur_einmal(self):
        state = {"gemeldet": {}}
        a = self.lauf(T0 + 33 * M15 + timedelta(minutes=2), state)
        self.assertEqual(len(a), 1)
        self.assertIn("BUY Setup Alert", a[0])
        self.assertNotIn("Neue Regeln", a[0])
        self.assertIn("Entry Zone: <b>100.5 - 102.5", a[0])
        self.assertIn("Limit-Order: <b>101.5", a[0])
        self.assertNotIn("Minuten alt", a[0])
        self.assertEqual(self.lauf(T0 + 34 * M15, state), [])
        spaet = self.lauf(T0 + 35 * M15, {"gemeldet": {}})
        self.assertIn("30 Minuten alt", spaet[0])

    def test_vorbei_oder_zu_alt(self):
        k = beispiel(danach=[(103, 103, 90, 95)])
        self.assertEqual(self.lauf(T0 + 36 * M15, {"gemeldet": {}}, k), [])
        self.assertEqual(self.lauf(T0 + 33 * M15 + timedelta(minutes=91), {"gemeldet": {}}), [])

    def test_ergebnis_wird_einmal_gemeldet(self):
        ruhig = [(106, 107, 105, 106)] * 60
        faelle = [(beispiel(danach=[(103, 120, 102, 119)]), "TP2 erreicht", 2),
                  (beispiel(danach=[(103, 103, 90, 95)]), "SL erreicht", -1),
                  (beispiel(danach=[(103, 106, 102, 105), (105, 105, 104, 105), (104, 104, 101, 102)]),
                   "voller SL vermieden", 0),
                  (beispiel()[:33] + [Kerze(T0 + (33 + i) * M15, *w) for i, w in enumerate(ruhig)],
                   "löschen", None)]
        for k, text, r in faelle:
            state, buch = {"gemeldet": {}}, []
            self.assertIn("Setup Alert", self.lauf(T0 + 33 * M15, state, k[:33], buch)[0])
            ende = T0 + len(k) * M15
            nachricht, = self.lauf(ende, state, k, buch)
            self.assertIn(text, nachricht)
            self.assertEqual(buch[0]["r"], r)
            self.assertEqual(self.lauf(ende, state, k, buch), [])
            self.assertEqual(json.loads(json.dumps(buch)), buch)

    def test_tp1_meldung_einmal(self):
        k = beispiel(danach=[(103, 106, 102, 105), (105, 105, 104, 105)])
        state, buch = {"gemeldet": {}}, []
        self.assertIn("auf den Entry ziehen", self.lauf(T0 + 33 * M15, state, k[:33], buch)[0])
        n, = self.lauf(T0 + 36 * M15, state, k[:36], buch)
        self.assertIn("TP1 erreicht", n)
        self.assertIn("<b>101.5</b>", n)
        self.assertTrue(protokoll.laeuft(buch[0]))
        self.assertEqual(self.lauf(T0 + 37 * M15, state, k, buch), [])

    def test_nur_ein_signal_pro_richtung(self):
        z, = analysiere(beispiel(), h4_reihe())
        e = protokoll.neuer_eintrag(z, GOLD)
        self.assertEqual(bot.gleiche_wette(z, GOLD, [e]), ["XAUUSD BUY"])
        self.assertEqual(bot.gleiche_wette(z, GOLD, [dict(e, seite="SELL")]), [])
        self.assertEqual(bot.gleiche_wette(z, GOLD, [dict(e, status="offen", r=0.0)]), [])
        self.assertEqual(bot.gleiche_wette(z, GOLD, [dict(e, status="abgelaufen")]), [])
        self.assertEqual(len(backtest.nur_eins_pro_richtung([(GOLD, z), (GOLD, z)])), 1)

    def test_wochenbilanz(self):
        fr = datetime(2026, 12, 18, 20, 5, tzinfo=timezone.utc)
        self.assertTrue(bot.bericht_faellig(fr, {}))
        self.assertFalse(bot.bericht_faellig(fr, {"bericht": "2026-W51"}))
        self.assertFalse(bot.bericht_faellig(fr - timedelta(hours=1), {}))
        self.assertIn("noch nichts", protokoll.wochenbericht([], fr, GOLD_FVG))
        e = protokoll.neuer_eintrag(analysiere(beispiel(), h4_reihe())[0], GOLD)
        e.update(zeit=fr.isoformat(), status="fertig", r=-1.0)
        self.assertIn("0x TP2, 0x SL vermieden, 1x SL", protokoll.wochenbericht([e], fr, GOLD_FVG))
        self.assertIn("nicht mehr", protokoll.wochenbericht([dict(e, r=-1.0 - i / 99) for i in range(40)], fr, GOLD_FVG))

    def test_gueltig_ueber_wochenende(self):
        z, = analysiere(beispiel(), h4_reihe())
        z.zeit = datetime(2026, 12, 18, 21, tzinfo=timezone.utc)  # Fr, 1 Stunde vor Schluss
        self.assertEqual(bot.gueltig_bis(z), datetime(2026, 12, 21, 13, tzinfo=timezone.utc))

    def test_konto_warnung(self):
        z, = analysiere(beispiel(), h4_reihe())
        with mock.patch.dict(os.environ, {"KONTO_USD": "100"}):
            self.assertIn("zu gross", bot.risiko_text(z, GOLD))
        with mock.patch.dict(os.environ, {"KONTO_USD": ""}):
            self.assertNotIn("%", bot.risiko_text(z, GOLD))

    def test_forex_alle_paare_getrennt(self):
        # T0 ist Mitternacht UTC, das Setup entsteht um 8:15 UTC = 3:15 New York
        state, buch = {"gemeldet": {}}, []
        n = self.lauf(T0 + 33 * M15, state, beispiel()[:33], buch, "forex")
        # Alle sechs haben ein Buy, aber je Dollar-Richtung kommt nur eines durch
        self.assertEqual([e["symbol"] for e in buch], ["EUR/USD", "USD/JPY"])
        self.assertEqual(len(n), 2)
        self.assertTrue(all("Neue Regeln" in x for x in n))
        self.assertEqual(self.lauf(T0 + 33 * M15, state, beispiel()[:33], buch, "forex"), [])
        ende = beispiel(danach=[(103, 120, 102, 119)])
        n = self.lauf(T0 + 36 * M15, state, ende, buch, "forex")
        self.assertEqual(len(n), 2)  # und die ausgelassenen kommen nicht verspätet
        self.assertTrue(all("aufgegangen" in x for x in n))
        self.assertIn("USDJPY: 1x TP2", protokoll.wochenbericht(buch, T0, FOREX_FVG))

    def test_forex_nur_in_handelsstunden(self):
        z, = analysiere(beispiel(), h4_reihe())
        self.assertTrue(bot.in_stunden(z, BOTS["forex"]))
        z.zeit = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
        self.assertFalse(bot.in_stunden(z, BOTS["forex"]))
        self.assertTrue(bot.in_stunden(z, BOTS["gold"]))

    def test_ein_ausfall_stoppt_nicht_alle(self):
        def holen(s, i, n):
            if s == "EUR/USD":
                raise daten.DatenFehler("weg")
            return self.lang(beispiel()[:33])
        raus = []
        with mock.patch.object(bot, "kerzen", side_effect=holen), \
             mock.patch.object(bot, "h4_kerzen", side_effect=lambda *a: h4_reihe()), \
             mock.patch.object(bot, "termine", return_value=[]), \
             mock.patch.object(bot, "nur_handelszeit", side_effect=lambda k, *a: k), \
             mock.patch.object(bot, "sende", raus.append), mock.patch("builtins.print"):
            with self.assertRaisesRegex(daten.DatenFehler, "EURUSD: weg"):
                bot.lauf(FOREX_FVG, False, {"gemeldet": {}}, [], T0 + 33 * M15)
        self.assertEqual(len(raus), 2)  # USDJPY und GBPUSD

    def test_pips_und_dollar(self):
        self.assertAlmostEqual(FX["EURUSD"].usd(0.0020, 1.1), 2)          # 20 Pips
        self.assertAlmostEqual(FX["USDJPY"].usd(0.20, 160), 1.25)
        self.assertEqual(FX["USDJPY"].abstand(0.20), "20 Pips")
        self.assertEqual(GOLD.usd(12, 3600), 12)
        with mock.patch.dict(USD_KURS, {"JPY": 150.0}):
            self.assertAlmostEqual(FX["EURJPY"].usd(0.75, 180), 5)  # durch USD/JPY, nicht EUR/JPY

    def ausbruch_kerzen(self, richtung=1, danach=()):
        w = [(100, 100.2, 99.8, 100)] * 230 + [(100, 101.1, 100, 101)] + list(danach)
        if richtung < 0:
            w = [(200 - o, 200 - l, 200 - h, 200 - c) for o, h, l, c in w]
        return reihe(w)

    def test_ausbruch(self):
        regeln = BOTS["gold"].regeln
        for r, seite in ((1, "BUY"), (-1, "SELL")):
            z, = analysiere(self.ausbruch_kerzen(r), h4_reihe(r), regeln)
            self.assertEqual((z.seite, z.art, z.status, z.index), (seite, "Ausbruch", "wartet", 230))
            self.assertLess((z.sl - z.einstieg) * r, -1)
            self.assertEqual(analysiere(self.ausbruch_kerzen(r), h4_reihe(-r), regeln), [])
            # nächste Kerze: sofort drin, auch ohne Rücklauf
            z = analysiere(self.ausbruch_kerzen(r, [(101, 101.05, 100.9, 101)]), h4_reihe(r), regeln)[0]
            self.assertEqual((z.status, z.ende_wartend), ("offen", 231))
            z = analysiere(self.ausbruch_kerzen(r, [(101, 101, 100.9, 101), (101, 115, 101, 114)]),
                           h4_reihe(r), regeln)[0]
            self.assertEqual(z.r_schutz, 2)
        self.assertEqual(analysiere(self.ausbruch_kerzen(), h4_reihe()), [])  # FVG-Regeln: nein

    def test_forex_nur_kaeufe_und_yen_nur_einmal(self):
        art = BOTS["forex"]
        self.assertEqual(analysiere(self.ausbruch_kerzen(-1), h4_reihe(-1), art.regeln), [])
        z, = analysiere(self.ausbruch_kerzen(), h4_reihe(), art.regeln)
        g, = analysiere(self.ausbruch_kerzen(), h4_reihe(), BOTS["gold"].regeln)
        self.assertAlmostEqual(z.risiko / g.risiko, 1.5)
        e = protokoll.neuer_eintrag(z, FX["USDJPY"])
        self.assertEqual(bot.gleiche_wette(z, FX["EURJPY"], [e]), ["USDJPY BUY"])

    def test_forex_ablauf_neue_regeln(self):
        # Kerzen so legen, dass der Ausbruch um 10 Uhr New York kommt
        k = self.ausbruch_kerzen()
        ende = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)
        k = [dataclasses.replace(x, zeit=ende - (len(k) - i) * M15) for i, x in enumerate(k)]
        raus, buch = [], []
        with mock.patch.object(bot, "kerzen", side_effect=lambda *a: k), \
             mock.patch.object(bot, "h4_kerzen", side_effect=lambda *a: h4_reihe()), \
             mock.patch.object(bot, "termine", return_value=[]), \
             mock.patch.object(bot, "nur_handelszeit", side_effect=lambda k, *a: k), \
             mock.patch.dict(USD_KURS), \
             mock.patch.object(bot, "sende", raus.append), mock.patch("builtins.print"):
            bot.lauf(BOTS["forex"], False, {"gemeldet": {}}, buch, ende + timedelta(minutes=5))
        self.assertEqual([e["symbol"] for e in buch], ["USD/JPY"])
        self.assertIn("jetzt zum Marktpreis", raus[0])
        self.assertIn("Neue Regeln", raus[0])

    def test_alte_paare_bleiben_lesbar(self):
        for e in protokoll.lade(BOTS["forex"]):
            self.assertTrue(protokoll.markt(e).broker)

    def test_ausbruch_ablauf(self):
        def lauf(jetzt, k, buch):
            raus = []
            with mock.patch.object(bot, "kerzen", side_effect=lambda *a: k), \
                 mock.patch.object(bot, "h4_kerzen", side_effect=lambda *a: h4_reihe()), \
                 mock.patch.object(bot, "termine", return_value=[]), \
                 mock.patch.object(bot, "nur_handelszeit", side_effect=lambda k, *a: k), \
                 mock.patch.object(bot, "sende", raus.append), mock.patch("builtins.print"):
                bot.lauf(BOTS["gold"], False, {"gemeldet": {}}, buch, jetzt)
            return raus
        k, buch = self.ausbruch_kerzen(), []
        ende = k[-1].zeit + M15
        self.assertEqual(lauf(ende + timedelta(minutes=21), k, []), [])  # zu spät
        n, = lauf(ende + timedelta(minutes=2), k, buch)
        self.assertIn("jetzt zum Marktpreis", n)
        self.assertIn("Nicht mehr einsteigen über", n)
        self.assertNotIn("Limit-Order", n)
        self.assertEqual(buch[0]["art"], "Ausbruch")
        weg = k + [Kerze(ende, 101, 103, 101, 103)]  # Kurs schon zu weit gelaufen
        self.assertEqual(lauf(ende + timedelta(minutes=10), weg, []), [])
        k2 = k + [Kerze(ende, 101, 101.6, 100.9, 101.5)]  # noch ein Hoch: kein zweites Signal
        self.assertEqual(lauf(ende + M15, k2, buch), [])
        k3 = k2 + [Kerze(ende + M15, 101.5, 120, 101.4, 119)]
        self.assertIn("TP2 erreicht", lauf(ende + 2 * M15, k3, json.loads(json.dumps(buch)))[0])

    def test_backtest_bericht(self):
        k = beispiel(danach=[(103, 120, 102, 119)])
        self.assertIn("| **Alle** | 1 | 100% | 0% |", backtest.bericht("T", [(GOLD, z) for z in analysiere(k, h4_reihe())]))


if __name__ == "__main__":
    unittest.main()
