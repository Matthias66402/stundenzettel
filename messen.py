"""Misst das Auslesen an den erfundenen Beispielbelegen gegen soll_werte.json.

Aufruf: python messen.py [Modell ...]
Sendet ausschließlich Dateien aus data/beispiele/ an OpenAI und verursacht geringe Kosten.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor

import beispiele
from src.config import BEISPIELE, DATA
from src.extract import STANDARDMODELL, lies_aus, openai_client
from src.privacy import bereite_vor

DISPO_FELDER = ("datum", "produktion", "adressen", "beginn", "ende", "mahlzeiten")
EINSATZ_FELDER = ("datum", "art", "kunde", "kd_nr", "auftrags_nr", "beginn", "ende", "pause_min", "taetigkeit")


def vergleiche(soll: dict, ist: dict) -> tuple[int, list[str]]:
    """Rückgabe: (Anzahl geprüfter Felder, Abweichungen)."""
    if soll["typ"] == "dispo":
        paare = [("", soll, ist, DISPO_FELDER)]
        fehler, geprueft = [], 0
    else:
        a, b = soll["einsaetze"], ist["einsaetze"]
        paare = [("", soll, ist, ("firma",))]
        paare += [(f"Zeile {i} ", x, y, EINSATZ_FELDER) for i, (x, y) in enumerate(zip(a, b), 1)]
        geprueft = abs(len(a) - len(b)) * len(EINSATZ_FELDER)  # fehlende oder erfundene Zeilen
        fehler = [f"{len(b)} statt {len(a)} Zeilen"] * geprueft
    for wo, x, y, felder in paare:
        for f in felder:
            geprueft += 1
            erwartet, gelesen = x[f], y[f]
            if f == "mahlzeiten":
                erwartet, gelesen = sorted(erwartet), sorted(gelesen)
            if erwartet != gelesen:
                fehler.append(f"{wo}{f}: {gelesen!r} statt {erwartet!r}")
    return geprueft, fehler


def miss(modell: str) -> list[dict]:
    client, ergebnis = openai_client(), []
    for soll in json.loads((BEISPIELE / "soll_werte.json").read_text(encoding="utf-8")):
        versand = bereite_vor(BEISPIELE / soll["datei"], beispiele.NAME)
        versand.freigegeben = True  # erfundene Belege
        auslese = lies_aus(versand, soll["typ"], client, modell)
        ist = auslese.daten.model_dump()
        geprueft, fehler = vergleiche(soll, ist)
        ergebnis.append({"modell": modell, "datei": soll["datei"], "geprueft": geprueft, "fehler": fehler,
                         "hinweise": auslese.hinweise, "tokens": auslese.tokens, "ist": ist})
    return ergebnis


def main(modelle: list[str]) -> None:
    beispiele.main()
    # Je Modell nacheinander, wegen des Ratenlimits; verschiedene Modelle gleichzeitig.
    with ThreadPoolExecutor(len(modelle)) as pool:
        laeufe = list(pool.map(miss, modelle))
    for modell, lauf in zip(modelle, laeufe):
        geprueft, fehler = sum(e["geprueft"] for e in lauf), sum(len(e["fehler"]) for e in lauf)
        print(f"\n{modell}: {geprueft - fehler}/{geprueft} Felder richtig, {sum(e['tokens'] for e in lauf)} Tokens")
        for e in lauf:
            print(f"  {e['datei']}: {e['geprueft'] - len(e['fehler'])}/{e['geprueft']}")
            for text in e["fehler"]:
                print(f"    FEHLER  {text}")
            for text in e["hinweise"]:
                print(f"    Hinweis {text}")
    ziel = DATA / "messung.json"
    ziel.write_text(json.dumps(laeufe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nEinzelheiten: {ziel}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1:] or [STANDARDMODELL])
