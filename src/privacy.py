"""Bereitet Belege lokal für den Versand vor: Kontaktdaten und eigener Name werden entfernt.

Text wird automatisch bereinigt. In Bildern lässt sich das nicht zuverlässig automatisieren;
sie müssen nach Sichtprüfung und Schwärzung ausdrücklich freigegeben werden.
Grenze: Fremde Namen ohne Telefonnummer oder E-Mail in derselben Zeile bleiben stehen.
"""
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageOps

MIN_ZEICHEN = 20          # weniger Text auf einer PDF-Seite: als Scan behandeln
MAX_KANTE = 2048          # Pixel, längere Bildkante beim Versand
BILDTYPEN = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
TELEFON = re.compile(
    r"(?<![\w.:,-])"
    r"(?!\d{1,2}\.\d{1,2}(?!\d))"                # Datum 07.09.2026 oder Uhrzeit 07.00
    r"(?!\d{4} ?[-–] ?\d{4}(?!\d))"              # Zeitspanne 0700-1800
    r"(?:\+\d{2}|\(?0)\d*(?:[ /()\-.]{1,3}\d+)*")
CREWLISTE = re.compile(r"^\s*(crew|stab|team|kontakt|telefon)[ -]?liste\b", re.IGNORECASE)
# Zeilen mit Datum, Uhrzeit oder Postleitzahl werden gebraucht und nur maskiert, nicht gelöscht.
WICHTIG = re.compile(r"\b\d{1,2}[.:]\d{2}\b|\b\d{5}\s+[A-ZÄÖÜ]")


@dataclass
class Seite:
    """Eine Seite, so wie sie verschickt wird: entweder Text oder JPEG-Bild."""
    nr: int
    text: str | None = None
    bild: bytes | None = None


@dataclass
class Versand:
    seiten: list[Seite]
    entfernt: list[str] = field(default_factory=list)  # Protokoll für die Vorschau
    freigegeben: bool = False                          # bei Bildern Pflicht

    @property
    def braucht_freigabe(self) -> bool:
        return any(s.bild for s in self.seiten) and not self.freigegeben

    @property
    def text(self) -> str:
        return "\n".join(s.text for s in self.seiten if s.text)


# --- Text ----------------------------------------------------------------------

def _ersetze_telefon(text: str) -> tuple[str, int]:
    anzahl = 0

    def ersetze(treffer: re.Match) -> str:
        nonlocal anzahl
        if sum(z.isdigit() for z in treffer.group()) < 7:
            return treffer.group()
        anzahl += 1
        return "[TELEFON]"

    return TELEFON.sub(ersetze, text), anzahl


def _namensmuster(name: str) -> re.Pattern | None:
    teile = [re.escape(t) for t in name.split()]
    if not teile:
        return None
    muster = r"\s+".join(teile)
    if len(teile) > 1:
        muster += "|" + teile[-1] + r"\s*,?\s*" + r"\s+".join(teile[:-1])
    return re.compile(rf"(?<!\w)(?:{muster})(?!\w)", re.IGNORECASE)


def bereinige_text(text: str, name: str) -> tuple[str, list[str]]:
    """Entfernt Kontaktzeilen, maskiert übrige Kontaktdaten und den eigenen Namen."""
    muster = _namensmuster(name)
    zeilen, geloescht, maskiert, namen = [], 0, 0, 0
    for zeile in text.splitlines():
        neu, mails = EMAIL.subn("[E-MAIL]", zeile)
        neu, telefone = _ersetze_telefon(neu)
        if mails + telefone and not WICHTIG.search(neu):
            geloescht += 1
            continue
        maskiert += mails + telefone
        if muster:
            neu, n = muster.subn("[PERSON]", neu)
            namen += n
        zeilen.append(neu)
    protokoll = [f"{n} {was}" for n, was in (
        (geloescht, "Kontaktzeilen gelöscht"), (maskiert, "Kontaktdaten maskiert"),
        (namen, "Mal eigener Name ersetzt")) if n]
    return "\n".join(zeilen), protokoll


def seitentext(seite: pymupdf.Page) -> str:
    """Text zeilenweise mit erhaltenen Spaltenabständen, damit leere Tabellenzellen erkennbar bleiben."""
    zeilen: list[list[tuple]] = []
    for wort in sorted(seite.get_text("words"), key=lambda w: (w[1] + w[3]) / 2):
        mitte, hoehe = (wort[1] + wort[3]) / 2, wort[3] - wort[1]
        if zeilen:
            letztes = zeilen[-1][-1]
            if abs(mitte - (letztes[1] + letztes[3]) / 2) < hoehe / 2:
                zeilen[-1].append(wort)
                continue
        zeilen.append([wort])

    ergebnis = []
    for zeile in zeilen:
        text, rechts = "", None
        for x0, y0, x1, y1, wort, *_ in sorted(zeile, key=lambda w: w[0]):
            if rechts is not None:
                text += " "
                if x0 - rechts > 0.6 * (y1 - y0):  # neue Spalte
                    text = text.ljust(max(int(x0 / 4), len(text) + 2))
            text += wort
            rechts = x1
        ergebnis.append(text)
    return "\n".join(ergebnis)


# --- Bilder --------------------------------------------------------------------

def als_jpeg(bild: Image.Image) -> bytes:
    """Neu gespeichert und verkleinert; Metadaten wie der Aufnahmeort fallen dabei weg."""
    bild = ImageOps.exif_transpose(bild).convert("RGB")
    bild.thumbnail((MAX_KANTE, MAX_KANTE))
    sauber = Image.new("RGB", bild.size)
    sauber.paste(bild)
    puffer = io.BytesIO()
    sauber.save(puffer, "JPEG", quality=88)
    return puffer.getvalue()


def schwaerze(bild: bytes, rechtecke: list[tuple[int, int, int, int]]) -> bytes:
    """Übermalt Bereiche (links, oben, rechts, unten) in Pixeln des Versandbilds."""
    offen = Image.open(io.BytesIO(bild)).convert("RGB")
    stift = ImageDraw.Draw(offen)
    for r in rechtecke:
        stift.rectangle(r, fill="black")
    return als_jpeg(offen)


# --- Einstieg ------------------------------------------------------------------

def bereite_vor(pfad: Path, name: str) -> Versand:
    """Liest einen Beleg ein. Das Ergebnis ist genau das, was verschickt würde."""
    endung = pfad.suffix.lower()
    if endung in BILDTYPEN:
        with Image.open(pfad) as bild:
            return Versand([Seite(1, bild=als_jpeg(bild))])
    if endung != ".pdf":
        raise ValueError(f"Dateityp {endung or '(ohne Endung)'} wird nicht unterstützt: {pfad.name}")

    versand = Versand([])
    with pymupdf.open(pfad) as doc:
        for nr, seite in enumerate(doc, 1):
            text = seitentext(seite)
            if len(text.strip()) < MIN_ZEICHEN:
                if not seite.get_images() and not seite.get_drawings():
                    continue  # leere Seite
                pixel = seite.get_pixmap(dpi=200)
                versand.seiten.append(Seite(nr, bild=als_jpeg(Image.open(io.BytesIO(pixel.tobytes("png"))))))
                continue
            if any(CREWLISTE.match(z) for z in text.strip().splitlines()[:3]):
                versand.entfernt.append(f"Seite {nr}: Crewliste weggelassen")
                continue
            text, protokoll = bereinige_text(text, name)
            versand.seiten.append(Seite(nr, text=text))
            versand.entfernt += [f"Seite {nr}: {p}" for p in protokoll]
    return versand
