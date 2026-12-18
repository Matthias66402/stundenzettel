"""Fahrtkosten und Verpflegungspauschalen (Diäten) für Arbeitnehmer im Inland.

Reine Rechenlogik ohne Datenbank, Netz oder Sprachmodell. Grundlage sind § 9 EStG und das
BMF-Schreiben vom 25.11.2020 zu Reisekosten. Kein Ersatz für eine Steuerberatung.
"""
import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

NULL = Decimal("0")
ACHT_STUNDEN = timedelta(hours=8)
UNTERBRECHUNG_TAGE = 28


@dataclass(frozen=True)
class Saetze:
    entfernung_km: Decimal
    entfernung_hoechstbetrag: Decimal
    reise_km_pkw: Decimal
    reise_km_motorrad: Decimal
    verpflegung_voll: Decimal
    verpflegung_teil: Decimal
    kuerzung_fruehstueck: Decimal
    kuerzung_hauptmahlzeit: Decimal


class FahrtArt(StrEnum):
    AUSWAERTS = "auswaerts"      # wechselnder Einsatzort: gefahrene Kilometer
    ENTFERNUNG = "entfernung"    # erste Tätigkeitsstätte oder dauerhafter Sammelpunkt


class Verkehrsmittel(StrEnum):
    PKW = "pkw"
    FIRMENWAGEN = "firmenwagen"
    MOTORRAD = "motorrad"
    OEPNV = "oepnv"
    MITFAHRER = "mitfahrer"


class MahlzeitArt(StrEnum):
    FRUEHSTUECK = "fruehstueck"
    MITTAG = "mittag"
    ABEND = "abend"


@dataclass(frozen=True)
class Mahlzeit:
    """Vom Arbeitgeber gestellte Mahlzeit, z. B. Catering am Set."""
    datum: date
    art: MahlzeitArt
    zuzahlung: Decimal = NULL


@dataclass(frozen=True)
class Fahrt:
    """km: bei AUSWAERTS alle gefahrenen Kilometer, bei ENTFERNUNG die einfache Strecke."""
    datum: date
    art: FahrtArt
    verkehrsmittel: Verkehrsmittel
    km: Decimal = NULL
    ticket: Decimal = NULL
    erstattung: Decimal = NULL
    ziel: str = ""


@dataclass(frozen=True)
class Reise:
    """Eine Abwesenheit: vom Verlassen der Wohnung bis zur Rückkehr.

    Arbeit an der ersten Tätigkeitsstätte ist keine Reise; dafür zählt nur die Fahrt.
    """
    abfahrt: datetime
    rueckkehr: datetime
    orte: tuple[str, ...]
    uebernachtung: bool = False
    mahlzeiten: tuple[Mahlzeit, ...] = ()
    erstattung_verpflegung: Decimal = NULL

    def __post_init__(self):
        if not self.orte:
            raise ValueError(f"Reise ohne Einsatzort ({self.abfahrt}).")
        if self.rueckkehr <= self.abfahrt:
            raise ValueError(f"Rückkehr liegt nicht nach der Abfahrt ({self.abfahrt}).")
        naechte = (self.rueckkehr.date() - self.abfahrt.date()).days
        if self.uebernachtung and naechte == 0:
            raise ValueError(f"Übernachtung angegeben, aber Rückkehr am selben Tag ({self.abfahrt}).")
        if not self.uebernachtung and naechte > 1:
            raise ValueError(f"Mehrtägige Reise ohne Übernachtung ({self.abfahrt}).")
        for m in self.mahlzeiten:
            if not self.abfahrt.date() <= m.datum <= self.rueckkehr.date():
                raise ValueError(f"Mahlzeit am {m.datum} liegt außerhalb der Reise.")

    @property
    def kalendertage(self) -> list[date]:
        anzahl = (self.rueckkehr.date() - self.abfahrt.date()).days + 1
        return [self.abfahrt.date() + timedelta(days=i) for i in range(anzahl)]

    @property
    def einsatztage(self) -> list[date]:
        """Eine Nachtschicht zählt als ein Einsatztag."""
        return self.kalendertage if self.uebernachtung else [self.abfahrt.date()]

    def dauer_am(self, tag: date) -> timedelta:
        beginn = max(self.abfahrt, datetime.combine(tag, time.min))
        ende = min(self.rueckkehr, datetime.combine(tag + timedelta(days=1), time.min))
        return max(ende - beginn, timedelta(0))


