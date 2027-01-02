"""Welcher Bot welche Märkte prüft, und was dort anders ist."""
from dataclasses import dataclass
from typing import Optional, Tuple

from strategie import Regeln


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
        return wert if self.symbol.endswith("/USD") else wert / kurs

    def abstand(self, a: float) -> str:
        return f"{a:.1f} USD" if self.pip is None else f"{a / self.pip:.0f} Pips"

    def dollar(self, seite: str) -> int:
        """+1 = setzt auf steigenden Dollar, -1 = auf fallenden."""
        kauf = 1 if seite == "BUY" else -1
        return -kauf if self.symbol.endswith("/USD") else kauf


def _paar(symbol, spread_pips, stellen=5):
    pip = 0.01 if symbol.endswith("JPY") else 0.0001
    return Markt(symbol, symbol.replace("/", ""), stellen, round(spread_pips * pip, 6),
                 tuple(symbol.split("/")), pip)


GOLD = Markt("XAU/USD", "XAUUSD", 1, 0.30, ("USD",), pause=True)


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
    "gold": BotArt("Gold", (GOLD,), "", (34, 23, 43), 0.23,
                   regeln=Regeln(fvg=False, ausbruch=True)),
    # USD/CNY fehlt mit Absicht: IC Markets führt es nicht (nur USDCNH).
    "forex": BotArt("Forex", (
        _paar("EUR/USD", 1.0), _paar("USD/JPY", 1.2, 3), _paar("GBP/USD", 1.3),
        _paar("USD/CHF", 1.5), _paar("USD/CAD", 1.5), _paar("AUD/USD", 1.2),
    ), "_forex", (28, 22, 50), 0.01, stunden_ny=(2, 16), h4_merken=True,
        hinweis="🧪 <b>TESTBETRIEB:</b> Bei Währungen brachten diese Regeln im "
                "Backtest keinen Gewinn. Nur Demokonto."),
}
