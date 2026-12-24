"""Die Checkliste als reine Rechenlogik: kein Internet, kein Telegram, keine Orders.

Signal-Bot und Backtest benutzen beide genau diese Datei. Was der Backtest misst,
ist also dasselbe, was der Bot meldet.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional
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
    sweep_rueckblick: int = 20   # das Extrem dieser Kerzen muss geholt werden
    sweep_fenster: int = 12      # der Sweep darf so viele Kerzen vor der FVG liegen
    sweep_noetig: bool = True
    impuls_atr: float = 1.5      # Mindestlänge der Impulskerze (Hoch bis Tief)
    fvg_atr: float = 0.3         # Mindesthöhe der Lücke
    max_alter: int = 60          # Zone verfällt nach so vielen Kerzen
    sl_puffer_atr: float = 0.1   # Abstand des SL hinter Zone und Docht
    ziel_r: float = 2.0          # TP = 2 x Risiko


@dataclass(frozen=True)
class Kerze:
    zeit: datetime  # Beginn der Kerze, UTC
    o: float
    h: float
    l: float
    c: float


@dataclass
class Zone:
    seite: str       # "LONG" oder "SHORT"
    index: int       # dritte Kerze der FVG
    zeit: datetime   # Schluss dieser Kerze
    unten: float
    oben: float
    impuls_x: float  # Impulskerze in ATR
    luecke_x: float  # Lücke in ATR
    sweep_preis: Optional[float]
    sweep_zeit: Optional[datetime]
    status: str = "aktiv"  # aktiv, einstieg, ungueltig, abgelaufen
    einstieg_index: Optional[int] = None
    einstieg_zeit: Optional[datetime] = None
    einstieg: float = 0.0
    sl: float = 0.0
    tp: float = 0.0

    @property
    def mitte(self) -> float:
        return (self.unten + self.oben) / 2

    @property
    def risiko(self) -> float:
        return abs(self.einstieg - self.sl)

    @property
    def id(self) -> str:
        return f"{self.seite}-{self.zeit:%Y%m%dT%H%M}"


def markt_offen(t: datetime) -> bool:
    """Gold handelt So 18:00 bis Fr 17:00 New York, täglich 17-18 Uhr Pause."""
    ny = t.astimezone(NEW_YORK)
    tag, stunde = ny.weekday(), ny.hour
    if stunde == 17 or tag == 5:
        return False
    if tag == 4:
        return stunde < 17
    if tag == 6:
        return stunde >= 18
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
        if i < r.ema_vorlauf:
            aus.append(0)
        else:
            aus.append(1 if c > s[i] > l[i] else -1 if c < s[i] < l[i] else 0)
    return aus


def trend_je_m15(m15: List[Kerze], h4: List[Kerze], r: Regeln) -> List[int]:
    """Nur H4-Kerzen, die vor Beginn der M15-Kerze schon fertig waren."""
    trend, aus, j = h4_trend(h4, r), [], -1
    for x in m15:
        while j + 1 < len(h4) and h4[j + 1].zeit + H4 <= x.zeit:
            j += 1
        aus.append(trend[j] if j >= 0 else 0)
    return aus


def finde_sweep(k: List[Kerze], i: int, long: bool, r: Regeln):
    """Jüngster Sweep vor Kerze i als (Preis des geholten Extrems, Index)."""
    for s in range(i - 1, i - 1 - r.sweep_fenster, -1):
        if s < r.sweep_rueckblick:
            break
        vorher = k[s - r.sweep_rueckblick:s]
        if long:
            marke = min(x.l for x in vorher)
            if k[s].l < marke < k[s].c:
                return marke, s
        else:
            marke = max(x.h for x in vorher)
            if k[s].h > marke > k[s].c:
                return marke, s
    return None


def neue_zone(k, a, trend, i, r) -> Optional[Zone]:
    if i < 3 or not trend[i] or a[i - 2] is None:
        return None
    long = trend[i] > 0
    basis = a[i - 2]  # ATR vor dem Impuls, sonst macht er sich selbst kleiner
    if basis <= 0:
        return None
    imp = k[i - 1]
    unten, oben = (k[i - 2].h, k[i].l) if long else (k[i].h, k[i - 2].l)
    if oben - unten < r.fvg_atr * basis or oben <= unten:
        return None
    if imp.h - imp.l < r.impuls_atr * basis:
        return None
    if (imp.c <= imp.o) if long else (imp.c >= imp.o):
        return None
    sweep = finde_sweep(k, i, long, r)
    if r.sweep_noetig and sweep is None:
        return None
    return Zone("LONG" if long else "SHORT", i, k[i].zeit + M15, unten, oben,
                (imp.h - imp.l) / basis, (oben - unten) / basis,
                sweep[0] if sweep else None, k[sweep[1]].zeit if sweep else None)


def pruefe_zone(z: Zone, x: Kerze, i: int, atr_wert: float, trend: int, r: Regeln):
    """Verarbeitet eine abgeschlossene Kerze für eine aktive Zone."""
    long = z.seite == "LONG"
    if i - z.index > r.max_alter:
        z.status = "abgelaufen"
    elif (x.c < z.unten) if long else (x.c > z.oben):
        z.status = "ungueltig"
    elif trend == (1 if long else -1):
        if long:
            ja = x.l <= z.mitte < x.c and x.c > x.o
        else:
            ja = x.h >= z.mitte > x.c and x.c < x.o
        if ja:
            puffer = r.sl_puffer_atr * atr_wert
            z.status, z.einstieg_index = "einstieg", i
            z.einstieg_zeit, z.einstieg = x.zeit + M15, x.c
            z.sl = min(z.unten, x.l) - puffer if long else max(z.oben, x.h) + puffer
            z.tp = z.einstieg + r.ziel_r * (z.einstieg - z.sl)


def analysiere(m15: List[Kerze], h4: List[Kerze], r: Regeln = Regeln()) -> List[Zone]:
    """Spielt alle Kerzen der Reihe nach durch. Erwartet nur fertige M15-Kerzen."""
    a, trend = atr(m15, r.atr_laenge), trend_je_m15(m15, h4, r)
    alle, aktiv = [], []
    for i, x in enumerate(m15):
        for z in aktiv:
            pruefe_zone(z, x, i, a[i], trend[i], r)
        aktiv = [z for z in aktiv if z.status == "aktiv"]
        neu = neue_zone(m15, a, trend, i, r)
        if neu and not any(z.seite == neu.seite and z.unten < neu.oben
                           and neu.unten < z.oben for z in aktiv):
            alle.append(neu)
            aktiv.append(neu)
    return alle


def ergebnis(z: Zone, danach: List[Kerze]) -> Optional[str]:
    """'TP', 'SL' oder None (noch offen). Trifft eine Kerze beides, zählt SL."""
    for x in danach:
        if (x.l <= z.sl) if z.seite == "LONG" else (x.h >= z.sl):
            return "SL"
        if (x.h >= z.tp) if z.seite == "LONG" else (x.l <= z.tp):
            return "TP"
    return None


def jetzt_utc() -> datetime:
    return datetime.now(timezone.utc)
