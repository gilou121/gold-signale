import random
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
import index_bot as ib
from daten import DatenFehler
from strategie import Kerze

UTC = timezone.utc


def tage(n, seed=1):
    rnd, p, t, k = random.Random(seed), 400.0, datetime(2020, 1, 1, tzinfo=UTC), []
    while len(k) < n:
        if t.weekday() < 5:
            o = p * (1 + rnd.gauss(0, .004))
            c = o * (1 + rnd.gauss(.0006, .011))
            k.append(Kerze(t, o, max(o, c) * (1 + abs(rnd.gauss(0, .003))),
                           min(o, c) * (1 - abs(rnd.gauss(0, .003))), c))
            p = c
        t += timedelta(days=1)
    return k


class Index(unittest.TestCase):
    def test_jeden_morgen_wie_backtest(self):
        """Tag für Tag muss dasselbe herauskommen wie in der Rückschau."""
        sl = 0
        for seed in (1, 2):
            k = tage(700, seed)
            s, arten = {"trade": None, "fertig": []}, []
            for i in range(206, len(k)):
                arten += [a for a, _ in ib.schritt(s, ib.Lage(k[:i]), k[i].zeit.date())]
            soll = [x for x in ib.backtest(k) if x["bis"] < k[-1].zeit.date().isoformat()]
            self.assertGreater(len(soll), 10)
            self.assertEqual(s["fertig"][:len(soll)], soll)
            sl += arten.count("sl")
        self.assertGreater(sl, 0)

    def lauf(self, s, jetzt, k, test=False):
        raus = []
        with mock.patch.object(ib, "kerzen", return_value=k) as holen, \
             mock.patch.object(ib, "sende", raus.append), mock.patch("builtins.print"):
            ib.lauf(s, jetzt, test)
        return raus, holen.call_count

    def test_ablauf(self):
        k = tage(700)
        i = next(i for i in range(450, 700) if ib.Lage(k[:i]).kaufen(i - 1)
                 and k[i].zeit.weekday() < 5)
        d, s = k[i].zeit, {"trade": None, "fertig": []}
        self.assertEqual(self.lauf(s, d + timedelta(hours=11), k), ([], 0))  # zu früh
        # heutige, noch laufende Kerze ist in k enthalten und darf nicht zählen
        (n,), _ = self.lauf(s, d + timedelta(hours=15), k[:i + 1])
        self.assertIn("US500", n)
        self.assertIn("15:30", n)
        self.assertIn("Punkte unter deinem Einstiegskurs", n)
        self.assertEqual(self.lauf(s, d + timedelta(hours=16), k), ([], 0))  # nur einmal pro Tag
        (n,), _ = self.lauf(s, d + timedelta(hours=16), k[:i + 1], test=True)
        self.assertIn("Offener Trade: ja", n)

    def test_senden_fehlgeschlagen_wird_wiederholt(self):
        k = tage(700)
        i = next(i for i in range(450, 700) if ib.Lage(k[:i]).kaufen(i - 1))
        s = {"trade": None, "fertig": []}
        with mock.patch.object(ib, "kerzen", return_value=k[:i]), mock.patch("builtins.print"), \
             mock.patch.object(ib, "sende", side_effect=DatenFehler("weg")):
            with self.assertRaises(DatenFehler):
                ib.lauf(s, k[i].zeit + timedelta(hours=15), False)
        self.assertEqual(s, {"trade": None, "fertig": []})

    def test_alte_kurse(self):
        k = tage(700)
        with self.assertRaises(DatenFehler):
            self.lauf({}, k[-1].zeit + timedelta(days=9, hours=15), k, test=True)

    def test_texte(self):
        s = {"fertig": [{"prozent": 1.2, "sl": False}, {"prozent": -5.0, "sl": True}]}
        self.assertIn("1 von 2 im Plus, 1x SL", ib.text("sl", s["fertig"][1], s, date(2027, 1, 4)))
        self.assertIn("heute schliessen", ib.text("raus", {}, s, date(2027, 1, 4)))


if __name__ == "__main__":
    unittest.main()
