"""SQLite-Ablage: Belege mit Auslese, Kundenliste, bestätigte Tage und Karten-Cache."""
import csv
import hashlib
import io
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

from src.extract import PROFILE
from src.tax import Fahrt, FahrtArt, Mahlzeit, MahlzeitArt, Reise, Verkehrsmittel

# Geldbeträge und Kilometer stehen als Text in der Datenbank, damit nichts gerundet wird.
SCHEMA = """
CREATE TABLE IF NOT EXISTS belege (
    id INTEGER PRIMARY KEY,
    typ TEXT NOT NULL,                      -- Profil: dispo, stundenzettel, ...
    name TEXT NOT NULL,                     -- ursprünglicher Dateiname
    datei TEXT NOT NULL,                    -- Kopie in data/belege/
    sha256 TEXT NOT NULL UNIQUE,
    ergebnis TEXT NOT NULL,                 -- ausgelesene Felder als JSON
    hinweise TEXT NOT NULL DEFAULT '',
    angelegt_am TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS kunden (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kd_nr TEXT UNIQUE,
    adresse TEXT NOT NULL
);
-- Was hier steht, hat der Mensch bestätigt (oder bewusst verworfen).
CREATE TABLE IF NOT EXISTS tage (
    tag TEXT PRIMARY KEY,
    verworfen INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reisen (         -- fehlt bei Arbeit an der ersten Tätigkeitsstätte
    tag TEXT PRIMARY KEY REFERENCES tage(tag) ON DELETE CASCADE,
    abfahrt TEXT NOT NULL,
    rueckkehr TEXT NOT NULL,
    uebernachtung INTEGER NOT NULL,
    erstattung_verpflegung TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reise_orte (
    tag TEXT NOT NULL REFERENCES reisen(tag) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    ort TEXT NOT NULL,
    PRIMARY KEY (tag, position)
);
CREATE TABLE IF NOT EXISTS mahlzeiten (
    tag TEXT NOT NULL REFERENCES reisen(tag) ON DELETE CASCADE,
    datum TEXT NOT NULL,
    art TEXT NOT NULL,
    zuzahlung TEXT NOT NULL,
    PRIMARY KEY (tag, datum, art)
);
CREATE TABLE IF NOT EXISTS fahrten (
    id INTEGER PRIMARY KEY,
    tag TEXT NOT NULL REFERENCES tage(tag) ON DELETE CASCADE,
    datum TEXT NOT NULL,
    art TEXT NOT NULL,
    verkehrsmittel TEXT NOT NULL,
    km TEXT NOT NULL,
    ticket TEXT NOT NULL,
    erstattung TEXT NOT NULL,
    ziel TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orte_cache (adresse TEXT PRIMARY KEY, lat REAL, lon REAL, anzeige TEXT);
CREATE TABLE IF NOT EXISTS strecken_cache (
    von TEXT, nach TEXT, art TEXT, meter REAL, sekunden REAL, PRIMARY KEY (von, nach, art)
);
"""


@dataclass
class Arbeitstag:
    reise: Reise | None = None
    fahrten: list[Fahrt] = field(default_factory=list)
    verworfen: bool = False


def verbinde(pfad: Path | str) -> sqlite3.Connection:
    Path(pfad).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(pfad)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con


# --- Belege --------------------------------------------------------------------

def pruefsumme(inhalt: bytes) -> str:
    return hashlib.sha256(inhalt).hexdigest()


def beleg_vorhanden(con: sqlite3.Connection, inhalt: bytes) -> bool:
    return con.execute("SELECT 1 FROM belege WHERE sha256 = ?", (pruefsumme(inhalt),)).fetchone() is not None


def speichere_beleg(con: sqlite3.Connection, ordner: Path, name: str, inhalt: bytes, typ: str,
                    daten: BaseModel, hinweise: list[str]) -> int:
    """Legt eine Kopie der Datei und das Ausgelesene ab. Dieselbe Datei gibt es nur einmal."""
    summe = pruefsumme(inhalt)
    ordner.mkdir(parents=True, exist_ok=True)
    datei = ordner / f"{summe[:16]}{Path(name).suffix.lower()}"
    with con:
        beleg_id = con.execute(
            "INSERT INTO belege (typ, name, datei, sha256, ergebnis, hinweise) VALUES (?, ?, ?, ?, ?, ?)",
            (typ, Path(name).name, datei.name, summe, daten.model_dump_json(), "\n".join(hinweise))).lastrowid
        datei.write_bytes(inhalt)
    return beleg_id


def loesche_beleg(con: sqlite3.Connection, ordner: Path, beleg_id: int) -> None:
    """Entfernt Auslese und Kopie. Bereits bestätigte Tage bleiben."""
    zeile = con.execute("SELECT datei FROM belege WHERE id = ?", (beleg_id,)).fetchone()
    if zeile:
        with con:
            con.execute("DELETE FROM belege WHERE id = ?", (beleg_id,))
        (ordner / zeile["datei"]).unlink(missing_ok=True)


