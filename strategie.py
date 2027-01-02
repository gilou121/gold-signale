"""Die Checkliste als reine Rechenlogik: kein Internet, kein Telegram, keine Orders.

Signal-Bot und Backtest benutzen beide genau diese Datei. Was der Backtest misst,
ist also dasselbe, was der Bot meldet.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple
from zoneinfo import ZoneInfo

M15 = timedelta(minutes=15)
H4 = timedelta(hours=4)
NEW_YORK = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Regeln:
    atr_laenge: int = 14
    ema_schnell: int = 50
    ema_langsam: int = 200
    ema_vorlauf: int = 400       # so viele H4-Kerzen, bis die EMA200 verlässlich ist
    trend_jahr: int = 1500       # Kurs muss auch gegenüber vor so vielen H4-Kerzen passen
    trend_monat: int = 126
    impuls_atr: float = 1.5      # Mindestlänge der Impulskerze (Hoch bis Tief)
    fvg_atr: float = 0.3         # Mindesthöhe der Lücke
    bruch_kerzen: int = 20       # Schluss muss über/unter dem Extrem dieser Kerzen liegen
    bruch_noetig: bool = True
    sweep_rueckblick: int = 20
    sweep_fenster: int = 12
    sweep_noetig: bool = False   # im Test über 4 Jahre ohne Nutzen, darum nur Info
    sl_kerzen: int = 13          # SL hinter dem Extrem dieser Kerzen
    sl_puffer_atr: float = 0.1
    sl_min_atr: float = 3.0      # näher am Entry wird der SL zu oft vom Rauschen getroffen
    fvg: bool = True
    ausbruch: bool = False       # andere Strategie, für Gold besser, für Währungen nicht
    ausbruch_kerzen: int = 220   # 55 Handelsstunden
    ausbruch_sl_atr: float = 4.0
    nur_kauf: bool = False       # Verkäufe auslassen
    max_alter: int = 60          # Order verfällt nach so vielen Kerzen (15 Stunden)


@dataclass(frozen=True)
class Kerze:
    zeit: datetime  # Beginn der Kerze, UTC
    o: float
    h: float
    l: float
    c: float


@dataclass
class Setup:
    seite: str            # "BUY" oder "SELL"
    index: int            # dritte Kerze der FVG
    zeit: datetime        # Schluss dieser Kerze
    unten: float          # Entry-Zone
    oben: float
    sl: float
    pruefungen: List[Tuple[str, bool]]
    status: str = "wartet"  # wartet, offen, fertig, abgelaufen
    ende_wartend: Optional[int] = None  # Kerze, in der gefüllt wurde oder die Order verfiel
    ende_zeit: Optional[datetime] = None
    ziele: int = 0                      # wie viele TPs erreicht wurden
    r_geteilt: Optional[float] = None   # je 1/3 bei TP1-3, nach TP1 SL auf Einstand
    r_tp2: Optional[float] = None       # alles bei TP2, SL bleibt stehen
    r_schutz: Optional[float] = None    # so meldet es der Bot: TP2, nach TP1 SL auf Einstand
    ende_schutz: Optional[datetime] = None
    art: str = "FVG"                    # oder "Ausbruch": sofort zum Marktpreis einsteigen

    @property
    def richtung(self) -> int:
        return 1 if self.seite == "BUY" else -1

    @property
    def einstieg(self) -> float:
        return (self.unten + self.oben) / 2

    @property
    def risiko(self) -> float:
        return abs(self.einstieg - self.sl)

    def tp(self, n: int) -> float:
        return self.einstieg + self.richtung * n * self.risiko

    @property
    def id(self) -> str:
        return f"{self.seite}-{self.zeit:%Y%m%dT%H%M}" + ("-A" if self.art == "Ausbruch" else "")


def markt_offen(t: datetime, pause: bool = True) -> bool:
    """So 17:00 bis Fr 17:00 New York. Gold hat zusätzlich täglich 17-18 Uhr Pause."""
    ny = t.astimezone(NEW_YORK)
    tag, stunde = ny.weekday(), ny.hour
    if pause and stunde == 17:
        return False
    if tag == 5:
        return False
    if tag == 4:
        return stunde < 17
    if tag == 6:
        return stunde >= 17
    return True


def ema(werte: List[float], laenge: int) -> List[float]:
    a, aus = 2 / (laenge + 1), []
    for w in werte:
        aus.append(w if not aus else aus[-1] + a * (w - aus[-1]))
    return aus


def atr(k: List[Kerze], laenge: int) -> List[Optional[float]]:
    """ATR nach Wilder, wie ta.atr() in TradingView."""
    aus, summe = [], 0.0
    for i, x in enumerate(k):
        tr = x.h - x.l
        if i:
            tr = max(tr, abs(x.h - k[i - 1].c), abs(x.l - k[i - 1].c))
        if i < laenge:
            summe += tr
            aus.append(summe / laenge if i == laenge - 1 else None)
        else:
            aus.append((aus[-1] * (laenge - 1) + tr) / laenge)
    return aus


def h4_trend(h4: List[Kerze], r: Regeln) -> List[int]:
    """+1 = nur Long, -1 = nur Short, 0 = nichts tun."""
    schluss = [x.c for x in h4]
    s, l = ema(schluss, r.ema_schnell), ema(schluss, r.ema_langsam)
    aus = []
    for i, c in enumerate(schluss):
        if i < max(r.ema_vorlauf, r.trend_jahr, r.trend_monat):
            aus.append(0)
            continue
        jahr, monat = schluss[i - r.trend_jahr], schluss[i - r.trend_monat]
        aus.append(1 if c > s[i] > l[i] and c > max(jahr, monat) else
                   -1 if c < s[i] < l[i] and c < min(jahr, monat) else 0)
    return aus


def jahres_trend(h4: List[Kerze], r: Regeln) -> List[int]:
    return [0 if i < r.trend_jahr else 1 if x.c > h4[i - r.trend_jahr].c else -1
            for i, x in enumerate(h4)]


def je_m15(m15: List[Kerze], h4: List[Kerze], trend: List[int]) -> List[int]:
    """Nur H4-Kerzen, die vor Beginn der M15-Kerze schon fertig waren."""
    aus, j = [], -1
    for x in m15:
        while j + 1 < len(h4) and h4[j + 1].zeit + H4 <= x.zeit:
            j += 1
        aus.append(trend[j] if j >= 0 else 0)
    return aus


def wilder(werte: List[float], laenge: int) -> List[float]:
    aus = []
    for w in werte:
        aus.append(w if not aus else aus[-1] + (w - aus[-1]) / laenge)
    return aus


def rsi_adx(k: List[Kerze]):
    auf, ab, plus, minus = [0.0], [0.0], [0.0], [0.0]
    for v, x in zip(k, k[1:]):
        auf.append(max(x.c - v.c, 0))
        ab.append(max(v.c - x.c, 0))
        hoch, tief = x.h - v.h, v.l - x.l
        plus.append(hoch if hoch > tief and hoch > 0 else 0)
        minus.append(tief if tief > hoch and tief > 0 else 0)
    rsi = [100 * a / (a + b) if a + b else 50
           for a, b in zip(wilder(auf, 14), wilder(ab, 14))]
    adx = wilder([100 * abs(p - m) / (p + m) if p + m else 0
                  for p, m in zip(wilder(plus, 14), wilder(minus, 14))], 14)
    return rsi, adx


def hat_sweep(k: List[Kerze], i: int, kauf: bool, r: Regeln) -> bool:
    """Docht holt ein altes Extrem, der Schluss liegt wieder zurück."""
    for s in range(max(i - r.sweep_fenster, r.sweep_rueckblick), i):
        vorher = k[s - r.sweep_rueckblick:s]
        if kauf and k[s].l < min(x.l for x in vorher) < k[s].c:
            return True
        if not kauf and k[s].h > max(x.h for x in vorher) > k[s].c:
            return True
    return False


class Analyse:
    def __init__(self, m15: List[Kerze], h4: List[Kerze], r: Regeln):
        self.k, self.r = m15, r
        schluss = [x.c for x in m15]
        self.atr = atr(m15, r.atr_laenge)
        self.trend = je_m15(m15, h4, h4_trend(h4, r))
        self.jahr = je_m15(m15, h4, jahres_trend(h4, r)) if r.ausbruch else []
        self.e9, self.e21, self.e50, self.e200 = (ema(schluss, n) for n in (9, 21, 50, 200))
        self.rsi, self.adx = rsi_adx(m15)

    def neues_setup(self, i: int) -> Optional[Setup]:
        k, r = self.k, self.r
        if i < r.bruch_kerzen + 2 or not self.trend[i] or self.atr[i - 2] is None:
            return None
        kauf = self.trend[i] > 0
        basis = self.atr[i - 2]  # ATR vor dem Impuls, sonst macht er sich selbst kleiner
        imp = k[i - 1]
        unten, oben = (k[i - 2].h, k[i].l) if kauf else (k[i].h, k[i - 2].l)
        if oben <= unten or oben - unten < r.fvg_atr * basis:
            return None
        if imp.h - imp.l < r.impuls_atr * basis:
            return None
        if (imp.c <= imp.o) if kauf else (imp.c >= imp.o):
            return None
        davor = k[i - 2 - r.bruch_kerzen:i - 2]
        bruch = (k[i].c > max(x.h for x in davor)) if kauf else (k[i].c < min(x.l for x in davor))
        sweep = hat_sweep(k, i, kauf, r)
        if (r.bruch_noetig and not bruch) or (r.sweep_noetig and not sweep):
            return None
        nah = k[max(0, i - r.sl_kerzen + 1):i + 1]
        puffer = r.sl_puffer_atr * self.atr[i]
        sl = min(x.l for x in nah) - puffer if kauf else max(x.h for x in nah) + puffer
        s = 1 if kauf else -1
        einstieg = (unten + oben) / 2
        sl = einstieg - s * max((einstieg - sl) * s, r.sl_min_atr * self.atr[i])
        tag = k[max(0, i - 96):i + 1]
        tagesmitte = (max(x.h for x in tag) + min(x.l for x in tag)) / 2
        kraft = self.rsi[i] if kauf else 100 - self.rsi[i]
        return Setup("BUY" if kauf else "SELL", i, k[i].zeit + M15, unten, oben, sl, [
            ("H4-Trend", True),
            ("Monats- und Jahrestrend", True),
            ("Impuls + FVG", True),
            ("Strukturbruch", bruch),
            ("Liquidity Sweep", sweep),
            ("M15-Trend EMA50/200", (self.e50[i] - self.e200[i]) * s > 0),
            ("EMA 9/21", (self.e9[i] - self.e21[i]) * s > 0),
            ("RSI", 50 <= kraft <= 70),
            ("Trendstärke ADX", self.adx[i] >= 20),
            ("London/New York", 3 <= k[i].zeit.astimezone(NEW_YORK).hour < 16),
            ("Discount" if kauf else "Premium",
             (einstieg - tagesmitte) * s < 0),
        ])


    def neuer_ausbruch(self, i: int) -> Optional[Setup]:
        """Schluss über dem Hoch (unter dem Tief) der letzten 55 Stunden, mit dem Jahrestrend."""
        k, r = self.k, self.r
        if i < r.ausbruch_kerzen or not self.jahr[i]:
            return None
        s, c = self.jahr[i], k[i].c
        if r.nur_kauf and s < 0:
            return None
        davor = k[i - r.ausbruch_kerzen:i]
        if not (c > max(x.h for x in davor) if s > 0 else c < min(x.l for x in davor)):
            return None
        return Setup("BUY" if s > 0 else "SELL", i, k[i].zeit + M15, c, c,
                     c - s * r.ausbruch_sl_atr * self.atr[i], [
                         ("Jahrestrend", True),
                         ("Ausbruch aus 55 Stunden", True),
                         ("H4- und Monatstrend", self.trend[i] == s),
                         ("M15-Trend EMA50/200", (self.e50[i] - self.e200[i]) * s > 0),
                         ("Trendstärke ADX", self.adx[i] >= 20),
                     ], art="Ausbruch")


def verfolge(z: Setup, k: List[Kerze], max_alter: int) -> None:
    """Spielt nach, was mit einer Limit-Order in der Zonenmitte passiert wäre.

    Vorsichtig gerechnet: Trifft eine Kerze SL und TP, zählt SL. In der Kerze der
    Füllung zählt ein SL, ein TP aber nicht. Bei r_schutz gilt der SL auf Einstand erst
    eine ganze Kerze nach TP1: So lange dauert es, bis die Nachricht gelesen ist.
    """
    kauf, s = z.seite == "BUY", z.richtung
    letzte = z.index + max_alter
    if z.art == "Ausbruch" and z.index + 1 >= len(k):
        return
    for j in range(z.index + 1, min(letzte + 1, len(k))):
        if z.art == "Ausbruch":
            break
        if (k[j].l <= z.einstieg) if kauf else (k[j].h >= z.einstieg):
            break
    else:
        if len(k) > letzte:
            z.status, z.ende_wartend, z.ende_zeit = "abgelaufen", letzte, k[letzte].zeit + M15
        return
    z.status, z.ende_wartend = "offen", j
    schutz_ab = None
    for n in range(j, len(k)):
        x = k[n]
        gegen, dafuer = (x.l, x.h) if kauf else (x.h, x.l)
        sl_weg = (gegen - z.sl) * s <= 0
        if z.r_geteilt is None:
            stop = z.sl if z.ziele == 0 else z.einstieg
            if (gegen - stop) * s <= 0:
                z.r_geteilt = -1.0 if z.ziele == 0 else sum(range(1, z.ziele + 1)) / 3
            elif n > j:
                while z.ziele < 3 and (dafuer - z.tp(z.ziele + 1)) * s >= 0:
                    z.ziele += 1
                if z.ziele == 3:
                    z.r_geteilt = 2.0
        if z.r_tp2 is None:
            if sl_weg:
                z.r_tp2 = -1.0
            elif n > j and (dafuer - z.tp(2)) * s >= 0:
                z.r_tp2 = 2.0
        if z.r_schutz is None:
            aktiv = schutz_ab is not None and n >= schutz_ab
            am_start = (x.o - z.einstieg) * s / z.risiko
            if aktiv and n == schutz_ab and am_start <= 0:
                z.r_schutz = max(am_start, -1.0)  # SL geht nicht mehr auf Einstand: schliessen
            elif aktiv and (gegen - z.einstieg) * s <= 0:
                z.r_schutz = 0.0
            elif sl_weg:
                z.r_schutz = -1.0
            elif n > j and (dafuer - z.tp(2)) * s >= 0:
                z.r_schutz = 2.0
            elif n > j and schutz_ab is None and (dafuer - z.tp(1)) * s >= 0:
                schutz_ab = n + 2
            if z.r_schutz is not None:
                z.ende_schutz = x.zeit + M15
        if z.r_geteilt is not None and z.r_tp2 is not None and z.r_schutz is not None:
            z.status, z.ende_zeit = "fertig", x.zeit + M15
            return


def analysiere(m15: List[Kerze], h4: List[Kerze], r: Regeln = Regeln()) -> List[Setup]:
    """Findet alle Setups. Erwartet nur fertige M15-Kerzen."""
    a, alle = Analyse(m15, h4, r), []
    for i in range(len(m15) if r.fvg else 0):
        neu = a.neues_setup(i)
        if not neu:
            continue
        # Kein zweites Signal für dieselbe Zone, solange die erste Order noch wartet
        if any(z.seite == neu.seite and z.unten < neu.oben and neu.unten < z.oben
               and (z.ende_wartend is None or z.ende_wartend > i) for z in alle[-10:]):
            continue
        verfolge(neu, m15, r.max_alter)
        alle.append(neu)
    if r.ausbruch:
        for neu in filter(None, map(a.neuer_ausbruch, range(len(m15)))):
            verfolge(neu, m15, r.max_alter)
            alle.append(neu)
        alle.sort(key=lambda z: z.zeit)
    return alle


def jetzt_utc() -> datetime:
    return datetime.now(timezone.utc)
