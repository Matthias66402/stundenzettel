# Stundenzettel: Fahrtkosten und Diäten für die Steuererklärung

Liest Dispos und Stundenzettel ein, berechnet Fahrtkosten und Verpflegungspauschalen und schreibt sie in eine Excel-Datei für die Anlage N. Läuft lokal mit Streamlit und SQLite, ohne Docker.

**Präsentation:** [PDF](docs/Stundenzettel.pdf) · [LibreOffice](docs/Stundenzettel.odp)

## Einrichten

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env                 # OPENAI_API_KEY und ORS_API_KEY eintragen
streamlit run app.py                   # fragt beim ersten Start nach Name und Wohnadresse
```

Zum Entwickeln:

```powershell
python beispiele.py                    # erfundene Belege nach data/beispiele/
pytest                                 # ohne API-Zugriff
python messen.py                       # Auslesen messen, sendet nur erfundene Belege an OpenAI
```

## Ablauf

1. **Belege:** Datei hochladen, Vorschau prüfen, Bilder schwärzen und freigeben, auslesen lassen.
2. **Kunden:** Adressen pflegen, falls Stundenzettel nur Kunde oder Kundennummer nennen.
3. **Tage prüfen:** Entfernungen berechnen lassen, jeden Tag neben dem Original kontrollieren und bestätigen.
4. **Export:** Excel mit Jahressummen, Einzelnachweisen und offenen Fällen. Nur bestätigte Tage zählen.

## Was wo liegt

| Pfad | Inhalt |
|---|---|
| `app.py` | Oberfläche |
| `config.yaml` | Name, Wohnadresse, Verkehrsmittel; wird nicht eingecheckt |
| `saetze.yaml` | Steuersätze je Jahr mit Quellen, bisher 2026 |
| `src/tax.py` | Berechnung, ohne Datenbank und Sprachmodell |
| `src/db.py` | SQLite-Schema und Zugriffe (`data/stundenzettel.sqlite3`) |
| `src/privacy.py` | entfernt Kontaktdaten und eigenen Namen vor dem Versand, schwärzt Bilder |
| `src/extract.py` | Profile je Dokumenttyp, Auslesen per OpenAI, Plausibilitätsprüfung |
| `src/merge.py` | führt Dispo und Stundenzettel je Tag zusammen, meldet Widersprüche |
| `src/route.py` | Entfernungen über Nominatim und OpenRouteService, mit Cache |
| `src/export.py` | Excel-Datei |
| `messen.py` | vergleicht ausgelesene Felder mit den Sollwerten |
| `beispiele.py` | erzeugt Dispos, Stundenzettel, Scans und `soll_werte.json` |
| `data/` | Datenbank und Kopien der Belege, wird nicht eingecheckt |

## Was den Rechner verlässt

- **PDF mit Text:** Seiten, die mit „Crewliste“ oder Ähnlichem überschrieben sind, werden weggelassen. Telefonnummern, E-Mails und der eigene Name werden entfernt.
- **Scans und Fotos:** Sie gehen als Bild und erst nach ausdrücklicher Freigabe an OpenAI. Metadaten wie der Aufnahmeort werden entfernt, sichtbare Namen nur, wenn man sie schwärzt.
- **Grenze:** Namen anderer Personen bleiben stehen, wenn in derselben Zeile keine Kontaktdaten stehen oder die Zeile eine Uhrzeit enthält.
- **Kartendienste:** Nominatim erhält Wohn- und Einsatzadressen, OpenRouteService die Koordinaten. Gesendet wird nur auf Knopfdruck.

## So wird gerechnet

- **Nachtschicht ohne Übernachtung:** Zulässig sind zwei Methoden, entweder die ganze Schicht für den Tag mit dem größeren Anteil oder die Stunden je Kalendertag. Die App nimmt die günstigere.
- **Dreimonatsfrist:** Sie beginnt je Einsatzort in der ersten Woche mit mindestens drei Einsatztagen und nach vier Wochen Unterbrechung neu. Dafür braucht die Berechnung auch Reisen aus dem Ende des Vorjahres.
- **Nicht abgedeckt:** Auslandsreisen, Übernachtungskosten, doppelte Haushaltsführung und Zuzahlungen zu gestellten Mahlzeiten.

Die App ersetzt keine Steuerberatung.
