"""Die mit "BMF" markierten Fälle stammen aus dem BMF-Schreiben vom 25.11.2020."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest

from src.config import lade_saetze
from src.tax import (Fahrt, FahrtArt, Mahlzeit, MahlzeitArt, Reise, Verkehrsmittel, berechne_jahr,
                     berechne_verpflegung, fahrtkosten, tage_nach_dreimonatsfrist)

S = lade_saetze(2026)
F, M, A = MahlzeitArt.FRUEHSTUECK, MahlzeitArt.MITTAG, MahlzeitArt.ABEND


def zeit(text):
    return datetime.strptime(f"2026-{text}", "%Y-%m-%d %H:%M")


def reise(ab, an, **kw):
    kw.setdefault("orte", (ab,))  # verschiedene Orte, damit die Dreimonatsfrist nicht stört
    return Reise(zeit(ab), zeit(an), **kw)


def betraege(*reisen):
    return {f"{t.datum:%m-%d}": t.betrag for t in berechne_verpflegung(list(reisen), S)[0]}


# --- Verpflegung ---

@pytest.mark.parametrize("ende, erwartet", [("16:00", {}), ("16:01", {"05-04": D(14)})])
def test_mehr_als_acht_stunden(ende, erwartet):
    assert betraege(reise("05-04 08:00", f"05-04 {ende}")) == erwartet


def test_mehrere_abwesenheiten_am_tag_werden_addiert():  # BMF Beispiel 29
    assert betraege(reise("05-04 08:00", "05-04 12:30"), reise("05-04 14:30", "05-04 19:00")) == {"05-04": D(14)}


def test_nachtschicht_zaehlt_fuer_den_ueberwiegenden_tag():  # BMF Beispiele 30 und 32
    assert betraege(reise("05-04 19:30", "05-05 06:00")) == {"05-05": D(14)}
    assert betraege(reise("05-04 17:00", "05-05 01:30")) == {"05-04": D(14)}


def schichten(*stunden):
    """Nachtschichten ab Montag, 04.05.: (Stunden vor, Stunden nach Mitternacht)."""
    reisen = []
    for i, (vor, nach) in enumerate(stunden):
        mitternacht = datetime(2026, 5, 5) + timedelta(days=i)
        reisen.append(Reise(mitternacht - timedelta(hours=vor), mitternacht + timedelta(hours=nach), (f"Ort {i}",)))
    return reisen


def test_guenstigere_methode():  # BMF Beispiel 30, Abwandlungen 1 und 2
    assert sum(betraege(*schichten((5, 4), (5, 4), (5, 4), (4.5, 5), (5, 4))).values()) == 4 * 14
    assert betraege(*schichten((5, 4), (5, 4), (5, 4), (4.5, 4), (4, 5))) == {
        t: D(14) for t in ("05-04", "05-05", "05-06", "05-07", "05-09")}


def test_stunden_je_kalendertag_koennen_guenstiger_sein():
    # Als Ganzes zählt keine der Schichten (je 8 Stunden), am 05.05. fallen aber 9 Stunden an.
    assert betraege(*schichten((4, 4), (5, 3))) == {"05-05": D(14)}


def test_nur_eine_pauschale_je_tag():  # BMF Beispiel 31
    assert betraege(reise("05-05 17:00", "05-06 07:30"), reise("05-06 14:00", "05-06 23:30")) == {"05-06": D(14)}


def test_mehrtaegige_reise():
    assert betraege(reise("05-04 20:00", "05-06 07:00", uebernachtung=True)) == {
        "05-04": D(14), "05-05": D(28), "05-06": D(14)}


def test_gestellte_mahlzeiten():
    tag = date(2026, 5, 4)

    def mit(*mahlzeiten):
        return betraege(reise("05-04 06:00", "05-04 19:00", mahlzeiten=mahlzeiten))["05-04"]

    assert mit(Mahlzeit(tag, F)) == D("8.40")
    assert mit(Mahlzeit(tag, M)) == D("2.80")
    assert mit(Mahlzeit(tag, F), Mahlzeit(tag, M)) == 0  # nie negativ
    assert mit(Mahlzeit(tag, M, zuzahlung=D("5"))) == D("7.80")


def test_mahlzeit_nach_mitternacht_kuerzt_den_pauschaltag():
    # Nach Kalendertagen gezählt fiele die Mahlzeit auf den 05.05. und würde nichts kürzen; deshalb
    # liegen hier beide Tage unter 8 Stunden, sodass nur die Zählung als Ganzes greift.
    assert betraege(reise("05-04 17:00", "05-05 03:00", mahlzeiten=(Mahlzeit(date(2026, 5, 5), A),))) == {
        "05-04": D("2.80")}


def test_erstattung_wird_abgezogen():
    assert sum(betraege(reise("05-04 08:00", "05-06 18:00", uebernachtung=True,
                              erstattung_verpflegung=D(20))).values()) == 36
    assert betraege(reise("05-04 06:00", "05-04 19:00", erstattung_verpflegung=D(50))) == {"05-04": 0}


@pytest.mark.parametrize("ab, an, kw", [
    ("05-04 08:00", "05-04 07:00", {}),
    ("05-04 08:00", "05-06 07:00", {}),
    ("05-04 08:00", "05-04 18:00", {"uebernachtung": True}),
    ("05-04 08:00", "05-04 18:00", {"orte": ()}),
    ("05-04 08:00", "05-04 18:00", {"mahlzeiten": (Mahlzeit(date(2026, 5, 5), M),)}),
])
def test_unplausible_reise(ab, an, kw):
    with pytest.raises(ValueError):
        reise(ab, an, **kw)


def test_ueberschneidung():
    with pytest.raises(ValueError, match="überschneiden"):
        betraege(reise("05-04 08:00", "05-04 18:00"), reise("05-04 17:00", "05-04 20:00"))


# --- Dreimonatsfrist ---

def werktage(von, bis, wochentage=range(5)):
    tage = [von + timedelta(days=i) for i in range((bis - von).days + 1)]
    return [t for t in tage if t.weekday() in wochentage]


def test_dreimonatsfrist():  # BMF Beispiel 39
    assert min(tage_nach_dreimonatsfrist(werktage(date(2026, 4, 1), date(2026, 8, 31)))) == date(2026, 7, 1)
    assert not tage_nach_dreimonatsfrist(werktage(date(2026, 4, 1), date(2026, 8, 31), [0, 1]))


@pytest.mark.parametrize("pause, neu", [(27, False), (28, True)])
def test_neubeginn_nach_vier_wochen(pause, neu):
    tage = werktage(date(2026, 1, 5), date(2026, 3, 31), range(7))
    danach = date(2026, 3, 31) + timedelta(days=pause + 1)
    assert (danach not in tage_nach_dreimonatsfrist(tage + [danach])) == neu


def test_frist_wirkt_auf_verpflegung():
    reisen = [Reise(datetime(t.year, t.month, t.day, 7), datetime(t.year, t.month, t.day, 18), ("Studio",))
              for t in werktage(date(2026, 4, 1), date(2026, 7, 3))]
    tage, hinweise = berechne_verpflegung(reisen, S)
    assert max(t.datum for t in tage) == date(2026, 6, 30)
    assert len(hinweise) == 3


# --- Fahrtkosten ---

def fahrt(art, mittel, km="0", tag=date(2026, 5, 4), **kw):
    return Fahrt(tag, art, mittel, D(km), **{k: D(v) for k, v in kw.items()})


@pytest.mark.parametrize("f, erwartet", [
    (fahrt(FahrtArt.AUSWAERTS, Verkehrsmittel.PKW, "130.5"), "39.15"),
    (fahrt(FahrtArt.AUSWAERTS, Verkehrsmittel.MOTORRAD, "100"), "20"),
    (fahrt(FahrtArt.AUSWAERTS, Verkehrsmittel.FIRMENWAGEN, "100"), "0"),
    (fahrt(FahrtArt.AUSWAERTS, Verkehrsmittel.OEPNV, ticket="24.90"), "24.90"),
    (fahrt(FahrtArt.AUSWAERTS, Verkehrsmittel.PKW, "100", erstattung="50"), "0"),
    (fahrt(FahrtArt.ENTFERNUNG, Verkehrsmittel.PKW, "20.9"), "7.60"),
])
def test_fahrtkosten(f, erwartet):
    assert fahrtkosten(f, S) == D(erwartet)


def test_entfernungspauschale_einmal_je_tag():
    f = fahrt(FahrtArt.ENTFERNUNG, Verkehrsmittel.PKW, "10")
    e = berechne_jahr([], [f, f], 2026, S)
    assert e.summe_entfernung == D("3.80")
    assert len(e.hinweise) == 1


@pytest.mark.parametrize("mittel, summe", [(Verkehrsmittel.MITFAHRER, "4500"), (Verkehrsmittel.PKW, "7600")])
def test_hoechstbetrag_nur_ohne_auto(mittel, summe):
    fahrten = [fahrt(FahrtArt.ENTFERNUNG, mittel, "100", date(2026, 1, 1) + timedelta(days=i)) for i in range(200)]
    assert berechne_jahr([], fahrten, 2026, S).summe_entfernung == D(summe)


def test_jahreswechsel():
    silvester = Reise(datetime(2025, 12, 30, 8), datetime(2026, 1, 2, 18), ("Studio",), uebernachtung=True)
    fahrten = [fahrt(FahrtArt.AUSWAERTS, Verkehrsmittel.PKW, "100", t) for t in (date(2025, 12, 30), date(2026, 1, 2))]
    e = berechne_jahr([silvester], fahrten, 2026, S)
    assert (e.summe_verpflegung, e.summe_reisefahrten) == (28 + 14, 30)


def test_unbekanntes_jahr():
    with pytest.raises(ValueError, match="2031"):
        lade_saetze(2031)
