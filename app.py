"""Oberfläche. Start: streamlit run app.py"""
import io
import tempfile
from contextlib import closing
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pymupdf
import streamlit as st
from dotenv import load_dotenv
from openai import OpenAIError
from PIL import Image, ImageDraw

from src import config, db, route
from src.export import FAHRTART, VERKEHRSMITTEL, erzeuge_excel
from src.extract import lies_aus, openai_client
from src.merge import Tagesentwurf, fuehre_zusammen
from src.privacy import bereite_vor, schwaerze
from src.tax import (Fahrt, FahrtArt, Mahlzeit, MahlzeitArt, Reise, Verkehrsmittel, berechne_jahr,
                     berechne_verpflegung)

TYPEN = {"dispo": "Dispo", "stundenzettel": "Stundenzettel"}
ENDUNGEN = ["pdf", "jpg", "jpeg", "png", "webp", "tif", "tiff"]
WECHSELND, SAMMELPUNKT, ERSTE = "Wechselnder Einsatzort", "Dauerhafter Sammelpunkt", "Erste Tätigkeitsstätte"
WOCHENTAGE = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
MAHLZEITEN = {MahlzeitArt.FRUEHSTUECK: "Frühstück", MahlzeitArt.MITTAG: "Mittag", MahlzeitArt.ABEND: "Abend"}


def euro(betrag: Decimal) -> str:
    return f"{betrag:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


# --- Einrichtung ---------------------------------------------------------------

def einrichtung(vorhanden: dict | None) -> None:
    vorhanden = vorhanden or {}
    with st.form("einrichtung"):
        name = st.text_input("Dein Name", vorhanden.get("name", ""),
                             help="Wird vor dem Versand an OpenAI aus Texten entfernt.")
        adresse = st.text_input("Wohnadresse (Straße Nr, PLZ Ort)", vorhanden.get("wohnadresse", ""),
                                help="Geht zur Berechnung der Entfernungen an Nominatim und OpenRouteService.")
        mittel = list(Verkehrsmittel)
        wahl = st.selectbox("Übliches Verkehrsmittel", mittel, format_func=VERKEHRSMITTEL.get,
                            index=mittel.index(vorhanden.get("verkehrsmittel", "pkw")))
        if st.form_submit_button("Speichern", type="primary"):
            if name.strip() and adresse.strip():
                config.speichere_config(name, adresse, wahl.value)
                st.rerun()
            st.error("Name und Wohnadresse sind nötig.")


# --- Belege --------------------------------------------------------------------

def mit_raster(bild: bytes) -> Image.Image:
    """Hilfslinien in Prozent, damit man Schwärzungen ablesen kann."""
    offen = Image.open(io.BytesIO(bild)).convert("RGB")
    stift = ImageDraw.Draw(offen)
    for p in range(10, 100, 10):
        x, y = offen.width * p // 100, offen.height * p // 100
        stift.line([(x, 0), (x, offen.height)], fill=(120, 170, 230))
        stift.line([(0, y), (offen.width, y)], fill=(120, 170, 230))
        stift.text((x + 3, 2), str(p), fill=(20, 80, 170), font_size=22)
        stift.text((3, y + 2), str(p), fill=(20, 80, 170), font_size=22)
    return offen


@st.cache_data(show_spinner=False, max_entries=20)
def vorbereitet(inhalt: bytes, endung: str, name: str):
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / f"beleg{endung}"
        pfad.write_bytes(inhalt)
        return bereite_vor(pfad, name)


