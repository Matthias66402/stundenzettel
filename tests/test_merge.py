from datetime import date, datetime

import beispiele
from src.extract import Dispo, Einsatz, Stundenzettel
from src.merge import fuehre_zusammen
from src.tax import MahlzeitArt

KUNDEN = {nr: (name, adresse) for name, nr, adresse in beispiele.KUNDEN}


def finde_kunde(name, kd_nr):
    return KUNDEN.get(kd_nr)


def dispo(d, **kw):
    return Dispo(**({"produktion": beispiele.PRODUKTION, "textstelle": None}
                    | {k: v for k, v in d.items() if k != "sonderfall"} | kw))


def zettel(einsaetze):
    return Stundenzettel(firma=None, einsaetze=[Einsatz(adresse=None, textstelle=None, **e) for e in einsaetze])


def entwuerfe(*belege):
    liste, unklar = fuehre_zusammen(list(enumerate(belege, 1)), finde_kunde)
    assert unklar == []
    return {e.tag.day: e for e in liste}


def test_film():
    dispos = [dispo(d) for d in beispiele.DISPOS]
    # Derselbe Zettel zweimal (PDF und Scan) darf nichts verdoppeln.
    tage = entwuerfe(*dispos, zettel(beispiele.FILM), zettel(beispiele.FILM))
    assert list(tage) == [7, 8, 9, 10, 14]
    assert tage[7].hinweise == [] and tage[7].belege == [1, 5, 6]
    assert tage[7].mahlzeiten == [MahlzeitArt.FRUEHSTUECK, MahlzeitArt.MITTAG]
    assert tage[8].ende == datetime(2026, 9, 8, 20, 15)
    assert len(tage[8].hinweise) == 1 and "Dispo plante 07:00-18:00" in tage[8].hinweise[0]
    assert tage[9].orte == [beispiele.HILDESHEIM, beispiele.BRAUNSCHWEIG]
    assert (tage[10].beginn, tage[10].ende) == (datetime(2026, 9, 10, 16), datetime(2026, 9, 11, 3, 30))
    assert tage[14].orte == [] and "Adresse fehlt" in tage[14].hinweise[0]


def test_handwerk():
    tage = entwuerfe(zettel(beispiele.HANDWERK))
    assert list(tage) == [5, 6, 8]  # Urlaub und Krankheit fallen weg
    assert tage[5].orte == [beispiele.HAMBURG, beispiele.HILDESHEIM]
    assert (tage[5].beginn.hour, tage[5].ende.hour) == (7, 16)
    assert tage[8].hinweise == ["Adresse fehlt für Bäckerei Sommer (K-103)."]


def test_dispo_ohne_stundenzettel():
    tag = entwuerfe(dispo(beispiele.DISPOS[0]))[7]
    assert tag.beginn == datetime(2026, 9, 7, 7)
    assert tag.hinweise == ["Kein Stundenzettel: Es gelten die geplanten Zeiten der Dispo."]


def test_widersprueche_werden_gemeldet():
    krank = zettel([beispiele.einsatz("2026-09-07", art="krank")])
    assert "krank" in entwuerfe(dispo(beispiele.DISPOS[0]), krank)[7].hinweise[0]
    zweite = dispo(beispiele.DISPOS[0], adressen=[beispiele.BREMEN])
    assert any("Mehrere" in h for h in entwuerfe(dispo(beispiele.DISPOS[0]), zweite)[7].hinweise)


def test_anderer_kunde_behaelt_seine_adresse():
    zusatz = beispiele.einsatz("2026-09-07", "19:00", "20:00", 0, "Praxis Morgenstern", "K-102")
    tag = entwuerfe(dispo(beispiele.DISPOS[0]), zettel([beispiele.FILM[0], zusatz]))[7]
    assert tag.orte == [beispiele.BRAUNSCHWEIG, beispiele.HILDESHEIM]


def test_ungueltiges_datum_geht_nicht_verloren():
    liste, unklar = fuehre_zusammen([(3, dispo(beispiele.DISPOS[0], datum="2026-02-30")),
                                     (4, dispo(beispiele.DISPOS[1]))], finde_kunde)
    assert [e.tag for e in liste] == [date(2026, 9, 8)]
    assert len(unklar) == 1 and "Beleg 3" in unklar[0]


def test_kundennummer_passt_nicht_zum_namen():
    falsch = zettel([beispiele.einsatz("2026-10-08", "08:00", "14:00", kunde="Bäckerei Sommer", kd_nr="K-101")])
    tag = entwuerfe(falsch)[8]
    assert tag.orte == [beispiele.HAMBURG]
    assert len(tag.hinweise) == 1 and "K-101 gehört in der Kundenliste zu Hausverwaltung Linde" in tag.hinweise[0]
