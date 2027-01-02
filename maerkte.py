"""Welcher Bot welche Märkte prüft, und was dort anders ist."""
from dataclasses import dataclass
from typing import Optional, Tuple

from strategie import Regeln

# Zum Umrechnen von Yen in Dollar. Der Bot trägt den aktuellen Kurs ein, sobald er ihn hat.
USD_KURS = {"JPY": 160.0}


@dataclass(frozen=True)
class Markt:
    symbol: str                  # Name bei Twelve Data
    broker: str                  # Name in MetaTrader
    stellen: int                 # Nachkommastellen in den Meldungen
    spread: float                # angenommener Spread als Kursabstand
    waehrungen: Tuple[str, ...]  # wessen Nachrichten zählen
    pip: Optional[float] = None  # None = Gold, dort in USD
    pause: bool = False          # tägliche Pause 17-18 Uhr New York

    def usd(self, abstand: float, kurs: float) -> float:
        """Wert einer Kursbewegung in USD bei 0.01 Lot."""
        if self.pip is None:
            return abstand  # 0.01 Lot = 1 Unze
        wert = abstand * 1000  # 0.01 Lot = 1000 Einheiten der ersten Währung
        if self.symbol.endswith("/USD"):
            return wert
        if not self.symbol.startswith("USD/"):  # EUR/JPY: der Kurs selbst gäbe Euro statt Dollar
            kurs = USD_KURS[self.waehrungen[1]]
        return wert / kurs

    def abstand(self, a: float) -> str:
        return f"{a:.1f} USD" if self.pip is None else f"{a / self.pip:.0f} Pips"

    def dollar(self, seite: str) -> int:
        """+1 = setzt auf steigenden Dollar, -1 = auf fallenden. Bei EUR/JPY zählt es wie USD/JPY."""
        kauf = 1 if seite == "BUY" else -1
        return -kauf if self.symbol.endswith("/USD") else kauf


def _paar(symbol, spread_pips, stellen=5):
    pip = 0.01 if symbol.endswith("JPY") else 0.0001
    return Markt(symbol, symbol.replace("/", ""), stellen, round(spread_pips * pip, 6),
                 tuple(symbol.split("/")), pip)


GOLD = Markt("XAU/USD", "XAUUSD", 1, 0.30, ("USD",), pause=True)
# Bis Januar 2027 im Forex-Bot, bleiben hier für die alten Einträge im Protokoll
FRUEHER = (_paar("EUR/USD", 1.0), _paar("GBP/USD", 1.3), _paar("USD/CHF", 1.5),
           _paar("USD/CAD", 1.5), _paar("AUD/USD", 1.2))


@dataclass(frozen=True)
class BotArt:
    name: str
    maerkte: Tuple[Markt, ...]
    datei: str                         # Anhang für state/protokoll
    test_quote: Tuple[int, int, int]   # Backtest in %: TP2, ohne Verlust, SL
    test_schnitt: float
    stunden_ny: Tuple[int, int] = (0, 24)  # nur in diesen New Yorker Stunden suchen
    h4_merken: bool = False            # spart Abfragen beim Gratis-Plan
    regeln: Regeln = Regeln()
    hinweis: str = ""                  # steht unter jedem Setup


BOTS = {
    "gold": BotArt("Gold", (GOLD,), "", (30, 23, 46), 0.09,
                   regeln=Regeln(fvg=False, ausbruch=True)),
    # Nur Käufe: Verkäufe verloren im Test und kosten beim Yen jede Nacht Zinsen.
    # USD/JPY steht vorn, weil sein Kurs EUR/JPY in Dollar umrechnet.
    "forex": BotArt("Forex", (_paar("USD/JPY", 1.2, 3), _paar("EUR/JPY", 1.6, 3)),
                    "_forex", (29, 27, 44), 0.12, stunden_ny=(2, 16), h4_merken=True,
                    regeln=Regeln(fvg=False, ausbruch=True, ausbruch_sl_atr=6.0, nur_kauf=True),
                    hinweis="🧪 <b>TESTBETRIEB:</b> neue Regeln seit Januar 2027. "
                            "Zuerst auf dem Demokonto handeln."),
}
