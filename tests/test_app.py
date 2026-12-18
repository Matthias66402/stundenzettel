"""Bedient die Oberfläche mit den erfundenen Belegen eines Monats, ohne Netz."""
import io
from contextlib import closing
from datetime import date
from decimal import Decimal as D

import pytest
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

import beispiele
from src import config, db, extract
from src.export import erzeuge_excel
from src.extract import PROFILE, Auslese
from src.route import SCHNELL
from src.tax import Fahrt, FahrtArt, Verkehrsmittel, berechne_jahr

WOHNUNG = "Trammplatz 2, 30159 Hannover"


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PFAD", tmp_path / "t.sqlite3")
    monkeypatch.setattr(config, "BELEGE", tmp_path / "belege")
    monkeypatch.setattr(config, "CONFIG_PFAD", tmp_path / "config.yaml")
    return tmp_path


@pytest.fixture
def con(umgebung):
    """Datenbank mit allen Dispos, dem Film-Stundenzettel und bekannten Strecken (je 60 km, 45 Minuten)."""
    config.speichere_config(beispiele.NAME, WOHNUNG, "pkw")
    verbindung = db.verbinde(config.DB_PFAD)
    ordner = umgebung / "beispiele"
    for s in beispiele.main(ordner):
        if "handwerk" in s["datei"]:
            continue
        roh = dict(s)
        if s["typ"] == "stundenzettel":
            roh["einsaetze"] = [e | {"adresse": None, "textstelle": None} for e in s["einsaetze"]]
        daten = PROFILE[s["typ"]].schema.model_validate(roh | {"textstelle": None})
        db.speichere_beleg(verbindung, config.BELEGE, s["datei"], (ordner / s["datei"]).read_bytes(), s["typ"],
                           daten, [])
    alle = [WOHNUNG, beispiele.BRAUNSCHWEIG, beispiele.HILDESHEIM, beispiele.BREMEN]
    with verbindung:
        verbindung.executemany("INSERT INTO strecken_cache VALUES (?, ?, ?, 60000, 2700)",
                               [(a, b, SCHNELL) for a in alle for b in alle if a != b])
    yield verbindung
    verbindung.close()


def starte(seite=None):
    app = AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=30).run()
    if seite:
        app.sidebar.radio(key="seite").set_value(seite).run()
    assert not app.exception
    return app


def klicke(app, text):
    next(b for b in app.button if b.label == text).click().run()
    assert not app.exception
    return app


def lade_hoch(app, pfad, mime):
    app.file_uploader[0].upload(pfad.name, pfad.read_bytes(), mime).run()
    assert not app.exception


def test_einrichtung(umgebung):
    app = starte()
    app.text_input[0].set_value("Kim Beispiel")
    app.text_input[1].set_value(WOHNUNG)
    klicke(app, "Speichern")
    assert config.lade_config() == {"name": "Kim Beispiel", "wohnadresse": WOHNUNG, "verkehrsmittel": "pkw"}


@pytest.mark.parametrize("seite", ["Belege", "Tage prüfen", "Kunden", "Export", "Einstellungen"])
def test_alle_seiten_auch_ohne_daten(umgebung, seite):
    config.speichere_config("Kim Beispiel", WOHNUNG, "pkw")
    starte(seite)


def test_kompletter_monat(con):
    app = starte("Tage prüfen")
    for _ in range(4):  # springt nach jedem Bestätigen zum nächsten offenen Tag
        klicke(app, "Tag bestätigen")
    tage = db.lade_tage(con)
    assert [t.day for t in tage] == [7, 8, 9, 10]
    erster = tage[date(2026, 9, 7)]
    assert (f"{erster.reise.abfahrt:%H:%M}", f"{erster.reise.rueckkehr:%H:%M}") == ("06:15", "18:45")

    # Der 14.09. hat keine Adresse und lässt sich so nicht bestätigen.
    klicke(app, "Tag bestätigen")
    assert any("Einsatzort" in e.value for e in app.error)
    assert len(db.lade_tage(con)) == 4

    # Von Hand: 120 + 120 + 180 + 120 km zu 0,30 € = 162 €.
    # Diäten: zweimal Frühstück und Mittag (0 €), Mittag (2,80 €), Nachtdreh mit Abendessen (2,80 €).
    app.sidebar.radio(key="seite").set_value("Export").run()
    assert not app.exception
    assert [m.value for m in app.metric] == ["162,00 €", "5,60 €", "0,00 €"]
    assert "1 offene Punkte" in app.warning[0].value