class Tagesart(StrEnum):
    EINTAEGIG = "über 8 Stunden"
    AN_ABREISE = "An-/Abreisetag"
    VOLL = "24 Stunden"


@dataclass
class Verpflegungstag:
    datum: date
    pauschale: Decimal
    kuerzung: Decimal = NULL
    erstattung: Decimal = NULL
    art: Tagesart = Tagesart.EINTAEGIG

    @property
    def betrag(self) -> Decimal:
        return self.pauschale - self.kuerzung - self.erstattung


@dataclass
class Jahresergebnis:
    jahr: int
    verpflegung: list[Verpflegungstag]
    fahrten: list[tuple[Fahrt, Decimal]]
    summe_verpflegung: Decimal
    summe_reisefahrten: Decimal
    summe_entfernung: Decimal
    hinweise: list[str] = field(default_factory=list)


def cent(betrag: Decimal) -> Decimal:
    return betrag.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# --- Dreimonatsfrist -----------------------------------------------------------

def drei_monate_spaeter(tag: date) -> date:
    monat = tag.month + 3
    jahr, monat = (tag.year + 1, monat - 12) if monat > 12 else (tag.year, monat)
    return date(jahr, monat, min(tag.day, calendar.monthrange(jahr, monat)[1]))


def tage_nach_dreimonatsfrist(einsatztage: list[date]) -> set[date]:
    """Einsatztage an EINEM Ort, für die keine Pauschale mehr zusteht (§ 9 Abs. 4a Satz 6, 7 EStG).

    Die Frist beginnt erst in einer Woche mit mindestens drei Einsatztagen (BMF Rz. 55) und
    nach mindestens vier Wochen Unterbrechung neu.
    """
    bloecke: list[list[date]] = []
    for tag in sorted(set(einsatztage)):
        if bloecke and (tag - bloecke[-1][-1]).days - 1 < UNTERBRECHUNG_TAGE:
            bloecke[-1].append(tag)
        else:
            bloecke.append([tag])

    abgelaufen: set[date] = set()
    for block in bloecke:
        wochen = defaultdict(list)
        for tag in block:
            wochen[tag.isocalendar()[:2]].append(tag)
        beginn = next((tage[0] for tage in wochen.values() if len(tage) >= 3), None)
        if beginn:
            grenze = drei_monate_spaeter(beginn)
            abgelaufen.update(t for t in block if t >= grenze)
    return abgelaufen


def _reisen_in_frist(reisen: list[Reise]) -> tuple[list[tuple[Reise, set[date]]], list[str]]:
    """Ordnet jeder Reise die Kalendertage ohne Anspruch zu."""
    je_ort = defaultdict(list)
    for r in reisen:
        for ort in r.orte:
            je_ort[ort].extend(r.einsatztage)
    abgelaufen = {ort: tage_nach_dreimonatsfrist(tage) for ort, tage in je_ort.items()}

    ergebnis, hinweise = [], []
    for r in reisen:
        gesperrt = set()
        for tag in r.einsatztage:
            betroffen = [ort for ort in r.orte if tag in abgelaufen[ort]]
            if not betroffen:
                continue
            if len(betroffen) == len(r.orte):
                # Eine Nachtschicht ohne Übernachtung entfällt ganz.
                gesperrt.update([tag] if r.uebernachtung else r.kalendertage)
                hinweise.append(f"{tag:%d.%m.%Y}: Dreimonatsfrist für {', '.join(betroffen)} "
                                "abgelaufen, keine Verpflegungspauschale.")
            else:
                hinweise.append(f"{tag:%d.%m.%Y}: Dreimonatsfrist für {', '.join(betroffen)} "
                                "abgelaufen, für andere Orte nicht. Bitte von Hand prüfen.")
        ergebnis.append((r, gesperrt))
    return ergebnis, hinweise


# --- Verpflegung ---------------------------------------------------------------