def lade_belege(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM belege ORDER BY id").fetchall()


def lade_auslesen(con: sqlite3.Connection) -> list[tuple[int, BaseModel]]:
    return [(z["id"], PROFILE[z["typ"]].schema.model_validate_json(z["ergebnis"])) for z in lade_belege(con)]


# --- Kunden --------------------------------------------------------------------

def speichere_kunden(con: sqlite3.Connection, kunden: list[tuple[str, str | None, str]]) -> None:
    """Ersetzt die ganze Liste aus (Name, Kundennummer, Adresse) oder ändert bei Fehlern nichts."""
    sauber = []
    for name, kd_nr, adresse in kunden:
        name, kd_nr, adresse = (" ".join(str(w or "").split()) for w in (name, kd_nr, adresse))
        if not (name or kd_nr or adresse):
            continue
        if not name or not adresse:
            raise ValueError(f"Name und Adresse sind nötig: {name or kd_nr or adresse}")
        sauber.append((name, kd_nr or None, adresse))
    try:
        with con:
            con.execute("DELETE FROM kunden")
            con.executemany("INSERT INTO kunden (name, kd_nr, adresse) VALUES (?, ?, ?)", sauber)
    except sqlite3.IntegrityError as fehler:
        raise ValueError("Ein Name oder eine Kundennummer kommt doppelt vor.") from fehler


def lade_kunden(con: sqlite3.Connection) -> list[dict]:
    return [dict(z) for z in con.execute("SELECT name, kd_nr, adresse FROM kunden ORDER BY name")]


def lies_kunden_csv(inhalt: bytes) -> list[tuple[str, str | None, str]]:
    """Semikolon-CSV mit den Spalten name, kd_nr, adresse."""
    leser = csv.DictReader(io.StringIO(inhalt.decode("utf-8-sig")), delimiter=";")
    if not {"name", "adresse"} <= set(leser.fieldnames or ()):
        raise ValueError("Die CSV braucht die Spalten name;kd_nr;adresse.")
    return [(z["name"], z.get("kd_nr"), z["adresse"]) for z in leser]


def finde_kunde(con: sqlite3.Connection, name: str | None, kd_nr: str | None = None) -> tuple[str, str] | None:
    """(Name in der Liste, Adresse). Die Kundennummer ist eindeutiger als der Name und hat deshalb Vorrang."""
    for spalte, wert in (("kd_nr", kd_nr), ("name", name)):
        if wert:
            zeile = con.execute(f"SELECT name, adresse FROM kunden WHERE {spalte} = ?", (wert.strip(),)).fetchone()
            if zeile:
                return zeile["name"], zeile["adresse"]
    return None


# --- Bestätigte Tage -----------------------------------------------------------

def speichere_tag(con: sqlite3.Connection, tag: date, reise: Reise | None, fahrten: list[Fahrt]) -> None:
    """Bestätigt einen Tag; ein früherer Stand wird ersetzt. Alles oder nichts."""
    t = tag.isoformat()
    with con:
        con.execute("DELETE FROM tage WHERE tag = ?", (t,))
        con.execute("INSERT INTO tage (tag) VALUES (?)", (t,))
        if reise:
            con.execute("INSERT INTO reisen VALUES (?, ?, ?, ?, ?)",
                        (t, reise.abfahrt.isoformat(), reise.rueckkehr.isoformat(), int(reise.uebernachtung),
                         str(reise.erstattung_verpflegung)))
            con.executemany("INSERT INTO reise_orte VALUES (?, ?, ?)",
                            [(t, i, ort) for i, ort in enumerate(reise.orte)])
            con.executemany("INSERT INTO mahlzeiten VALUES (?, ?, ?, ?)",
                            [(t, m.datum.isoformat(), m.art.value, str(m.zuzahlung)) for m in reise.mahlzeiten])
        con.executemany(
            "INSERT INTO fahrten (tag, datum, art, verkehrsmittel, km, ticket, erstattung, ziel) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(t, f.datum.isoformat(), f.art.value, f.verkehrsmittel.value, str(f.km), str(f.ticket),
              str(f.erstattung), f.ziel) for f in fahrten])


def verwirf_tag(con: sqlite3.Connection, tag: date) -> None:
    with con:
        con.execute("DELETE FROM tage WHERE tag = ?", (tag.isoformat(),))
        con.execute("INSERT INTO tage (tag, verworfen) VALUES (?, 1)", (tag.isoformat(),))


def oeffne_tag(con: sqlite3.Connection, tag: date) -> None:
    """Nimmt Bestätigung oder Verwerfen zurück."""
    with con:
        con.execute("DELETE FROM tage WHERE tag = ?", (tag.isoformat(),))


def lade_tage(con: sqlite3.Connection) -> dict[date, Arbeitstag]:
    tage = {date.fromisoformat(z["tag"]): Arbeitstag(verworfen=bool(z["verworfen"]))
            for z in con.execute("SELECT * FROM tage ORDER BY tag")}
    for z in con.execute("SELECT * FROM reisen").fetchall():
        orte = con.execute("SELECT ort FROM reise_orte WHERE tag = ? ORDER BY position", (z["tag"],))
        mahlzeiten = con.execute("SELECT * FROM mahlzeiten WHERE tag = ? ORDER BY datum, rowid", (z["tag"],))
        tage[date.fromisoformat(z["tag"])].reise = Reise(
            abfahrt=datetime.fromisoformat(z["abfahrt"]),
            rueckkehr=datetime.fromisoformat(z["rueckkehr"]),
            orte=tuple(o["ort"] for o in orte),
            uebernachtung=bool(z["uebernachtung"]),
            mahlzeiten=tuple(Mahlzeit(date.fromisoformat(m["datum"]), MahlzeitArt(m["art"]),
                                      Decimal(m["zuzahlung"])) for m in mahlzeiten),
            erstattung_verpflegung=Decimal(z["erstattung_verpflegung"]))
    for z in con.execute("SELECT * FROM fahrten ORDER BY datum, id"):
        tage[date.fromisoformat(z["tag"])].fahrten.append(Fahrt(
            date.fromisoformat(z["datum"]), FahrtArt(z["art"]), Verkehrsmittel(z["verkehrsmittel"]),
            Decimal(z["km"]), Decimal(z["ticket"]), Decimal(z["erstattung"]), z["ziel"]))
    return tage
