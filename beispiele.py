"""Erzeugt erfundene Dispos und Stundenzettel samt Sollwerten in data/beispiele/.

Aufruf: python beispiele.py
Personen, Firmen und Kontaktdaten sind erfunden. Die Adressen sind öffentliche Rathäuser und
Plätze, damit sich später echte Entfernungen berechnen lassen.
"""
import csv
import io
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pymupdf
from fpdf import FPDF
from PIL import Image, ImageFilter

from src.config import BEISPIELE

NAME = "Kim Beispiel"
PRODUKTION = "Nordlicht Filmproduktion"
BRAUNSCHWEIG = "Platz der Deutschen Einheit 1, 38100 Braunschweig"
HILDESHEIM = "Markt 1, 31134 Hildesheim"
BREMEN = "Am Markt 21, 28195 Bremen"
HAMBURG = "Rathausmarkt 1, 20095 Hamburg"

DISPOS = [
    {"datum": "2026-09-07", "adressen": [BRAUNSCHWEIG], "beginn": "07:00", "ende": "18:00",
     "mahlzeiten": ["fruehstueck", "mittag"], "sonderfall": None},
    {"datum": "2026-09-08", "adressen": [BRAUNSCHWEIG], "beginn": "07:00", "ende": "18:00",
     "mahlzeiten": ["fruehstueck", "mittag"], "sonderfall": "ende_weicht_vom_stundenzettel_ab"},
    {"datum": "2026-09-09", "adressen": [HILDESHEIM, BRAUNSCHWEIG], "beginn": "08:00", "ende": "18:30",
     "mahlzeiten": ["mittag"], "sonderfall": "motivwechsel"},
    {"datum": "2026-09-10", "adressen": [BREMEN], "beginn": "16:00", "ende": "03:30",
     "mahlzeiten": ["abend"], "sonderfall": "nachtdreh"},
]
CREW = [
    ("Regie", "Alex Muster", "0171 3920011", "alex.muster@example.com"),
    ("Kamera", "Robin Probe", "0171 3920012", "robin.probe@example.com"),
    ("Aufnahmeleitung", "Sascha Test", "030 23125011", "sascha.test@example.com"),
    ("Licht", NAME, "0171 3920013", "kim.beispiel@example.com"),
]


def einsatz(datum, beginn=None, ende=None, pause=None, kunde=None, kd_nr=None, auftrag=None,
            taetigkeit=None, art="arbeit"):
    return {"datum": datum, "art": art, "kunde": kunde, "kd_nr": kd_nr, "auftrags_nr": auftrag,
            "beginn": beginn, "ende": ende, "pause_min": pause, "taetigkeit": taetigkeit}


FILM = [
    einsatz("2026-09-07", "07:00", "18:00", 45, PRODUKTION, None, "NL-26", "Licht"),
    einsatz("2026-09-08", "07:00", "20:15", 45, PRODUKTION, None, "NL-26", "Licht"),
    einsatz("2026-09-09", "08:00", "18:30", 45, PRODUKTION, None, "NL-26", "Licht"),
    einsatz("2026-09-10", "16:00", "03:30", 45, PRODUKTION, None, "NL-26", "Licht"),
    einsatz("2026-09-14", "09:00", "15:00", 30, PRODUKTION, None, "NL-26", "Rückbau"),  # ohne Dispo
]
HANDWERK = [
    einsatz("2026-10-05", "07:30", "12:00", 0, "Hausverwaltung Linde", "K-101", "A-2201", "Unterverteilung"),
    einsatz("2026-10-05", "13:00", "16:30", 0, "Praxis Morgenstern", "K-102", "A-2207", "Störung Beleuchtung"),
    einsatz("2026-10-06", "07:00", "16:00", 45, "Hausverwaltung Linde", "K-101", "A-2201", "Leitungen verlegt"),
    einsatz("2026-10-07", art="urlaub"),
    einsatz("2026-10-08", "08:00", "14:00", 30, "Bäckerei Sommer", "K-103", "A-2215", "E-Check"),
    einsatz("2026-10-09", art="krank"),
]
KUNDEN = [  # K-103 fehlt absichtlich: Einsatz ohne bekannte Adresse
    ("Hausverwaltung Linde", "K-101", HAMBURG),
    ("Praxis Morgenstern", "K-102", HILDESHEIM),
]
BESCHRIFTUNG = {"fruehstueck": "Frühstück", "mittag": "Mittagessen", "abend": "Warmes Abendessen"}
SPALTEN = [  # Aufbau nach https://www.handwerk-digitalisieren.de/stundenzettel-vorlage/
    ("Datum", "datum", 24), ("Art", "art", 20), ("Kunde", "kunde", 55), ("Kd.-Nr.", "kd_nr", 20),
    ("Auftrags-Nr.", "auftrags_nr", 27), ("Beginn", "beginn", 18), ("Ende", "ende", 18),
    ("Pause (Min.)", "pause_min", 25), ("Tätigkeit", "taetigkeit", 60),
]