def _kuerzung(mahlzeiten: list[Mahlzeit], pauschale: Decimal, s: Saetze) -> Decimal:
    summe = NULL
    for m in mahlzeiten:
        anteil = s.kuerzung_fruehstueck if m.art == MahlzeitArt.FRUEHSTUECK else s.kuerzung_hauptmahlzeit
        summe += max(s.verpflegung_voll * anteil - m.zuzahlung, NULL)
    return min(cent(summe), pauschale)


def _ueberwiegender_tag(r: Reise) -> date:
    erster, zweiter = r.abfahrt.date(), r.rueckkehr.date()
    return zweiter if r.dauer_am(zweiter) > r.dauer_am(erster) else erster


def _eintaegig(gruppe: list[tuple[Reise, set[date]]], s: Saetze,
               nachts_zusammen: bool) -> dict[date, Verpflegungstag]:
    """Pauschalen für Reisen ohne Übernachtung nach einer der beiden zulässigen Methoden.

    nachts_zusammen=True:  eine Nachtschicht zählt als Ganzes für den Tag mit dem größeren Anteil.
    nachts_zusammen=False: gezählt werden die Stunden je Kalendertag.
    """
    stunden: dict[date, timedelta] = defaultdict(timedelta)
    mahlzeiten: dict[date, list[Mahlzeit]] = defaultdict(list)
    tage: set[date] = set()
    for r, gesperrt in gruppe:
        if gesperrt:
            continue
        if nachts_zusammen and len(r.kalendertage) == 2:
            tag = _ueberwiegender_tag(r)
            if r.rueckkehr - r.abfahrt > ACHT_STUNDEN:
                tage.add(tag)
            mahlzeiten[tag].extend(r.mahlzeiten)
        else:
            for tag in r.kalendertage:
                stunden[tag] += r.dauer_am(tag)
            for m in r.mahlzeiten:
                mahlzeiten[m.datum].append(m)
    tage.update(tag for tag, dauer in stunden.items() if dauer > ACHT_STUNDEN)
    teil = s.verpflegung_teil
    return {t: Verpflegungstag(t, teil, _kuerzung(mahlzeiten[t], teil, s)) for t in tage}


def _mehrtaegig(r: Reise, gesperrt: set[date], s: Saetze) -> dict[date, Verpflegungstag]:
    ergebnis = {}
    for tag in r.kalendertage:
        if tag in gesperrt:
            continue
        rand = tag in (r.abfahrt.date(), r.rueckkehr.date())
        pauschale = s.verpflegung_teil if rand else s.verpflegung_voll
        ergebnis[tag] = Verpflegungstag(
            tag, pauschale, _kuerzung([m for m in r.mahlzeiten if m.datum == tag], pauschale, s),
            art=Tagesart.AN_ABREISE if rand else Tagesart.VOLL)
    return ergebnis


def _gruppen(reisen: list[tuple[Reise, set[date]]]) -> list[list[tuple[Reise, set[date]]]]:
    """Fasst Reisen zusammen, die sich einen Kalendertag teilen; nur dort hängt die Wahl zusammen."""
    gruppen: list[list[tuple[Reise, set[date]]]] = []
    ende = None
    for r, gesperrt in reisen:
        if ende is not None and r.abfahrt.date() <= ende:
            gruppen[-1].append((r, gesperrt))
        else:
            gruppen.append([(r, gesperrt)])
        ende = r.rueckkehr.date()
    return gruppen


def _ergaenze(tage: dict[date, Verpflegungstag], neue: dict[date, Verpflegungstag]) -> None:
    """Je Kalendertag gibt es höchstens eine Pauschale, die höhere zählt."""
    for tag, v in neue.items():
        if tag not in tage or v.betrag > tage[tag].betrag:
            tage[tag] = v


