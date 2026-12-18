import json

import pymupdf
import pytest

import beispiele


@pytest.fixture(scope="module")
def ordner(tmp_path_factory):
    ziel = tmp_path_factory.mktemp("beispiele")
    beispiele.main(ziel)
    return ziel


def text(pfad):
    with pymupdf.open(pfad) as doc:
        return "\n".join(seite.get_text() for seite in doc)


def test_sollwerte_stehen_in_den_belegen(ordner):
    soll = json.loads((ordner / "soll_werte.json").read_text(encoding="utf-8"))
    assert len(soll) == 8
    for s in soll:
        assert (ordner / s["datei"]).exists()
        if s["datei"].endswith(".jpg"):
            continue
        inhalt = text(ordner / s["datei"])
        if s["typ"] == "dispo":
            erwartet = [beispiele.de(s["datum"]), s["beginn"], s["ende"], *s["adressen"]]
        else:
            erwartet = [w for e in s["einsaetze"] for w in
                        (beispiele.de(e["datum"]), e["kunde"], e["beginn"], e["ende"], e["taetigkeit"]) if w]
        assert [w for w in erwartet if w not in inhalt] == []


def test_scan_hat_keine_textebene(ordner):
    assert text(ordner / "stundenzettel_film_scan.jpg").strip() == ""