def beleg_hochladen(con, cfg: dict) -> None:
    datei = st.file_uploader("Beleg hochladen (PDF, Scan oder Foto)", ENDUNGEN,
                             key=f"upload{st.session_state.get('upload_nr', 0)}")
    if not datei:
        return
    inhalt = datei.getvalue()
    if db.beleg_vorhanden(con, inhalt):
        st.info("Dieser Beleg ist schon eingelesen.")
        return
    vermutung = 0 if "dispo" in datei.name.lower() else 1
    typ = st.radio("Art des Belegs", list(TYPEN), vermutung, format_func=TYPEN.get, horizontal=True)
    try:
        versand = vorbereitet(inhalt, Path(datei.name).suffix.lower(), cfg["name"])
    except Exception as fehler:  # beschädigte oder geschützte Dateien melden sich sehr unterschiedlich
        st.error(f"Die Datei lässt sich nicht lesen: {fehler}")
        return

    st.subheader("Das wird an OpenAI gesendet")
    for zeile in versand.entfernt:
        st.caption(zeile)
    for seite in versand.seiten:
        if seite.text is not None:
            st.code(seite.text, language=None)
            continue
        st.write(f"**Seite {seite.nr}: Bereiche schwärzen.** Angaben in Prozent der Seite, siehe Hilfslinien. "
                 "Die Werte bleiben für den nächsten Beleg stehen.")
        zeilen = st.data_editor(
            st.session_state.get("schwaerzung", [{"links": 0, "oben": 0, "rechts": 0, "unten": 0}]),
            num_rows="dynamic", key=f"schwarz-{db.pruefsumme(inhalt)[:8]}-{seite.nr}", hide_index=True,
            column_config={s: st.column_config.NumberColumn(min_value=0, max_value=100)
                           for s in ("links", "oben", "rechts", "unten")})
        st.session_state["schwaerzung_neu"] = zeilen
        breite, hoehe = Image.open(io.BytesIO(seite.bild)).size
        rechtecke = []
        for z in zeilen:
            links, oben, rechts, unten = (z.get(s) or 0 for s in ("links", "oben", "rechts", "unten"))
            if rechts > links and unten > oben:
                rechtecke.append((int(breite * links / 100), int(hoehe * oben / 100),
                                  int(breite * rechts / 100), int(hoehe * unten / 100)))
        if rechtecke:
            seite.bild = schwaerze(seite.bild, rechtecke)
        st.image(mit_raster(seite.bild))

    if not versand.seiten:
        st.error("Nach der Bereinigung bleibt nichts zum Auslesen übrig.")
        return
    if versand.braucht_freigabe:
        versand.freigegeben = st.checkbox("Ich habe die Bilder geprüft und gebe sie zum Versand frei.")
    if st.button("Senden und auslesen", type="primary", disabled=versand.braucht_freigabe):
        try:
            with st.spinner("Beleg wird ausgelesen ..."):
                ergebnis = lies_aus(versand, typ, openai_client())
        except (OpenAIError, RuntimeError, ValueError) as fehler:
            st.error(f"Auslesen fehlgeschlagen: {fehler}")
            return
        db.speichere_beleg(con, config.BELEGE, datei.name, inhalt, typ, ergebnis.daten, ergebnis.hinweise)
        if "schwaerzung_neu" in st.session_state:
            st.session_state["schwaerzung"] = st.session_state.pop("schwaerzung_neu")
        st.session_state["upload_nr"] = st.session_state.get("upload_nr", 0) + 1
        st.rerun()


def seite_belege(con, cfg: dict) -> None:
    beleg_hochladen(con, cfg)
    belege = db.lade_belege(con)
    st.subheader(f"Eingelesen: {len(belege)}")
    for z in belege:
        warnung = " ⚠" if z["hinweise"] else ""
        with st.expander(f"{z['id']}: {z['name']} ({TYPEN.get(z['typ'], z['typ'])}){warnung}"):
            for hinweis in z["hinweise"].splitlines():
                st.warning(hinweis)
            st.json(z["ergebnis"], expanded=False)
            if st.button("Beleg entfernen", key=f"weg{z['id']}", help="Bestätigte Tage bleiben erhalten."):
                db.loesche_beleg(con, config.BELEGE, z["id"])
                st.rerun()


# --- Tage prüfen ---------------------------------------------------------------

def abgedeckt(tag: date, tage: dict[date, db.Arbeitstag]) -> bool:
    """Liegt der Tag in einer bestätigten mehrtägigen Reise, die an einem anderen Tag begann?"""
    return any(t != tag and a.reise and a.reise.uebernachtung and tag in a.reise.kalendertage
               for t, a in tage.items())


def zeige_original(con, belege: list[int]) -> None:
    for z in (z for z in db.lade_belege(con) if z["id"] in belege):
        st.caption(z["name"])
        pfad = config.BELEGE / z["datei"]
        if not pfad.exists():
            st.warning("Die Kopie des Belegs fehlt.")
        elif pfad.suffix == ".pdf":
            with pymupdf.open(pfad) as doc:
                for seite in doc:
                    st.image(seite.get_pixmap(dpi=110).tobytes("png"))
        else:
            st.image(str(pfad))