def berechne_verpflegung(reisen: list[Reise], s: Saetze) -> tuple[list[Verpflegungstag], list[str]]:
    sortiert = sorted(reisen, key=lambda r: r.abfahrt)
    for a, b in zip(sortiert, sortiert[1:]):
        if b.abfahrt < a.rueckkehr:
            raise ValueError(f"Reisen überschneiden sich: {a.abfahrt} und {b.abfahrt}.")

    mit_frist, hinweise = _reisen_in_frist(sortiert)
    alle: list[Verpflegungstag] = []
    for gruppe in _gruppen(mit_frist):
        eintaegig = [x for x in gruppe if not x[0].uebernachtung]
        varianten = []
        for nachts_zusammen in (True, False):
            tage: dict[date, Verpflegungstag] = {}
            for r, gesperrt in gruppe:
                if r.uebernachtung:
                    _ergaenze(tage, _mehrtaegig(r, gesperrt, s))
            _ergaenze(tage, _eintaegig(eintaegig, s, nachts_zusammen))
            varianten.append(tage)
        beste = max(varianten, key=lambda tage: sum((v.betrag for v in tage.values()), NULL))

        rest = sum((r.erstattung_verpflegung for r, _ in gruppe), NULL)
        for tag in sorted(beste):
            v = beste[tag]
            v.erstattung = min(rest, v.betrag)
            rest -= v.erstattung
            alle.append(v)
    return alle, hinweise


# --- Fahrtkosten ---------------------------------------------------------------

def fahrtkosten(f: Fahrt, s: Saetze) -> Decimal:
    """Betrag einer Fahrt vor dem Jahreshöchstbetrag der Entfernungspauschale."""
    if f.art == FahrtArt.ENTFERNUNG:
        betrag = int(f.km) * s.entfernung_km  # nur volle Kilometer
    elif f.verkehrsmittel == Verkehrsmittel.PKW:
        betrag = f.km * s.reise_km_pkw
    elif f.verkehrsmittel == Verkehrsmittel.MOTORRAD:
        betrag = f.km * s.reise_km_motorrad
    elif f.verkehrsmittel == Verkehrsmittel.OEPNV:
        betrag = f.ticket
    else:
        betrag = NULL  # Firmenwagen und Mitfahrer haben auswärts keine eigenen Kosten
    return cent(max(betrag - f.erstattung, NULL))


def _entfernung_jahr(posten: list[tuple[Fahrt, Decimal]], s: Saetze) -> Decimal:
    auto = (Verkehrsmittel.PKW, Verkehrsmittel.FIRMENWAGEN)
    mit_auto = sum((b for f, b in posten if f.verkehrsmittel in auto), NULL)
    ohne_auto = sum((b for f, b in posten if f.verkehrsmittel not in auto), NULL)
    pauschal = mit_auto + min(ohne_auto, s.entfernung_hoechstbetrag)
    tickets = sum((max(f.ticket - f.erstattung, NULL) for f, _ in posten
                   if f.verkehrsmittel == Verkehrsmittel.OEPNV), NULL)
    return max(pauschal, tickets)  # höhere ÖPNV-Kosten zählen nach § 9 Abs. 2 Satz 2 EStG


def berechne_jahr(reisen: list[Reise], fahrten: list[Fahrt], jahr: int, s: Saetze) -> Jahresergebnis:
    """Jahressummen. Reisen aus dem Vorjahr mitgeben, damit die Dreimonatsfrist stimmt."""
    tage, hinweise = berechne_verpflegung(reisen, s)
    tage = [t for t in tage if t.datum.year == jahr]

    reisefahrten: list[tuple[Fahrt, Decimal]] = []
    entfernung: dict[date, tuple[Fahrt, Decimal]] = {}
    for f in sorted((f for f in fahrten if f.datum.year == jahr), key=lambda f: f.datum):
        eintrag = (f, fahrtkosten(f, s))
        if f.art == FahrtArt.AUSWAERTS:
            reisefahrten.append(eintrag)
        elif f.datum not in entfernung:
            entfernung[f.datum] = eintrag
        else:
            entfernung[f.datum] = max(entfernung[f.datum], eintrag, key=lambda e: e[1])
            hinweise.append(f"{f.datum:%d.%m.%Y}: Entfernungspauschale zählt nur einmal je Arbeitstag.")

    return Jahresergebnis(
        jahr=jahr,
        verpflegung=tage,
        fahrten=sorted(reisefahrten + list(entfernung.values()), key=lambda e: e[0].datum),
        summe_verpflegung=sum((t.betrag for t in tage), NULL),
        summe_reisefahrten=sum((b for _, b in reisefahrten), NULL),
        summe_entfernung=_entfernung_jahr(list(entfernung.values()), s),
        hinweise=hinweise,
    )
