"""Excel-Datei mit Jahressummen für die Anlage N, Einzelnachweisen und offenen Fällen."""
import io
from collections import Counter
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from src.tax import FahrtArt, Jahresergebnis, Saetze, Tagesart, Verkehrsmittel

EURO, KM, DATUM = '#,##0.00 "€"', "#,##0.0", "DD.MM.YYYY"
KOPF = PatternFill("solid", fgColor="DDE6F0")
VERKEHRSMITTEL = {
    Verkehrsmittel.PKW: "Eigenes Auto", Verkehrsmittel.FIRMENWAGEN: "Firmenwagen",
    Verkehrsmittel.MOTORRAD: "Motorrad/Roller", Verkehrsmittel.OEPNV: "Bus und Bahn",
    Verkehrsmittel.MITFAHRER: "Mitfahrer",
}
FAHRTART = {FahrtArt.AUSWAERTS: "Auswärtstätigkeit", FahrtArt.ENTFERNUNG: "Entfernungspauschale"}


def _schreibe(blatt, zeile: list, formate: dict[int, str] | None = None, fett=False) -> None:
    blatt.append([None] * len(zeile))
    for i, wert in enumerate(zeile, 1):
        zelle = blatt.cell(blatt.max_row, i)
        zelle.value = wert
        if isinstance(wert, str):
            zelle.data_type = "s"  # Text aus Belegen nie als Formel ausführen
            zelle.alignment = Alignment(wrap_text=True, vertical="top")
        else:
            zelle.alignment = Alignment(vertical="top")
            if formate and i in formate:
                zelle.number_format = formate[i]
        zelle.font = Font(bold=fett)


def _tabelle(blatt, titel: list[str], breiten: list[int], zeilen: list[list], formate: dict[int, str]) -> None:
    _schreibe(blatt, titel, fett=True)
    for zelle in blatt[1]:
        zelle.fill = KOPF
    for zeile in zeilen:
        _schreibe(blatt, zeile, formate)
    for spalte, breite in zip("ABCDEFGHIJ", breiten):
        blatt.column_dimensions[spalte].width = breite
    blatt.freeze_panes = "A2"
    blatt.page_setup.orientation = "landscape"
    blatt.page_setup.fitToHeight = 0
    blatt.sheet_properties.pageSetUpPr.fitToPage = True


def erzeuge_excel(e: Jahresergebnis, s: Saetze, offen: list[tuple[str, str]]) -> bytes:
    """offen: (Tag oder Beleg, Grund) für alles, was nicht in den Summen steckt oder zu prüfen ist."""
    mappe = Workbook()
    blatt = mappe.active
    blatt.title = "Anlage N"
    blatt.column_dimensions["A"].width = 62
    blatt.column_dimensions["B"].width = 16
    blatt.column_dimensions["C"].width = 70
    geld = {2: EURO}

    _schreibe(blatt, [f"Werbungskosten {e.jahr}: Fahrten und Verpflegung"], fett=True)
    blatt["A1"].font = Font(bold=True, size=14)
    _schreibe(blatt, ["Nur bestätigte Tage. Steuerfreie Erstattungen sind bereits abgezogen, "
                      "bitte nicht noch einmal abziehen."])
    blatt.merge_cells("A2:C2")
    if offen:
        _schreibe(blatt, [f"Achtung: {len(offen)} offene Punkte, siehe Blatt „Offene Fälle“."], fett=True)
    _schreibe(blatt, [None])

    _schreibe(blatt, ["Reisekosten bei Auswärtstätigkeiten", "Betrag", "Erläuterung"], fett=True)
    reisen = [f for f, _ in e.fahrten if f.art == FahrtArt.AUSWAERTS]
    auto_km = sum((f.km for f in reisen if f.verkehrsmittel == Verkehrsmittel.PKW), Decimal(0))
    _schreibe(blatt, ["Fahrtkosten", e.summe_reisefahrten,
                      f"{len(reisen)} Fahrten, davon {auto_km:.1f} km mit eigenem Auto zu {s.reise_km_pkw} €"
                      .replace(".", ",")], geld)
    arten = Counter(t.art for t in e.verpflegung)
    pauschalen = sum((t.pauschale for t in e.verpflegung), Decimal(0))
    _schreibe(blatt, ["Verpflegungspauschalen vor Abzügen", pauschalen,
                      ", ".join(f"{arten[a]} Tage {a.value}" for a in Tagesart)], geld)
    _schreibe(blatt, ["Kürzung wegen gestellter Mahlzeiten",
                      -sum((t.kuerzung for t in e.verpflegung), Decimal(0)), ""], geld)
    _schreibe(blatt, ["Steuerfreie Erstattung für Verpflegung",
                      -sum((t.erstattung for t in e.verpflegung), Decimal(0)), ""], geld)
    _schreibe(blatt, ["Verpflegungspauschalen, anzusetzen", e.summe_verpflegung, ""], geld, fett=True)
    _schreibe(blatt, ["Reisekosten gesamt", e.summe_reisefahrten + e.summe_verpflegung, ""], geld, fett=True)
    _schreibe(blatt, [None])

    _schreibe(blatt, ["Wege zur ersten Tätigkeitsstätte oder zum Sammelpunkt", "Betrag", "Erläuterung"], fett=True)
    wege = Counter((f.ziel, int(f.km), f.verkehrsmittel) for f, _ in e.fahrten if f.art == FahrtArt.ENTFERNUNG)
    for (ziel, km, mittel), tage in wege.items():
        _schreibe(blatt, [ziel, None, f"{tage} Arbeitstage, {km} km einfache Entfernung, {VERKEHRSMITTEL[mittel]}"])
    _schreibe(blatt, ["Entfernungspauschale gesamt", e.summe_entfernung, ""], geld, fett=True)
    _schreibe(blatt, [None])
    _schreibe(blatt, ["Berechnet nach § 9 EStG. Ersetzt keine Steuerberatung."])

    _tabelle(
        mappe.create_sheet("Fahrten"),
        ["Datum", "Art", "Ziel", "Verkehrsmittel", "km", "Ticket", "Erstattung", "Betrag"],
        [12, 22, 70, 18, 10, 12, 12, 12],
        [[f.datum, FAHRTART[f.art], f.ziel, VERKEHRSMITTEL[f.verkehrsmittel], f.km, f.ticket, f.erstattung, betrag]
         for f, betrag in e.fahrten],
        {1: DATUM, 5: KM, 6: EURO, 7: EURO, 8: EURO})
    _tabelle(
        mappe.create_sheet("Verpflegung"),
        ["Datum", "Art", "Pauschale", "Kürzung Mahlzeiten", "Erstattung", "Betrag"], [12, 20, 12, 20, 12, 12],
        [[t.datum, t.art.value, t.pauschale, t.kuerzung, t.erstattung, t.betrag] for t in e.verpflegung],
        {1: DATUM, 3: EURO, 4: EURO, 5: EURO, 6: EURO})
    _tabelle(mappe.create_sheet("Offene Fälle"), ["Tag oder Beleg", "Was zu klären ist"], [24, 110],
             [list(o) for o in offen], {})

    puffer = io.BytesIO()
    mappe.save(puffer)
    return puffer.getvalue()
