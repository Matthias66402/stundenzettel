"""Entfernungen über Nominatim (Adresse -> Koordinaten) und OpenRouteService (Strecke).

Beide Dienste erhalten Adressen bzw. Koordinaten, aber keine Namen. Ergebnisse liegen in der
Datenbank; ohne http-Client wird nur dort nachgesehen und nichts gesendet.
"""
import os
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal
from math import ceil

import httpx

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
ORS_URL = "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"
USER_AGENT = "stundenzettel-app/0.1"
SCHNELL, KURZ = "recommended", "shortest"
_letzte_suche = 0.0


class KartenFehler(Exception):
    """Meldung, die so in der Oberfläche stehen kann."""


@dataclass(frozen=True)
class Rundweg:
    km: Decimal
    minuten_hin: int
    minuten_zurueck: int


def neuer_client() -> httpx.Client:
    return httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT})


def _json(dienst: str, anfrage) -> dict | list:
    try:
        antwort = anfrage()
        antwort.raise_for_status()
        return antwort.json()
    except httpx.HTTPStatusError as fehler:
        code = fehler.response.status_code
        grund = {401: "Schlüssel ungültig", 403: "Schlüssel ungültig oder Kontingent erschöpft",
                 404: "keine Strecke gefunden", 429: "zu viele Anfragen, bitte später erneut versuchen"}
        raise KartenFehler(f"{dienst}: {grund.get(code, f'Fehler {code}')}.") from fehler
    except (httpx.HTTPError, ValueError) as fehler:
        raise KartenFehler(f"{dienst} ist nicht erreichbar oder antwortet fehlerhaft.") from fehler


def finde_ort(con: sqlite3.Connection, adresse: str, http: httpx.Client | None) -> sqlite3.Row | None:
    """Koordinaten und gefundene Anzeige-Adresse, damit man Fehltreffer erkennt."""
    global _letzte_suche
    suche = "SELECT lat, lon, anzeige FROM orte_cache WHERE adresse = ?"
    if (zeile := con.execute(suche, (adresse,)).fetchone()) or http is None:
        return zeile
    time.sleep(max(0.0, 1.0 - (time.monotonic() - _letzte_suche)))  # Nominatim erlaubt 1 Anfrage je Sekunde
    try:
        treffer = _json("Nominatim", lambda: http.get(NOMINATIM_URL, params={
            "q": adresse, "format": "jsonv2", "limit": 1, "countrycodes": "de", "accept-language": "de"}))
    finally:
        _letzte_suche = time.monotonic()
    if not treffer:
        raise KartenFehler(f"Adresse nicht gefunden: {adresse}")
    with con:
        con.execute("INSERT INTO orte_cache VALUES (?, ?, ?, ?)",
                    (adresse, float(treffer[0]["lat"]), float(treffer[0]["lon"]), treffer[0]["display_name"]))
    return con.execute(suche, (adresse,)).fetchone()


def _abschnitt(con: sqlite3.Connection, von: str, nach: str, art: str,
               http: httpx.Client | None) -> tuple[Decimal, int] | None:
    if von == nach:
        return Decimal(0), 0
    zeile = con.execute("SELECT meter, sekunden FROM strecken_cache WHERE von = ? AND nach = ? AND art = ?",
                        (von, nach, art)).fetchone()
    if zeile is None:
        if http is None:
            return None
        schluessel = os.getenv("ORS_API_KEY")
        if not schluessel:
            raise KartenFehler("ORS_API_KEY fehlt in .env. Kilometer und Zeiten bitte von Hand eintragen.")
        punkte = [finde_ort(con, a, http) for a in (von, nach)]
        daten = _json("OpenRouteService", lambda: http.post(
            ORS_URL, headers={"Authorization": schluessel},
            json={"coordinates": [[p["lon"], p["lat"]] for p in punkte], "preference": art}))
        try:
            summe = daten["features"][0]["properties"]["summary"]
        except (KeyError, IndexError, TypeError) as fehler:
            raise KartenFehler("OpenRouteService lieferte keine Strecke.") from fehler
        # Bei identischen Punkten fehlen die Felder.
        zeile = {"meter": summe.get("distance", 0), "sekunden": summe.get("duration", 0)}
        with con:
            con.execute("INSERT INTO strecken_cache VALUES (?, ?, ?, ?, ?)",
                        (von, nach, art, zeile["meter"], zeile["sekunden"]))
    return Decimal(str(zeile["meter"])) / 1000, ceil(zeile["sekunden"] / 60)


def rundweg(con: sqlite3.Connection, wohnung: str, orte: list[str],
            http: httpx.Client | None = None) -> Rundweg | None:
    """Wohnung -> alle Orte -> Wohnung. Ohne http nur aus dem Cache, sonst None."""
    halte = [wohnung, *orte, wohnung]
    teile = [_abschnitt(con, a, b, SCHNELL, http) for a, b in zip(halte, halte[1:])]
    if not orte or None in teile:
        return None
    km = sum((t[0] for t in teile), Decimal(0)).quantize(Decimal("0.1"))
    return Rundweg(km, teile[0][1], teile[-1][1])


def einfache_strecke(con: sqlite3.Connection, wohnung: str, ort: str,
                     http: httpx.Client | None = None) -> Decimal | None:
    """Kürzeste Straßenverbindung für die Entfernungspauschale."""
    teil = _abschnitt(con, wohnung, ort, KURZ, http)
    return teil and teil[0].quantize(Decimal("0.1"))
