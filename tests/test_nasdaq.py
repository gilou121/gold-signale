import json
import random
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
import nasdaq_bot as nb
from daten import DatenFehler
from strategie import M15, Kerze

UTC = timezone.utc


def kurve(werte, ende=datetime(2026, 12, 2, 17, tzinfo=UTC)):
    """Aus Schlusskursen Kerzen machen, die letzte endet um ende (12 Uhr New York)."""
    k, vor = [], werte[0]
    for i, c in enumerate(werte):
        k.append(Kerze(ende - (len(werte) - i) * M15, vor, max(vor, c) + 1, min(vor, c) - 1, c))
        vor = c
    return k


RUHE = [20000 + (i % 2) * 4 for i in range(100)]
ANSTIEG = [20000 + 20 * i for i in range(1, 9)]          # bis 20160, Hoch 20161
RUECK = [20130, 20100, 20110, 20080, 20070]               # unter die Mitte
SETUP = RUHE + ANSTIEG + RUECK + [20112]                  # Schluss über dem Hoch der Vorkerze


def zufall(seed, n=6000):
    r, t, p, k = random.Random(seed), datetime(2026, 1, 5, tzinfo=UTC), 20000.0, []
    while len(k) < n:
        if t.weekday() < 5:
            c = p + r.gauss(0, 50 if 14 <= t.hour < 21 else 12)  # US-Zeit bewegt mehr, wie in echt
            k.append(Kerze(t, p, max(p, c) + abs(r.gauss(0, 8)), min(p, c) - abs(r.gauss(0, 8)), c))
            p = c
        t += M15
    return k


class Nasdaq(unittest.TestCase):
    def test_setup(self):
        k = kurve(SETUP)
        (i, abstand), = nb.signale(k)
        self.assertEqual(i, len(k) - 1)
        self.assertAlmostEqual(abstand, 20161 - 20069)  # so lang wie der Rücklauf
        self.assertEqual(list(nb.signale(k[:-1])), [])
        # drei rote Kerzen in Folge: kein Trade
        rot = RUHE + ANSTIEG + [20130, 20100, 20070, 20075, 20112]
        self.assertEqual(list(nb.signale(kurve(rot))), [])
        # Rücklauf erreicht die Mitte nicht
        self.assertEqual(list(nb.signale(kurve(RUHE + ANSTIEG + [20130, 20110, 20140]))), [])

    def test_ausgang(self):
        k = kurve(SETUP + [20100, 20000])
        self.assertEqual(nb.ausgang(k, len(SETUP) - 1, 92)[0], -1)
        k = kurve(SETUP + [20200, 20300])
        self.assertEqual(nb.ausgang(k, len(SETUP) - 1, 92)[0], 2)
        self.assertIsNone(nb.ausgang(kurve(SETUP + [20120]), len(SETUP) - 1, 92))
        k = k[:len(SETUP)] + [Kerze(k[-2].zeit, 19900, 19910, 19890, 19900)]  # Kurslücke unter dem SL
        self.assertLess(nb.ausgang(k, len(SETUP) - 1, 92)[0], -2)

    def test_live_wie_backtest(self):
        """Kerze für Kerze muss dasselbe herauskommen wie in der Rückschau."""
        zahl = 0
        for seed in range(5):
            k, s = zufall(seed), {"trade": None, "fertig": []}
            for n in range(500, len(k)):
                if not nb.in_zeit(k[n - 1]):
                    continue
                nb.schritt(s, k[max(0, n - 400):n], k[n - 1].zeit + M15 + timedelta(minutes=1))
            ab = k[500].zeit.isoformat()
            soll = [x for x in nb.backtest(k, 0) if x["zeit"] > ab]
            # Die Rückschau kann am Anfang noch in einem älteren Trade stecken
            ist = [x["zeit"] for x in s["fertig"]]
            gemeinsam = [x for x in soll if x["zeit"] in ist]
            self.assertGreaterEqual(len(gemeinsam), 0.9 * len(soll))
            for x in gemeinsam:
                y = next(y for y in s["fertig"] if y["zeit"] == x["zeit"])
                self.assertAlmostEqual(x["r"], y["r"], delta=0.02)
            zahl += len(gemeinsam)
        self.assertGreater(zahl, 20)

    def lauf(self, s, k, jetzt):
        raus = []
        with mock.patch.object(nb, "hole", return_value=k), mock.patch.object(nb, "sende", raus.append), \
             mock.patch.object(nb, "termine", return_value=[]), mock.patch("builtins.print"):
            nb.lauf(s, jetzt, False)
        return raus

    def test_ablauf(self):
        voll = kurve(RUHE * 5 + SETUP[100:] + [20110])     # letzte Kerze läuft noch
        ende = voll[-1].zeit
        s = {"trade": None, "fertig": []}
        n, = self.lauf(s, voll, ende + timedelta(minutes=1))
        self.assertIn("92 Punkte unter", n)
        self.assertIn("184 Punkte über", n)
        self.assertIn("Keine wichtigen Nachrichten", n)
        self.assertEqual(self.lauf(s, voll, ende + timedelta(minutes=2)), [])
        k = kurve([x.c for x in voll[:-1]] + [20300, 20310, 20310], ende + 3 * M15)
        n, = self.lauf(s, k, ende + 3 * M15)
        self.assertIn("TP erreicht", n)
        self.assertIsNone(s["trade"])
        self.assertEqual(self.lauf(s, k, ende + 3 * M15), [])
        # zu spät oder ausserhalb der Börsenzeit: nichts
        self.assertEqual(self.lauf({"trade": None}, voll, ende + timedelta(minutes=41)), [])
        nachts = [Kerze(x.zeit - timedelta(hours=9), x.o, x.h, x.l, x.c) for x in voll]
        self.assertEqual(self.lauf({"trade": None}, nachts, nachts[-1].zeit + M15), [])

    def test_senden_scheitert_signal_bleibt(self):
        k, s = kurve(RUHE * 5 + SETUP[100:] + [20110]), {"trade": None, "fertig": []}
        with mock.patch.object(nb, "hole", return_value=k), mock.patch.object(nb, "termine", return_value=[]), \
             mock.patch.object(nb, "sende", side_effect=DatenFehler("weg")), mock.patch("builtins.print"):
            with self.assertRaises(DatenFehler):
                nb.lauf(s, k[-1].zeit + M15, False)
        self.assertIsNone(s["trade"])

    def test_rollsprung(self):
        k = kurve([20000] * 50, datetime(2026, 12, 18, 21, tzinfo=UTC))
        spaeter = [Kerze(x.zeit + timedelta(days=3), x.o + 200, x.h + 200, x.l + 200, x.c + 200) for x in k]
        g = nb.ohne_rollsprung(k + spaeter)
        self.assertEqual({x.c for x in g}, {20200})
        normal = [Kerze(x.zeit - timedelta(days=30), x.o, x.h, x.l, x.c) for x in k + spaeter]
        self.assertEqual(nb.ohne_rollsprung(normal), normal)  # echte Lücken bleiben

    def test_lesen(self):
        j = {"chart": {"result": [{"timestamp": [1800, 900, 2700, 2750], "indicators": {"quote": [{
            "open": [2, 1, None, 9], "high": [2, 1, 3, 9], "low": [2, 1, 3, 9], "close": [2, 1, 3, 9]}]}}]}}
        self.assertEqual([x.c for x in nb.lese(j)], [1, 2])
        with self.assertRaises(DatenFehler):
            nb.lese({"chart": {"result": None}})


if __name__ == "__main__":
    unittest.main()
