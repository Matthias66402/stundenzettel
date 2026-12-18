"""Pfade, persönliche Einstellungen und Steuersätze."""
from decimal import Decimal
from pathlib import Path

import yaml

from src.tax import Saetze

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BELEGE = DATA / "belege"          # Kopien der eingelesenen Dateien
BEISPIELE = DATA / "beispiele"
DB_PFAD = DATA / "stundenzettel.sqlite3"
CONFIG_PFAD = ROOT / "config.yaml"


def lade_config() -> dict | None:
    """Name, Wohnadresse und Verkehrsmittel; None, solange nichts eingerichtet ist."""
    if not CONFIG_PFAD.exists():
        return None
    return yaml.safe_load(CONFIG_PFAD.read_text(encoding="utf-8"))


def speichere_config(name: str, wohnadresse: str, verkehrsmittel: str) -> None:
    daten = {"name": name.strip(), "wohnadresse": wohnadresse.strip(), "verkehrsmittel": verkehrsmittel}
    CONFIG_PFAD.write_text(yaml.safe_dump(daten, allow_unicode=True, sort_keys=False), encoding="utf-8")


def lade_saetze(jahr: int) -> Saetze:
    alle = yaml.safe_load((ROOT / "saetze.yaml").read_text(encoding="utf-8"))
    if jahr not in alle:
        raise ValueError(f"Für {jahr} sind in saetze.yaml keine Steuersätze hinterlegt.")
    return Saetze(**{name: Decimal(wert) for name, wert in alle[jahr].items()})


def verfuegbare_jahre() -> list[int]:
    return sorted(yaml.safe_load((ROOT / "saetze.yaml").read_text(encoding="utf-8")), reverse=True)