def berechne_strecken(con, cfg: dict, orte_je_tag: list[list[str]]) -> None:
    """Füllt den Cache. Sendet Wohn- und Einsatzadressen an die Kartendienste."""
    fehler = set()
    with route.neuer_client() as http, st.spinner("Entfernungen werden berechnet ..."):
        for orte in orte_je_tag:
            try:
                route.rundweg(con, cfg["wohnadresse"], orte, http)
                if len(orte) == 1:
                    route.einfache_strecke(con, cfg["wohnadresse"], orte[0], http)
            except route.KartenFehler as f:
                fehler.add(str(f))
    st.session_state["kartenfehler"] = sorted(fehler)
    st.rerun()


def tag_bearbeiten(con, cfg: dict, e: Tagesentwurf, entwuerfe: dict[date, Tagesentwurf],
                   tage: dict[date, db.Arbeitstag]) -> None:
    gespeichert = tage.get(e.tag)
    reise = gespeichert.reise if gespeichert else None
    fahrt = gespeichert.fahrten[0] if gespeichert and gespeichert.fahrten else None

    def k(feld: str, vorgabe="") -> str:
        # Neue Vorgaben (anderer Tag, neue Strecke) ergeben ein neues Feld statt alter Eingaben.
        return f"{feld}|{e.tag}|{bool(gespeichert)}|{vorgabe}"

    if e.auftraege:
        st.write(", ".join(e.auftraege))
    if e.beginn:
        st.write(f"Arbeitszeit: {e.beginn:%H:%M} bis {e.ende:%H:%M} Uhr")
    for hinweis in e.hinweise:
        st.warning(hinweis)

    arten = [WECHSELND, SAMMELPUNKT, ERSTE]
    vorgabe = WECHSELND
    if fahrt and fahrt.art == FahrtArt.ENTFERNUNG:
        vorgabe = SAMMELPUNKT if reise else ERSTE
    einsatzart = st.radio("Art des Einsatzorts", arten, arten.index(vorgabe), key=k("art"), help=(
        "Wechselnd: gefahrene Kilometer und Diäten. Sammelpunkt: dauerhaft derselbe Treffpunkt, "
        "Entfernungspauschale und Diäten. Erste Tätigkeitsstätte: nur Entfernungspauschale."))

    bis = e.tag
    if einsatzart != ERSTE:
        letzter = reise.rueckkehr.date() if reise and reise.uebernachtung else e.tag
        if st.checkbox("Auswärts übernachtet", bool(reise and reise.uebernachtung), key=k("nacht")):
            bis = st.date_input("Letzter Tag der Reise", max(letzter, e.tag + timedelta(days=1)),
                                min_value=e.tag + timedelta(days=1), format="DD.MM.YYYY", key=k("bis"))
    uebernachtet = bis > e.tag
    zeitraum = [e.tag + timedelta(days=i) for i in range((bis - e.tag).days + 1)]
    dabei = [entwuerfe[t] for t in zeitraum if t in entwuerfe] or [e]

    if reise and reise.uebernachtung == uebernachtet:
        orte_vorgabe = list(reise.orte)
    elif fahrt and not reise:
        orte_vorgabe = [fahrt.ziel]
    else:
        orte_vorgabe = []
        for d in dabei:
            orte_vorgabe += [o for o in d.orte if not orte_vorgabe or orte_vorgabe[-1] != o]
    text = st.text_area("Einsatzorte, einer je Zeile in Fahrtreihenfolge", "\n".join(orte_vorgabe),
                        key=k("orte", orte_vorgabe))
    orte = [" ".join(z.split()) for z in text.splitlines() if z.strip()]

    if orte and st.button("Entfernung berechnen", help="Sendet Wohn- und Einsatzadressen an Nominatim und "
                                                       "OpenRouteService."):
        berechne_strecken(con, cfg, [orte])
    for titel, adresse in [("Wohnung", cfg["wohnadresse"]), *(("Einsatzort", o) for o in orte)]:
        if gefunden := route.finde_ort(con, adresse, None):
            st.caption(f"{titel} auf der Karte: {gefunden['anzeige']}")

    weg = route.rundweg(con, cfg["wohnadresse"], orte)
    if einsatzart == WECHSELND:
        km_vorgabe, km_titel = weg.km if weg else Decimal(0), "Gefahrene Kilometer insgesamt (hin und zurück)"
    else:
        einfach = route.einfache_strecke(con, cfg["wohnadresse"], orte[0]) if orte else None
        km_vorgabe, km_titel = einfach or Decimal(0), "Einfache Entfernung in km (kürzeste Straßenverbindung)"
    if fahrt and list(orte) == orte_vorgabe and einsatzart == vorgabe:
        km_vorgabe = fahrt.km
    mittel = list(Verkehrsmittel)
    wahl = st.selectbox("Verkehrsmittel", mittel, format_func=VERKEHRSMITTEL.get, key=k("mittel"),
                        index=mittel.index(fahrt.verkehrsmittel if fahrt else cfg["verkehrsmittel"]))
    km = st.number_input(km_titel, min_value=0.0, value=float(km_vorgabe), step=1.0, format="%.1f",
                         key=k("km", f"{einsatzart}{km_vorgabe}"))
    ticket = 0.0
    if wahl == Verkehrsmittel.OEPNV:
        ticket = st.number_input("Ticketkosten in €", min_value=0.0, value=float(fahrt.ticket if fahrt else 0),
                                 key=k("ticket"))
    erstattung_fahrt = st.number_input("Steuerfreie Erstattung für Fahrten in €", min_value=0.0,
                                       value=float(fahrt.erstattung if fahrt else 0), key=k("ef"))

    abfahrt = rueckkehr = None
    mahlzeiten, erstattung_verpflegung = [], 0.0
    if einsatzart != ERSTE:
        if reise and reise.uebernachtung == uebernachtet:
            ab, an = reise.abfahrt, reise.rueckkehr
        else:
            ab = e.beginn or datetime.combine(e.tag, time(8))
            an = dabei[-1].ende or datetime.combine(bis, time(17))
            if an.date() < bis:
                an = datetime.combine(bis, an.time())
            if weg:
                ab, an = ab - timedelta(minutes=weg.minuten_hin), an + timedelta(minutes=weg.minuten_zurueck)
            else:
                st.info("Noch keine Fahrzeit bekannt: Abfahrt und Rückkehr entsprechen der Arbeitszeit. "
                        "Für die 8-Stunden-Grenze zählt die Zeit ab und bis zur Wohnung.")
        (a, b), (c, d) = st.columns(2), st.columns(2)
        abfahrt = datetime.combine(
            a.date_input("Abfahrt am", ab.date(), format="DD.MM.YYYY", key=k("abd", ab)),
            b.time_input("um", ab.time(), step=60, key=k("abz", ab)))
        rueckkehr = datetime.combine(
            c.date_input("Rückkehr am", an.date(), format="DD.MM.YYYY", key=k("and", an)),
            d.time_input("um", an.time(), step=60, key=k("anz", an)))

        moeglich = [(t, m) for t in zeitraum for m in MahlzeitArt]
        if reise and reise.uebernachtung == uebernachtet:
            gewaehlt = [(m.datum, m.art) for m in reise.mahlzeiten if (m.datum, m.art) in moeglich]
        else:
            gewaehlt = [(d.tag, m) for d in dabei for m in d.mahlzeiten]
        mahlzeiten = st.multiselect("Gestellte Mahlzeiten (Catering, Hotelfrühstück)", moeglich, gewaehlt,
                                    format_func=lambda x: f"{x[0]:%d.%m.} {MAHLZEITEN[x[1]]}", key=k("essen", gewaehlt))
        erstattung_verpflegung = st.number_input(
            "Steuerfreie Erstattung für Verpflegung in €", min_value=0.0,
            value=float(reise.erstattung_verpflegung if reise else 0), key=k("ev"))

    if st.button("Tag bestätigen", type="primary"):
        try:
            if not orte:
                raise ValueError("Bitte mindestens einen Einsatzort eintragen.")
            if einsatzart != WECHSELND and len(orte) > 1:
                raise ValueError("Für die Entfernungspauschale bitte nur einen Ort angeben.")
            neue_reise = None
            if einsatzart != ERSTE:
                neue_reise = Reise(abfahrt, rueckkehr, tuple(orte), uebernachtet,
                                   tuple(Mahlzeit(t, m) for t, m in mahlzeiten), Decimal(str(erstattung_verpflegung)))
                andere = [x.reise for t, x in tage.items() if t != e.tag and x.reise]
                berechne_verpflegung([*andere, neue_reise], config.lade_saetze(e.tag.year))
            neue_fahrt = Fahrt(e.tag, FahrtArt.AUSWAERTS if einsatzart == WECHSELND else FahrtArt.ENTFERNUNG, wahl,
                               Decimal(str(km)), Decimal(str(ticket)), Decimal(str(erstattung_fahrt)),
                               " / ".join(orte))
            db.speichere_tag(con, e.tag, neue_reise, [neue_fahrt])
        except ValueError as fehler:
            st.error(str(fehler))
        else:
            st.session_state["gespeichert"] = f"{e.tag:%d.%m.%Y} ist bestätigt."
            st.rerun()
    if gespeichert:
        if st.button("Bestätigung zurücknehmen"):
            db.oeffne_tag(con, e.tag)
            st.rerun()
    elif st.button("Tag verwerfen", help="Kein Arbeitstag oder falsch ausgelesen. Lässt sich zurücknehmen."):
        db.verwirf_tag(con, e.tag)
        st.rerun()


