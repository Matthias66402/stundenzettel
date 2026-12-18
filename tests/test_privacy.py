import io

import pytest
from PIL import Image

import beispiele
from src.privacy import bereinige_text, bereite_vor, schwaerze

NAME = beispiele.NAME


@pytest.fixture(scope="module")
def ordner(tmp_path_factory):
    ziel = tmp_path_factory.mktemp("beispiele")
    beispiele.main(ziel)
    return ziel


@pytest.mark.parametrize("nummer", [
    "0171 3920011", "0171/3920011", "0171-39 200 11", "+49 171 3920011", "+49 (0)171 3920011",
    "(030) 23125011", "030.23125011", "01713920011"])
def test_telefonnummern(nummer):
    text, _ = bereinige_text(f"Set, 38100 Braunschweig, Tel. {nummer}", NAME)
    assert text == "Set, 38100 Braunschweig, Tel. [TELEFON]"


@pytest.mark.parametrize("zeile", [
    "07.09.2026  07:00  18:00  45", "07.09.2026 07.00 - 18.00", "0700-1800 Aufbau", "01067 Dresden",
    "Auftrag 0012", "05.10.2026  0  A-2201", "Motiv 1: Markt 1, 31134 Hildesheim"])
def test_nutzdaten_bleiben(zeile):
    assert bereinige_text(zeile, NAME) == (zeile, [])


def test_kontaktzeile_verschwindet_mit_dem_namen():
    text, protokoll = bereinige_text("Regie  Alex Muster  0171 3920011\nBeginn 07:00", NAME)
    assert text == "Beginn 07:00"
    assert protokoll == ["1 Kontaktzeilen gelöscht"]


@pytest.mark.parametrize("form", ["Kim Beispiel", "KIM  BEISPIEL", "Beispiel, Kim", "Beispiel Kim"])
def test_eigener_name(form):
    assert bereinige_text(f"Name: {form} Firma: Elektro Beispiel", NAME)[0] == "Name: [PERSON] Firma: Elektro Beispiel"


def test_leerer_name_ersetzt_nichts():
    assert bereinige_text("Beginn 07:00", "") == ("Beginn 07:00", [])


def test_dispo_ohne_crewliste(ordner):
    versand = bereite_vor(ordner / "dispo_2026-09-07.pdf", NAME)
    assert [s.nr for s in versand.seiten] == [1]
    assert versand.entfernt == ["Seite 2: Crewliste weggelassen"]
    assert beispiele.BRAUNSCHWEIG in versand.text
    assert not versand.braucht_freigabe


def test_leere_zelle_bleibt_erkennbar(ordner):
    zeilen = bereite_vor(ordner / "stundenzettel_film.pdf", NAME).text.splitlines()
    kopf = next(z for z in zeilen if z.startswith("Datum "))
    erste = next(z for z in zeilen if z.startswith("07.09.2026"))
    assert abs(kopf.index("Auftrags-Nr.") - erste.index("NL-26")) <= 1


def test_bild_ohne_metadaten_und_nur_mit_freigabe(tmp_path):
    exif = Image.Exif()
    exif[0x010E] = "geheim"
    Image.new("RGB", (4000, 1000), "white").save(tmp_path / "foto.jpg", exif=exif)
    versand = bereite_vor(tmp_path / "foto.jpg", NAME)
    assert versand.braucht_freigabe
    bild = Image.open(io.BytesIO(versand.seiten[0].bild))
    assert bild.size == (2048, 512) and not bild.getexif()


def test_schwaerzen():
    puffer = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(puffer, "JPEG")
    bild = Image.open(io.BytesIO(schwaerze(puffer.getvalue(), [(0, 0, 99, 99)])))
    assert max(bild.getpixel((40, 50))) < 10 and min(bild.getpixel((160, 50))) > 245


def test_unbekannter_dateityp(tmp_path):
    with pytest.raises(ValueError, match="docx"):
        bereite_vor(tmp_path / "zettel.docx", NAME)
