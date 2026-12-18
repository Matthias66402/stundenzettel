from datetime import date, datetime
from decimal import Decimal as D

import pytest

from src import db
from src.extract import Stundenzettel
from src.tax import Fahrt, FahrtArt, Mahlzeit, MahlzeitArt, Reise, Verkehrsmittel

TAG = date(2026, 9, 7)
REISE = Reise(datetime(2026, 9, 7, 6, 15), datetime(2026, 9, 7, 19), ("Studio", "Außenmotiv"),
              mahlzeiten=(Mahlzeit(TAG, MahlzeitArt.MITTAG, D("2.50")),), erstattung_verpflegung=D("3.10"))
FAHRT = Fahrt(TAG, FahrtArt.AUSWAERTS, Verkehrsmittel.PKW, D("130.4"), erstattung=D("5"), ziel="Studio")


@pytest.fixture
def con(tmp_path):
    verbindung = db.verbinde(tmp_path / "unterordner" / "test.sqlite3")
    yield verbindung
    verbindung.close()


def test_beleg_speichern_und_entfernen(con, tmp_path):
    daten = Stundenzettel(firma="F", einsaetze=[])
    beleg_id = db.speichere_beleg(con, tmp_path, "../Zettel.PDF", b"Inhalt", "stundenzettel", daten, ["a", "b"])
    assert db.beleg_vorhanden(con, b"Inhalt") and not db.beleg_vorhanden(con, b"anders")
    assert db.lade_auslesen(con) == [(beleg_id, daten)]
    zeile = db.lade_belege(con)[0]
    assert (zeile["name"], zeile["hinweise"]) == ("Zettel.PDF", "a\nb")
    assert (tmp_path / zeile["datei"]).read_bytes() == b"Inhalt"
    db.loesche_beleg(con, tmp_path, beleg_id)
    assert db.lade_belege(con) == [] and not (tmp_path / zeile["datei"]).exists()


def test_tag_wird_unveraendert_geladen_und_ersetzt(con):
    db.speichere_tag(con, TAG, REISE, [FAHRT])
    assert db.lade_tage(con) == {TAG: db.Arbeitstag(REISE, [FAHRT])}
    db.speichere_tag(con, TAG, None, [FAHRT])
    assert db.lade_tage(con) == {TAG: db.Arbeitstag(None, [FAHRT])}
    db.verwirf_tag(con, TAG)
    assert db.lade_tage(con) == {TAG: db.Arbeitstag(verworfen=True)}
    db.oeffne_tag(con, TAG)
    assert db.lade_tage(con) == {}


def test_adresse_ueber_nummer_oder_name(con):
    db.speichere_kunden(con, [("Praxis  Morgenstern ", "K-102", "Markt 1, 31134 Hildesheim"), ("", None, "")])
    assert db.finde_kunde(con, "Schreibfehler", "K-102") == ("Praxis Morgenstern", "Markt 1, 31134 Hildesheim")
    assert db.finde_kunde(con, "praxis morgenstern") == ("Praxis Morgenstern", "Markt 1, 31134 Hildesheim")
    assert db.finde_kunde(con, "Bäckerei Sommer", "K-103") is None


@pytest.mark.parametrize("neu", [
    [("A", "1", "x"), ("B", "1", "y")], [("A", "1", "x"), ("a", "2", "y")], [("A", "1", "")]])
def test_fehlerhafte_kundenliste_aendert_nichts(con, neu):
    db.speichere_kunden(con, [("Alt", None, "Weg 1")])
    with pytest.raises(ValueError):
        db.speichere_kunden(con, neu)
    assert db.lade_kunden(con) == [{"name": "Alt", "kd_nr": None, "adresse": "Weg 1"}]


def test_kunden_csv():
    assert db.lies_kunden_csv("\ufeffname;kd_nr;adresse\nA;1;Weg 1, 12345 Ort\n".encode()) == [
        ("A", "1", "Weg 1, 12345 Ort")]
    with pytest.raises(ValueError, match="Spalten"):
        db.lies_kunden_csv(b"foo,bar\n1,2\n")