def seite_tage(con, cfg: dict, entwuerfe: dict[date, Tagesentwurf], tage: dict[date, db.Arbeitstag]) -> None:
    if meldung := st.session_state.pop("gespeichert", None):
        st.success(meldung)
    for fehler in st.session_state.pop("kartenfehler", []):
        st.error(fehler)
    with st.expander("Tag ohne Beleg anlegen"):
        neu = st.date_input("Datum", date.today(), format="DD.MM.YYYY")
        if st.button("Anlegen"):
            st.session_state.setdefault("eigene_tage", set()).add(neu)
            st.session_state["wahl"] = neu
            st.rerun()

    eigene = st.session_state.get("eigene_tage", set())
    alle = sorted({*entwuerfe, *tage, *eigene})
    if not alle:
        st.info("Noch keine Tage. Lies zuerst Belege ein.")
        return

    def status(t: date) -> str:
        if t in tage:
            return "verworfen" if tage[t].verworfen else "bestätigt"
        return "in mehrtägiger Reise" if abgedeckt(t, tage) else "offen"

    offen = [t for t in alle if status(t) == "offen"]
    st.write(f"{len(offen)} offen, {len(alle) - len(offen)} erledigt")
    ohne_strecke = [entwuerfe[t].orte for t in offen if t in entwuerfe and entwuerfe[t].orte
                    and route.rundweg(con, cfg["wohnadresse"], entwuerfe[t].orte) is None]
    if ohne_strecke and st.button(f"Entfernungen für {len(ohne_strecke)} offene Tage berechnen",
                                  help="Sendet Wohn- und Einsatzadressen an Nominatim und OpenRouteService."):
        berechne_strecken(con, cfg, ohne_strecke)

    vorwahl = st.session_state.get("wahl")
    if vorwahl not in alle or (status(vorwahl) != "offen" and st.session_state.get("wahl_war_offen")):
        vorwahl = offen[0] if offen else alle[0]  # nach dem Bestätigen weiter zum nächsten offenen Tag
    tag = st.selectbox("Tag", alle, alle.index(vorwahl), format_func=lambda t: f"{WOCHENTAGE[t.weekday()]} {t:%d.%m.%Y} ({status(t)})",
                       key=f"tagwahl-{vorwahl}-{len(offen)}")
    st.session_state["wahl"], st.session_state["wahl_war_offen"] = tag, status(tag) == "offen"

    if status(tag) == "verworfen":
        if st.button("Wieder öffnen"):
            db.oeffne_tag(con, tag)
            st.rerun()
        return
    if status(tag) == "in mehrtägiger Reise":
        st.info("Dieser Tag steckt schon in einer bestätigten mehrtägigen Reise.")
        return
    entwurf = entwuerfe.get(tag) or Tagesentwurf(tag)
    links, rechts = st.columns(2)
    with links:
        tag_bearbeiten(con, cfg, entwurf, entwuerfe, tage)
    with rechts:
        zeige_original(con, entwurf.belege)


