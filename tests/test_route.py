"""Läuft ohne Netz: Ein Ersatz-Transport beantwortet die Anfragen."""
import json
from decimal import Decimal as D

import httpx
import pytest

from src import db, route

ORTE = {"Zuhause": (10.0, 52.0), "A": (10.5, 52.2), "B": (9.9, 52.1)}


@pytest.fixture
def con(tmp_path):
    verbindung = db.verbinde(tmp_path / "t.sqlite3")
    yield verbindung
    verbindung.close()


@pytest.fixture
def karten(monkeypatch):
    """Client und Protokoll; jeder Abschnitt ist 50,04 km und 30,5 Minuten lang."""
    monkeypatch.setenv("ORS_API_KEY", "test")
    monkeypatch.setattr(route.time, "sleep", lambda _: None)
    anfragen = []

    def antworte(anfrage):
        anfragen.append(anfrage)
        if "nominatim" in anfrage.url.host:
            punkt = ORTE.get(anfrage.url.params["q"])
            return httpx.Response(200, json=[{"lon": str(punkt[0]), "lat": str(punkt[1]), "display_name": "x"}]
                                  if punkt else [])
        return httpx.Response(200, json={"features": [
            {"properties": {"summary": {"distance": 50040.0, "duration": 1830.0}}}]})

    with httpx.Client(transport=httpx.MockTransport(antworte)) as http:
        yield http, anfragen


def test_rundweg_und_cache(con, karten):
    http, anfragen = karten
    assert route.rundweg(con, "Zuhause", ["A", "B"]) is None  # ohne Client wird nichts gesendet
    erwartet = route.Rundweg(D("150.1"), 31, 31)
    assert route.rundweg(con, "Zuhause", ["A", "B"], http) == erwartet
    assert len(anfragen) == 6  # 3 Adressen, 3 Abschnitte
    assert route.rundweg(con, "Zuhause", ["A", "B"]) == erwartet
    ors = json.loads(anfragen[2].content)
    assert ors == {"coordinates": [[10.0, 52.0], [10.5, 52.2]], "preference": "recommended"}


def test_einfache_strecke_ist_die_kuerzeste(con, karten):
    http, anfragen = karten
    assert route.einfache_strecke(con, "Zuhause", "A", http) == D("50.0")
    assert json.loads(anfragen[-1].content)["preference"] == "shortest"
    assert route.rundweg(con, "Zuhause", ["A"]) is None  # andere Streckenart, eigener Cache


def test_ohne_orte(con, karten):
    assert route.rundweg(con, "Zuhause", [], karten[0]) is None


def test_meldungen(con, karten, monkeypatch):
    with pytest.raises(route.KartenFehler, match="nicht gefunden: Nirgendwo"):
        route.rundweg(con, "Zuhause", ["Nirgendwo"], karten[0])
    monkeypatch.delenv("ORS_API_KEY")
    with pytest.raises(route.KartenFehler, match="ORS_API_KEY fehlt"):
        route.rundweg(con, "Zuhause", ["A"], karten[0])


@pytest.mark.parametrize("code, text", [(403, "Schlüssel ungültig"), (429, "zu viele"), (500, "Fehler 500")])
def test_http_fehler(con, code, text):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(code))) as http:
        with pytest.raises(route.KartenFehler, match=text):
            route.finde_ort(con, "A", http)
