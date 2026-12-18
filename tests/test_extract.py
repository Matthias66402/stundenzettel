"""Läuft ohne Netz: Ein Ersatz-Client zeichnet auf, was an OpenAI gesendet würde."""
import json
from types import SimpleNamespace

import pytest

import beispiele
from messen import vergleiche
from src.extract import Dispo, Stundenzettel, lies_aus, pruefe
from src.privacy import Seite, Versand, bereite_vor


class ErsatzClient:
    def __init__(self, daten):
        self.daten, self.gesendet = daten, []
        self.responses = SimpleNamespace(parse=self.parse)

    def parse(self, **kw):
        self.gesendet.append(kw)
        return SimpleNamespace(output_parsed=self.daten, usage=SimpleNamespace(total_tokens=1))


def dispo(**kw):
    return Dispo(**{"datum": "2026-09-07", "produktion": "X", "adressen": ["Markt 1, 31134 Hildesheim"],
                    "beginn": "07:00", "ende": "18:00", "mahlzeiten": [], "textstelle": None} | kw)


def zettel(**kw):
    einsatz = {"datum": "2026-09-07", "art": "arbeit", "kunde": None, "kd_nr": None, "auftrags_nr": None,
               "adresse": None, "beginn": "07:00", "ende": "18:00", "pause_min": 0, "taetigkeit": None,
               "textstelle": None}
    return Stundenzettel(firma=None, einsaetze=[einsatz | kw])


TEXT = Versand([Seite(1, text="Motiv: Markt 1,  31134 Hildesheim")])


def test_kein_name_und_keine_kontaktdaten_im_versand(tmp_path):
    soll = beispiele.main(tmp_path)
    geheim = [wert for _, *kontakt in beispiele.CREW for wert in kontakt]
    client = ErsatzClient(dispo())
    textbelege = [s for s in soll if s["datei"].endswith(".pdf")]
    for s in textbelege:
        lies_aus(bereite_vor(tmp_path / s["datei"], beispiele.NAME), s["typ"], client, "test")
    assert len(client.gesendet) == len(textbelege) == 6
    for anfrage in client.gesendet:
        assert anfrage["store"] is False
        gesendet = json.dumps(anfrage["input"], ensure_ascii=False) + anfrage["instructions"]
        assert [g for g in geheim if g in gesendet] == []


def test_bild_wird_ohne_freigabe_nicht_gesendet():
    client, versand = ErsatzClient(dispo()), Versand([Seite(1, bild=b"x")])
    with pytest.raises(PermissionError):
        lies_aus(versand, "dispo", client, "test")
    assert client.gesendet == []
    versand.freigegeben = True
    lies_aus(versand, "dispo", client, "test")
    assert len(client.gesendet) == 1


def test_leerer_beleg_wird_nicht_gesendet():
    with pytest.raises(ValueError):
        lies_aus(Versand([]), "dispo", ErsatzClient(dispo()), "test")


def test_plausible_angaben_ohne_hinweis():
    assert pruefe(dispo(), TEXT) == []
    assert pruefe(zettel(beginn="16:00", ende="03:30"), TEXT) == []  # Nachtschicht
    assert pruefe(zettel(art="urlaub", beginn=None, ende=None), TEXT) == []


@pytest.mark.parametrize("daten, teil", [
    (dispo(datum="2026-02-30"), "Datum"),
    (dispo(beginn="25:00"), "Beginn"),
    (dispo(adressen=[]), "Keine Adresse"),
    (dispo(adressen=["Erfundene Straße 5, 12345 Nirgendwo"]), "steht so nicht"),
    (zettel(ende=None), "Ende"),
    (zettel(ende="07:00"), "gleich"),
    (Stundenzettel(firma=None, einsaetze=[]), "Keine Einsätze"),
])
def test_unplausible_angaben(daten, teil):
    hinweise = pruefe(daten, TEXT)
    assert len(hinweise) == 1 and teil in hinweise[0]


def test_deutsche_formate_werden_umgewandelt():
    e = zettel(datum="7.9.2026", beginn="7.30 Uhr", ende="18:00").einsaetze[0]
    assert (e.datum, e.beginn, e.ende) == ("2026-09-07", "07:30", "18:00")


def test_vergleich_zaehlt_falsche_und_fehlende_zeilen():
    soll = {"typ": "stundenzettel", "firma": "F", "einsaetze": beispiele.FILM}
    assert vergleiche(soll, {"firma": "F", "einsaetze": beispiele.FILM}) == (46, [])
    geaendert = [beispiele.FILM[0] | {"ende": "17:00"}, *beispiele.FILM[1:4]]
    geprueft, fehler = vergleiche(soll, {"firma": "F", "einsaetze": geaendert})
    assert (geprueft, len(fehler)) == (46, 10)