def de(iso: str) -> str:
    return f"{date.fromisoformat(iso):%d.%m.%Y}"


def zelle(feld: str, wert) -> str:
    if wert is None:
        return ""
    if feld == "datum":
        return de(wert)
    return wert.capitalize() if feld == "art" else str(wert)


def neues_pdf(quer=False) -> FPDF:
    pdf = FPDF(orientation="L" if quer else "P")
    pdf.set_creation_date(datetime(2026, 1, 1, tzinfo=timezone.utc))  # reproduzierbare Dateien
    pdf.add_page()
    return pdf


def zeile(pdf: FPDF, text: str, groesse=10, stil="", hoehe=6) -> None:
    pdf.set_font("Helvetica", stil, groesse)
    pdf.cell(0, hoehe, text, new_x="LMARGIN", new_y="NEXT")


def tabelle(pdf: FPDF, breiten, zeilen) -> None:
    for i, werte in enumerate(zeilen):
        pdf.set_font("Helvetica", "B" if i == 0 else "", 9)
        for breite, wert in zip(breiten, werte):
            pdf.cell(breite, 7, wert, border=1)
        pdf.ln()


def schreibe_dispo(d: dict, nr: int, pfad: Path) -> None:
    pdf = neues_pdf()
    zeile(pdf, PRODUKTION, 16, "B", 10)
    zeile(pdf, f"Tagesdisposition Nr. {nr}  |  {de(d['datum'])}", 13, "B", 8)
    zeile(pdf, "Projekt: Das stille Ufer (NL-26)")
    pdf.ln(4)
    for i, adresse in enumerate(d["adressen"], 1):
        zeile(pdf, f"Motiv {i}: {adresse}", 11, "B")
    pdf.ln(2)
    zeile(pdf, f"Arbeitsbeginn Team: {d['beginn']} Uhr")
    zeile(pdf, f"Voraussichtliches Ende: {d['ende']} Uhr")
    zeile(pdf, "Catering durch Produktion: " + ", ".join(BESCHRIFTUNG[m] for m in d["mahlzeiten"]))
    pdf.add_page()
    zeile(pdf, "Crewliste", 13, "B", 8)
    tabelle(pdf, (40, 40, 40, 65), [("Abteilung", "Name", "Telefon", "E-Mail"), *CREW])
    pdf.output(str(pfad))


def schreibe_stundenzettel(einsaetze: list[dict], firma: str, monat: str, pfad: Path) -> None:
    pdf = neues_pdf(quer=True)
    zeile(pdf, "Stundenzettel", 16, "B", 10)
    zeile(pdf, f"Name: {NAME}    Firma: {firma}    Monat: {monat}")
    pdf.ln(3)
    tabelle(pdf, [breite for _, _, breite in SPALTEN],
            [[titel for titel, _, _ in SPALTEN],
             *([zelle(feld, e[feld]) for _, feld, _ in SPALTEN] for e in einsaetze)])
    pdf.ln(10)
    zeile(pdf, "Datum, Unterschrift Mitarbeiter: ____________________")
    pdf.output(str(pfad))


def als_scan(quelle: Path, pfad: Path) -> None:
    """Macht aus einem PDF ein leicht schiefes, unscharfes Bild ohne Textebene."""
    with pymupdf.open(quelle) as doc:
        bild = Image.open(io.BytesIO(doc[0].get_pixmap(dpi=150).tobytes("png"))).convert("L")
    bild = bild.rotate(1.3, expand=True, fillcolor=235, resample=Image.Resampling.BICUBIC)
    bild.filter(ImageFilter.GaussianBlur(0.7)).save(pfad, quality=60)


def main(ziel: Path = BEISPIELE) -> list[dict]:
    ziel.mkdir(parents=True, exist_ok=True)
    soll = []
    for nr, d in enumerate(DISPOS, 1):
        datei = f"dispo_{d['datum']}.pdf"
        schreibe_dispo(d, nr, ziel / datei)
        soll.append({"datei": datei, "typ": "dispo", "produktion": PRODUKTION, **d})

    for name, firma, monat, einsaetze in (
            ("film", PRODUKTION, "September 2026", FILM),
            ("handwerk", "Elektro Beispiel", "Oktober 2026", HANDWERK)):
        original, scan = f"stundenzettel_{name}.pdf", f"stundenzettel_{name}_scan.jpg"
        schreibe_stundenzettel(einsaetze, firma, monat, ziel / original)
        als_scan(ziel / original, ziel / scan)
        for datei in (original, scan):
            soll.append({"datei": datei, "typ": "stundenzettel", "firma": firma, "einsaetze": einsaetze})

    with open(ziel / "kunden.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f, delimiter=";").writerows([("name", "kd_nr", "adresse"), *KUNDEN])
    (ziel / "soll_werte.json").write_text(json.dumps(soll, ensure_ascii=False, indent=2), encoding="utf-8")
    return soll


if __name__ == "__main__":
    print(f"{len(main())} Belege -> {BEISPIELE}")
