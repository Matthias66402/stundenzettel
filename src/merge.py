"""Führt Dispos und Stundenzettel je Arbeitstag zu einem Entwurf zusammen, den der Mensch prüft."""
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from pydantic import BaseModel

from src.extract import Dispo, Einsatz, Stundenzettel
from src.tax import MahlzeitArt

# (Kunde, Kundennummer) -> (Name in der Kundenliste, Adresse)
KundenSuche = Callable[[str | None, str | None], tuple[str, str] | None]


@dataclass
class Tagesentwurf:
    tag: date
    beginn: datetime | None = None
    ende: datetime | None = None
    orte: list[str] = field(default_factory=list)           # in Fahrtreihenfolge
    mahlzeiten: list[MahlzeitArt] = field(default_factory=list)
    auftraege: list[str] = field(default_factory=list)      # Kunden bzw. Produktion
    hinweise: list[str] = field(default_factory=list)
    belege: list[int] = field(default_factory=list)


def _datum(wert: str | None) -> date | None:
    try:
        return date.fromisoformat(wert) if wert else None
    except ValueError:
        return None


def _zeitraum(tag: date, beginn: str | None, ende: str | None) -> tuple[datetime, datetime] | None:
    try:
        von, bis = (datetime.combine(tag, time.fromisoformat(w)) for w in (beginn or "", ende or ""))
    except ValueError:
        return None
    return von, bis if bis > von else bis + timedelta(days=1)  # Nachtschicht


def _anhaengen(orte: list[str], neue: list[str]) -> None:
    for ort in neue:
        ort = " ".join(ort.split())
        if ort and (not orte or orte[-1] != ort):
            orte.append(ort)


def _gleich(a: str | None, b: str | None) -> bool:
    return bool(a and b) and a.strip().casefold() == b.strip().casefold()


def _entwurf(tag: date, dispos: list[tuple[int, Dispo]], einsaetze: list[tuple[int, Einsatz]],
             finde_kunde: KundenSuche) -> Tagesentwurf | None:
    e = Tagesentwurf(tag, belege=sorted({i for i, _ in dispos + einsaetze}))

    # Dieselbe Zeile kann doppelt vorliegen, etwa als PDF und als Scan.
    arbeit = {(x.beginn, x.ende, (x.kunde or "").casefold()): x for _, x in einsaetze if x.art == "arbeit"}
    frei = sorted({x.art for _, x in einsaetze if x.art != "arbeit"})
    if frei and not arbeit:
        if not dispos:
            return None
        e.hinweise.append(f"Stundenzettel meldet {', '.join(frei)}, es gibt aber eine Dispo.")

    zeiten = []
    for x in arbeit.values():
        if zeitraum := _zeitraum(tag, x.beginn, x.ende):
            zeiten.append((zeitraum, x))
        else:
            e.hinweise.append(f"Uhrzeit fehlt bei {x.kunde or 'einem Einsatz'}.")
    zeiten.sort(key=lambda z: z[0])
    for (a, _), (b, _) in zip(zeiten, zeiten[1:]):
        if b[0] < a[1]:
            e.hinweise.append("Einsätze im Stundenzettel überschneiden sich.")
            break

    geplant = [z for _, d in dispos if (z := _zeitraum(tag, d.beginn, d.ende))]
    grundlage = [z for z, _ in zeiten] or geplant
    if grundlage:
        e.beginn, e.ende = min(z[0] for z in grundlage), max(z[1] for z in grundlage)
    else:
        e.hinweise.append("Keine Arbeitszeit gefunden.")
    if dispos and not arbeit and not frei:
        e.hinweise.append("Kein Stundenzettel: Es gelten die geplanten Zeiten der Dispo.")
    if zeiten and geplant:
        plan = min(z[0] for z in geplant), max(z[1] for z in geplant)
        if plan != (e.beginn, e.ende):
            e.hinweise.append(f"Dispo plante {plan[0]:%H:%M}-{plan[1]:%H:%M}, Stundenzettel sagt "
                              f"{e.beginn:%H:%M}-{e.ende:%H:%M}. Es gilt der Stundenzettel.")

    dispo_orte: list[str] = []
    versionen = {(tuple(d.adressen), d.produktion): d for _, d in dispos}
    if len(versionen) > 1:
        e.hinweise.append("Mehrere unterschiedliche Dispos für diesen Tag. Bitte Orte prüfen.")
    for d in versionen.values():
        _anhaengen(dispo_orte, d.adressen)

    dispo_benutzt = False
    for _, x in zeiten:
        treffer = None if x.adresse else finde_kunde(x.kunde, x.kd_nr)
        eigene = x.adresse or (treffer[1] if treffer else None)
        if dispo_orte and (not eigene or any(_gleich(x.kunde, d.produktion) for d in versionen.values())):
            if not dispo_benutzt:
                _anhaengen(e.orte, dispo_orte)
            dispo_benutzt = True
        elif eigene:
            _anhaengen(e.orte, [eigene])
            if treffer and x.kunde and not _gleich(x.kunde, treffer[0]):
                hinweis = (f"Kundennummer {x.kd_nr} gehört in der Kundenliste zu {treffer[0]}, im Stundenzettel "
                           f"steht {x.kunde}. Bitte Adresse prüfen.")
                if hinweis not in e.hinweise:
                    e.hinweise.append(hinweis)
        else:
            e.hinweise.append(f"Adresse fehlt für {x.kunde or 'einen Einsatz'}"
                              f"{f' ({x.kd_nr})' if x.kd_nr else ''}.")
    if dispo_orte and not dispo_benutzt:
        _anhaengen(e.orte, dispo_orte)
        if zeiten:
            e.hinweise.append("Die Dispo passt zu keinem Einsatz im Stundenzettel. Bitte Orte prüfen.")
    if not e.orte and not any("Adresse fehlt" in h for h in e.hinweise):
        e.hinweise.append("Kein Einsatzort gefunden.")

    gestellt = {m for _, d in dispos for m in d.mahlzeiten}
    e.mahlzeiten = [m for m in MahlzeitArt if m.value in gestellt]
    namen = [d.produktion for _, d in dispos] + [x.kunde for x in arbeit.values()]
    e.auftraege = list(dict.fromkeys(n for n in namen if n))
    return e


def fuehre_zusammen(belege: list[tuple[int, BaseModel]],
                    finde_kunde: KundenSuche) -> tuple[list[Tagesentwurf], list[str]]:
    """belege: (Beleg-ID, Dispo oder Stundenzettel). Rückgabe: Entwürfe je Tag, nicht zuordenbare Einträge."""
    dispos, einsaetze, unklar = defaultdict(list), defaultdict(list), []
    for beleg_id, daten in belege:
        if isinstance(daten, Stundenzettel):
            eintraege, ziel = daten.einsaetze, einsaetze
        else:
            eintraege, ziel = [daten], dispos
        for x in eintraege:
            if tag := _datum(x.datum):
                ziel[tag].append((beleg_id, x))
            else:
                unklar.append(f"Beleg {beleg_id}: Eintrag ohne gültiges Datum ({x.textstelle or 'ohne Textstelle'}).")
    entwuerfe = [_entwurf(t, dispos[t], einsaetze[t], finde_kunde) for t in sorted({*dispos, *einsaetze})]
    return [e for e in entwuerfe if e], unklar