# --- Kunden und Export -----------------------------------------------------------

def seite_kunden(con) -> None:
    st.write("Adressen für Stundenzettel, auf denen nur Kunde oder Kundennummer steht.")
    if meldung := st.session_state.pop("kunden_ok", None):
        st.success(meldung)
    datei = st.file_uploader("CSV laden (name;kd_nr;adresse), ersetzt die Liste", ["csv"])
    zeilen = db.lade_kunden(con) or [{"name": "", "kd_nr": "", "adresse": ""}]
    tabelle = st.data_editor(zeilen, num_rows="dynamic", hide_index=True, width="stretch", column_config={
        "name": "Kunde", "kd_nr": "Kundennummer", "adresse": "Adresse (Straße Nr, PLZ Ort)"})
    if st.button("Liste speichern", type="primary"):
        try:
            neu = db.lies_kunden_csv(datei.getvalue()) if datei else [
                (z.get("name"), z.get("kd_nr"), z.get("adresse")) for z in tabelle]
            db.speichere_kunden(con, neu)
        except (ValueError, UnicodeDecodeError) as fehler:
            st.error(str(fehler))
        else:
            st.session_state["kunden_ok"] = "Kundenliste gespeichert."
            st.rerun()


def offene_punkte(jahr: int, entwuerfe: dict[date, Tagesentwurf], tage: dict[date, db.Arbeitstag],
                  unklar: list[str]) -> list[tuple[str, str]]:
    punkte = [(f"{t:%d.%m.%Y}", " ".join(["Nicht bestätigt, nicht in den Summen.", *e.hinweise]))
              for t, e in entwuerfe.items() if t.year == jahr and t not in tage and not abgedeckt(t, tage)]
    for t, a in tage.items():
        for f in a.fahrten:
            if t.year == jahr and not f.km and f.verkehrsmittel != Verkehrsmittel.OEPNV:
                punkte.append((f"{t:%d.%m.%Y}", "Bestätigt, aber mit 0 km."))
    return punkte + [("Beleg", u) for u in unklar]


