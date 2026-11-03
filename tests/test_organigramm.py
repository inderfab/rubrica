from fastapi.testclient import TestClient

from db import queries
from web.main import app


def _kontakt(conn, projekt_id, vorname, nachname, firma, funktion="", rolle="", notizen=""):
    kid = queries.create_kontakt(conn, {"vorname": vorname, "nachname": nachname, "firma": firma,
                                         "notizen": notizen, "funktionen": [{"funktion": funktion, "rolle": rolle}] if funktion else []})
    with conn:
        conn.execute("INSERT INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)", (kid, projekt_id))
    return kid


def test_export_seite_hat_organigramm_box(tmp_db):
    r = TestClient(app).get("/export")
    assert r.status_code == 200
    assert "vorschau-link" in r.text


def test_organigramm_seite_und_unbekannter_ordner(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Testprojekt")
    c = TestClient(app)
    assert "Organigramm Testprojekt" in c.get(f"/export/organigramm/{pid}").text
    assert c.get("/export/organigramm/9999", follow_redirects=False).status_code == 303
    assert c.get("/export/organigramm/9999/daten").status_code == 404


def test_daten_enthalten_nur_organigramm_felder(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Testprojekt")
    _kontakt(tmp_db, pid, "Anna", "Muster", "Muster Architekten AG", "291 Architekt/in", "Projektleiterin", notizen="PRIVAT")
    d = TestClient(app).get(f"/export/organigramm/{pid}/daten").json()
    assert d["stand"] is None
    k = d["kontakte"][0]
    assert k["nachname"] == "Muster" and k["im_projekt"] is True
    assert k["funktionen"] == [{"funktion": "291 Architekt/in", "rolle": "Projektleiterin"}]
    assert "PRIVAT" not in str(d)


def test_speichern_und_laden_mit_reihenfolge(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Testprojekt")
    a = _kontakt(tmp_db, pid, "Anna", "Muster", "Muster AG")
    b = _kontakt(tmp_db, pid, "Beat", "Beispiel", "Muster AG")
    stand = {"v": 2, "manuell": {str(a): ["architekt"]}, "reihenfolge": {"architekt": [b, a]}, "ausgeblendet": ["bauphysik"],
             "anzeige": {"firma": True, "rolle": True}, "weitere": False, "texte": {"architekt": {"t": "Text", "pZ": "x"}}}
    c = TestClient(app)
    assert c.put(f"/export/organigramm/{pid}/daten", json={**stand, "texte": {"architekt": {"t": "Text"}}}).json() == {"ok": True}
    geladen = c.get(f"/export/organigramm/{pid}/daten").json()["stand"]
    assert geladen["reihenfolge"]["architekt"] == [b, a]
    assert geladen["manuell"] == {str(a): ["architekt"]} and geladen["ausgeblendet"] == ["bauphysik"]
    assert geladen["anzeige"]["rolle"] is True and geladen["weitere"] is False


def test_ungueltige_daten_werden_abgelehnt(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Emmenhof")
    c = TestClient(app)
    base = {"manuell": {}, "reihenfolge": {}, "anzeige": {}}
    for schlecht in (
        {**base, "reihenfolge": {"architekt": ["x"]}},         # Freitext statt Kontakt-ID
        {**base, "reihenfolge": {"../x": [1]}},                # ungueltiger Schluessel
        {**base, "manuell": {"abc": ["architekt"]}},           # Kontakt-ID muss eine Zahl sein
        {**base, "manuell": {"1": ["Gross Schrift"]}},         # ungueltiger Boxschluessel
        {**base, "ausgeblendet": "x"},
        {**base, "weitere": "ja"},
        {**base, "manuell": []},
        [],
    ):
        assert c.put(f"/export/organigramm/{pid}/daten", json=schlecht).status_code == 400
    assert c.put("/export/organigramm/9999/daten", json=base).status_code == 404


def test_geloeschter_kontakt_bleibt_nicht_im_organigramm(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Testprojekt")
    a = _kontakt(tmp_db, pid, "Anna", "Weg", "X AG")
    c = TestClient(app)
    c.put(f"/export/organigramm/{pid}/daten", json={"manuell": {str(a): ["architekt"]}, "reihenfolge": {"architekt": [a, 4242]}, "anzeige": {}})
    with tmp_db:
        tmp_db.execute("DELETE FROM kontakte WHERE id = ?", (a,))
    d = c.get(f"/export/organigramm/{pid}/daten").json()
    assert d["kontakte"] == []


def test_suche_findet_kontakte_ausserhalb_des_ordners(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Testprojekt")
    queries.create_kontakt(tmp_db, {"vorname": "Dora", "nachname": "Test", "firma": "SUR SCHNEIDER AG"})
    r = TestClient(app).get(f"/export/organigramm/{pid}/suche", params={"q": "test"}).json()
    assert [k["nachname"] for k in r["kontakte"]] == ["Test"]


def test_nur_name_und_funktion_sind_pflicht():
    from web.contacts import _validiere_pflichtfelder
    nur_name_und_funktion = {"vorname": "Anna", "nachname": "Muster", "funktionen": [{"funktion": "Architekt/in", "rolle": ""}]}
    assert _validiere_pflichtfelder(nur_name_und_funktion, []) == {}
    assert _validiere_pflichtfelder({"vorname": "Anna", "nachname": "Muster"}, []) == {"kategorie": True}


def test_funktion_pro_projekt_ueberschreibt_nur_dieses_projekt(tmp_db):
    p1 = queries.get_or_create_projekt(tmp_db, "Projekt A")
    p2 = queries.get_or_create_projekt(tmp_db, "Projekt B")
    kid = _kontakt(tmp_db, p1, "Anna", "Muster", "Muster AG", "291 Architekt/in", "Mitarbeiterin")
    with tmp_db:
        tmp_db.execute("INSERT INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)", (kid, p2))
    c = TestClient(app)
    r = c.put(f"/export/organigramm/{p2}/kontakt/{kid}/funktionen",
              json={"funktionen": [{"funktion": "291 Architekt/in", "rolle": "Projektleiterin"}]}).json()
    assert r["projekt_spezifisch"] is True and r["funktionen"][0]["rolle"] == "Projektleiterin"
    a = c.get(f"/export/organigramm/{p1}/daten").json()["kontakte"][0]
    b = c.get(f"/export/organigramm/{p2}/daten").json()["kontakte"][0]
    assert a["funktionen"][0]["rolle"] == "Mitarbeiterin" and a["projekt_spezifisch"] is False
    assert b["funktionen"][0]["rolle"] == "Projektleiterin"
    # Leere Liste -> zurueck zur Voreinstellung
    r = c.put(f"/export/organigramm/{p2}/kontakt/{kid}/funktionen", json={"funktionen": []}).json()
    assert r["projekt_spezifisch"] is False and r["funktionen"][0]["rolle"] == "Mitarbeiterin"


def test_funktion_pro_projekt_validiert(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Projekt A")
    kid = _kontakt(tmp_db, pid, "Anna", "Muster", "Muster AG")
    c = TestClient(app)
    assert c.put(f"/export/organigramm/{pid}/kontakt/{kid}/funktionen", json={"funktionen": "x"}).status_code == 400
    assert c.put(f"/export/organigramm/{pid}/kontakt/9999/funktionen", json={"funktionen": []}).status_code == 404
    assert c.put(f"/export/organigramm/9999/kontakt/{kid}/funktionen", json={"funktionen": []}).status_code == 404


def test_mitglied_hinzufuegen_macht_kontakt_zum_ordnermitglied(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Projekt A")
    kid = queries.create_kontakt(tmp_db, {"vorname": "Neu", "nachname": "Person", "firma": "X AG"})
    c = TestClient(app)
    assert c.get(f"/export/organigramm/{pid}/daten").json()["kontakte"] == []
    assert c.post(f"/export/organigramm/{pid}/mitglied/{kid}").json() == {"ok": True}
    assert c.post(f"/export/organigramm/{pid}/mitglied/{kid}").json() == {"ok": True}  # idempotent
    d = c.get(f"/export/organigramm/{pid}/daten").json()["kontakte"]
    assert [k["id"] for k in d] == [kid] and d[0]["im_projekt"] is True
    assert c.post(f"/export/organigramm/{pid}/mitglied/9999").status_code == 404
    assert c.post(f"/export/organigramm/9999/mitglied/{kid}").status_code == 404


def test_kontaktformular_speichert_projektfunktion_und_export_nutzt_sie(tmp_db):
    from web.contacts import _parse_kontakt_form
    p1 = queries.get_or_create_projekt(tmp_db, "Projekt A")
    p2 = queries.get_or_create_projekt(tmp_db, "Projekt B")
    kid = _kontakt(tmp_db, p1, "Anna", "Muster", "Muster AG", "294 HLK-Ingenieur/in", "")
    with tmp_db:
        tmp_db.execute("INSERT INTO kontakte_projekte (kontakt_id, projekt_id) VALUES (?, ?)", (kid, p2))

    class Form(dict):
        def getlist(self, k):
            v = self.get(k, [])
            return v if isinstance(v, list) else [v]
    ohne_marker = _parse_kontakt_form(Form(vorname="Anna"))
    assert "projekt_funktionen" not in ohne_marker  # andere Formulare duerfen nichts loeschen
    form = Form(vorname="Anna", nachname="Muster", firma="Muster AG", funktion=["294 HLK-Ingenieur/in"], funktion_rolle=[""],
                pf_marker="1", pf_projekt=[str(p2), str(p1)], pf_funktion=["298.5 Brandschutz", ""], pf_rolle=["Leiter", ""])
    daten = _parse_kontakt_form(form)
    assert daten["projekt_funktionen"] == [{"projekt_id": str(p2), "funktion": "298.5 Brandschutz", "rolle": "Leiter"}]
    queries.update_kontakt(tmp_db, kid, daten)
    k = queries.get_kontakt(tmp_db, kid)
    assert [(f["projekt_name"], f["funktion"]) for f in k["projekt_funktionen"]] == [("Projekt B", "298.5 Brandschutz")]
    assert k["funktionen"][0]["funktion"] == "294 HLK-Ingenieur/in"
    # Export: Projekt B nimmt die projektspezifische, Projekt A und "Alle" die Standardfunktion
    b = queries.wende_projektfunktionen_an(queries.list_kontakte(tmp_db, projekt_id=p2), p2)[0]
    a = queries.wende_projektfunktionen_an(queries.list_kontakte(tmp_db, projekt_id=p1), p1)[0]
    alle = queries.wende_projektfunktionen_an(queries.list_kontakte(tmp_db), None)[0]
    assert b["funktionen"] == [{"funktion": "298.5 Brandschutz", "rolle": "Leiter"}]
    assert a["funktionen"][0]["funktion"] == alle["funktionen"][0]["funktion"] == "294 HLK-Ingenieur/in"
    # Speichern ohne Marker laesst die Projektfunktion stehen
    queries.update_kontakt(tmp_db, kid, {"vorname": "Anna", "nachname": "Muster", "firma": "Muster AG", "funktionen": []})
    assert len(queries.get_kontakt(tmp_db, kid)["projekt_funktionen"]) == 1


def test_bearbeiten_formular_zeigt_projektspezifischen_bereich(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Projekt A")
    kid = _kontakt(tmp_db, pid, "Anna", "Muster", "Muster AG", "291 Architekt/in")
    html = TestClient(app).get(f"/kontakte/{kid}/bearbeiten").text
    assert "Standardfunktion" in html and "Projektspezifische Funktion" in html and 'name="pf_marker"' in html


def test_zwischentext_behaelt_zeilenumbrueche(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "Projekt A")
    c = TestClient(app)
    stand = {"manuell": {}, "reihenfolge": {}, "anzeige": {}, "texte": {"architekt": {"t": "Zeile eins\nZeile zwei"}}}
    assert c.put(f"/export/organigramm/{pid}/daten", json=stand).json() == {"ok": True}
    assert c.get(f"/export/organigramm/{pid}/daten").json()["stand"]["texte"]["architekt"]["t"] == "Zeile eins\nZeile zwei"


def test_seite_enthaelt_kontakt_maske(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "999 Maske")
    html = TestClient(app).get(f"/export/organigramm/{pid}").text
    assert 'id="kontakt-modal-inhalt"' in html


def _listen_kontakt(conn, vorname, nachname, firma, funktion, pid):
    kid = queries.create_kontakt(conn, {"vorname": vorname, "nachname": nachname, "firma": firma,
                                        "funktionen": [{"funktion": funktion, "rolle": ""}]})
    queries.set_kontakt_projekte(conn, kid, [pid])
    return kid


def test_liste_reihenfolge_ausgeblendet_und_pdf(tmp_db):
    pid = queries.get_or_create_projekt(tmp_db, "215 Testprojekt")
    a = _listen_kontakt(tmp_db, "Anna", "Muster", "Alpha AG", "292 Bauingenieur/in", pid)
    b = _listen_kontakt(tmp_db, "Berta", "Beispiel", "Beta AG", "292 Bauingenieur/in", pid)
    c = TestClient(app)
    assert "Export 215 Testprojekt" in c.get(f"/export/liste/{pid}").text
    d = c.get(f"/export/liste/{pid}/daten").json()
    assert [p["id"] for p in d["gruppen"][0]["personen"]] == [a, b]
    r = c.put(f"/export/liste/{pid}/daten", json={"reihenfolge": {"292 Bauingenieur/in": [b, a]},
                                                  "ausgeblendet": [f"{a}|292 Bauingenieur/in"]})
    assert r.status_code == 200
    d = c.get(f"/export/liste/{pid}/daten").json()
    assert [p["id"] for p in d["gruppen"][0]["personen"]] == [b, a]
    assert [p["versteckt"] for p in d["gruppen"][0]["personen"]] == [False, True]
    pdf = c.get(f"/export/liste/{pid}/pdf?dl=1")
    assert pdf.content.startswith(b"%PDF")
    assert "215_Testprojekt_Adressliste.pdf" in pdf.headers["content-disposition"]
    assert c.put(f"/export/liste/{pid}/daten", json={"reihenfolge": {"x": ["a"]}}).status_code == 400
    assert c.get("/export/liste/9999/daten").status_code == 404


def test_liste_sortierung_im_generator():
    kontakte = [{"id": 1, "nachname": "A", "firma": "X", "funktionen": [{"funktion": "292 Bau", "rolle": ""}]},
                {"id": 2, "nachname": "B", "firma": "Y", "funktionen": [{"funktion": "292 Bau", "rolle": ""}]}]
    from export import generator
    ids = lambda **kw: [k["id"] for k in generator._sortiere_fuer_export(kontakte, **kw)]
    assert ids() == [1, 2]
    assert ids(reihenfolge={"292 Bau": [2, 1]}) == [2, 1]
    assert ids(ausgeblendet=["1|292 Bau"]) == [2]