def test_hochladen_mit_vorschau_und_freigabe(umgebung, monkeypatch):
    config.speichere_config(beispiele.NAME, WOHNUNG, "pkw")
    beispiele.main(umgebung / "beispiele")
    gesendet = []
    antworten = {"dispo": {"datum": "2026-09-07", "produktion": "P", "adressen": [beispiele.BRAUNSCHWEIG],
                           "beginn": "07:00", "ende": "18:00", "mahlzeiten": [], "textstelle": None},
                 "stundenzettel": {"firma": None, "einsaetze": []}}

    def lies(versand, typ, client):
        gesendet.append(versand)
        return Auslese(PROFILE[typ].schema.model_validate(antworten[typ]), [], 1)

    monkeypatch.setattr(extract, "openai_client", lambda: None)
    monkeypatch.setattr(extract, "lies_aus", lies)

    app = starte("Belege")
    lade_hoch(app, umgebung / "beispiele" / "dispo_2026-09-07.pdf", "application/pdf")
    vorschau = app.code[0].value
    assert beispiele.BRAUNSCHWEIG in vorschau and "0171" not in vorschau
    assert any("Crewliste weggelassen" in c.value for c in app.caption)
    klicke(app, "Senden und auslesen")
    assert gesendet[0].text == vorschau  # gesendet wird genau die Vorschau

    lade_hoch(app, umgebung / "beispiele" / "stundenzettel_film_scan.jpg", "image/jpeg")
    assert next(b for b in app.button if b.label == "Senden und auslesen").disabled
    app.checkbox[0].check().run()
    klicke(app, "Senden und auslesen")
    assert len(gesendet) == 2 and gesendet[1].freigegeben

    with closing(db.verbinde(config.DB_PFAD)) as con:
        assert [z["typ"] for z in db.lade_belege(con)] == ["dispo", "stundenzettel"]


def test_bestaetigten_tag_wieder_oeffnen(con):
    app = starte("Tage prüfen")
    klicke(app, "Tag verwerfen")
    assert db.lade_tage(con)[date(2026, 9, 7)].verworfen
    app.selectbox[0].select_index(0).run()
    klicke(app, "Wieder öffnen")
    assert db.lade_tage(con) == {}


def test_excel():
    saetze = config.lade_saetze(2026)
    fahrten = [Fahrt(date(2026, 5, 4), FahrtArt.AUSWAERTS, Verkehrsmittel.PKW, D("100.5"), ziel="=1+1"),
               Fahrt(date(2026, 5, 5), FahrtArt.ENTFERNUNG, Verkehrsmittel.PKW, D("20.9"), ziel="Studio")]
    inhalt = erzeuge_excel(berechne_jahr([], fahrten, 2026, saetze), saetze, [("04.05.2026", "prüfen")])
    mappe = load_workbook(io.BytesIO(inhalt))
    assert mappe.sheetnames == ["Anlage N", "Fahrten", "Verpflegung", "Offene Fälle"]
    summen = {z[0]: z[1] for z in mappe["Anlage N"].iter_rows(values_only=True)}
    assert summen["Fahrtkosten"] == pytest.approx(30.15)
    assert summen["Entfernungspauschale gesamt"] == pytest.approx(7.60)
    assert mappe["Fahrten"]["C2"].data_type == "s"  # keine Formel aus Belegtext
    assert mappe["Offene Fälle"]["B2"].value == "prüfen"