def seite_export(entwuerfe: dict[date, Tagesentwurf], tage: dict[date, db.Arbeitstag], unklar: list[str]) -> None:
    jahr = st.selectbox("Steuerjahr", config.verfuegbare_jahre())
    saetze = config.lade_saetze(jahr)
    ergebnis = berechne_jahr([a.reise for a in tage.values() if a.reise],
                             [f for a in tage.values() for f in a.fahrten], jahr, saetze)
    offen = offene_punkte(jahr, entwuerfe, tage, unklar)
    offen += [("Hinweis", h) for h in ergebnis.hinweise]

    a, b, c = st.columns(3)
    a.metric("Fahrten auswärts", euro(ergebnis.summe_reisefahrten))
    b.metric("Verpflegung", euro(ergebnis.summe_verpflegung))
    c.metric("Entfernungspauschale", euro(ergebnis.summe_entfernung))
    if offen:
        st.warning(f"{len(offen)} offene Punkte")
        st.dataframe([{"Tag oder Beleg": x, "Was zu klären ist": y} for x, y in offen], hide_index=True)
    st.download_button("Excel herunterladen", erzeuge_excel(ergebnis, saetze, offen), f"anlage-n-{jahr}.xlsx",
                       type="primary")
    if ergebnis.fahrten:
        st.subheader("Fahrten")
        st.dataframe([{"Datum": f"{f.datum:%d.%m.%Y}", "Art": FAHRTART[f.art], "Ziel": f.ziel,
                       "km": float(f.km), "Betrag": euro(x)} for f, x in ergebnis.fahrten], hide_index=True)
    if ergebnis.verpflegung:
        st.subheader("Verpflegung")
        st.dataframe([{"Datum": f"{t.datum:%d.%m.%Y}", "Art": t.art.value, "Pauschale": euro(t.pauschale),
                       "Kürzung": euro(t.kuerzung), "Erstattung": euro(t.erstattung), "Betrag": euro(t.betrag)}
                      for t in ergebnis.verpflegung], hide_index=True)
    st.caption("Ersetzt keine Steuerberatung.")


# --- Start ---------------------------------------------------------------------

def main() -> None:
    load_dotenv(config.ROOT / ".env")
    st.set_page_config("Fahrtkosten und Diäten", layout="wide")
    st.title("Fahrtkosten und Diäten")
    cfg = config.lade_config()
    if cfg is None:
        st.write("Zum Start brauche ich zwei Angaben. Sie bleiben auf diesem Rechner in `config.yaml`.")
        einrichtung(None)
        return
    with closing(db.verbinde(config.DB_PFAD)) as con:
        liste, unklar = fuehre_zusammen(db.lade_auslesen(con), lambda name, nr: db.finde_adresse(con, name, nr))
        entwuerfe, tage = {e.tag: e for e in liste}, db.lade_tage(con)
        seiten = ["Belege", "Tage prüfen", "Kunden", "Export", "Einstellungen"]
        seite = st.sidebar.radio("Bereich", seiten, key="seite")
        if seite == "Belege":
            seite_belege(con, cfg)
        elif seite == "Tage prüfen":
            seite_tage(con, cfg, entwuerfe, tage)
        elif seite == "Kunden":
            seite_kunden(con)
        elif seite == "Export":
            seite_export(entwuerfe, tage, unklar)
        else:
            einrichtung(cfg)


main()
