"""Loyer convenu : la référence est le loyer facturé, pas celui du bail. Les constats liés au bail s'éteignent, la facturation reste contrôlée."""
import copy
import io
from datetime import date

from openpyxl import load_workbook

from console import convenu, depot
from tests.outils import client_connecte
from tests.test_console_lot import ANCIEN, AUJ, PARAMETRES, _abonnement, _corps, base  # noqa: F401

RETENIR = {"acte": "retenir", "motif": "bail_a_jour", "revue": "2027-11-20", "commentaire": "avenant à signer"}


def _ecarts(c, bail_id=1):
    return {e["type"]: e for e in c.get("/api/ecarts").json() if e["bail_id"] == bail_id}


def _message(r) -> str:
    from urllib.parse import parse_qs, urlsplit
    q = parse_qs(urlsplit(r.headers["location"]).query)
    return (q.get("message") or q.get("erreur") or [""])[0]


def _poster(c, url, **data):
    return c.post(url, data=data, follow_redirects=False)


def test_retenir_le_facture_eteint_le_bail_pas_le_controle(base):
    _, c, cx, _ = base(True, PARAMETRES)
    avant = dict(cx.execute("SELECT * FROM baux WHERE id=1").fetchone())
    assert _ecarts(c)["REVISION_NON_REPERCUTEE"]["gravite"] == "bloquant"
    fiche = c.get("/baux/1").text
    assert "Retenir le loyer facturé" in fiche and "ou retenir le loyer facturé" in fiche
    r = _poster(c, "/baux/1/convenu", **RETENIR)
    assert "loyer convenu retenu" in _message(r)
    e = _ecarts(c)
    assert not {"REVISION_NON_REPERCUTEE", "MONTANT", "NON_BORNE", "INDICE_ATTENDU"} & set(e)
    assert e["LOYER_CONVENU"]["gravite"] == "info" and "non facturés par an" in e["LOYER_CONVENU"]["detail"]
    assert dict(cx.execute("SELECT * FROM baux WHERE id=1").fetchone()) == avant                     # le bail n'est pas touché
    ligne = cx.execute("SELECT * FROM loyers_convenus").fetchone()
    assert (ligne["loyer"], ligne["charges"], ligne["autres"], ligne["auteur"]) == (25761.24, 1200.0, 0.0, "test.administrateur")
    # ni révision, ni courrier, ni rappel ; décider d'une révision est refusé
    assert "suspendues" in _message(_poster(c, "/baux/1/validation", date_revision="2027-04-01", decision="Appliquer", valide_le="2026-11-20", commentaire="x"))
    assert "suspendues" in _message(_poster(c, "/baux/1/revisions/3", decision="Geler – sans rattrapage"))
    assert c.get("/baux/1/revisions/3/courrier.pdf").status_code == 409
    assert "Boulangerie" not in c.get("/indices").text.split("</header>")[1]
    fiche = c.get("/baux/1").text
    assert "Suspendues" in fiche and "En attente de validation" not in fiche and "Loyer du bail, pour mémoire" in fiche
    # la facturation, elle, reste contrôlée : un autre montant dans Pennylane redevient un écart
    cx.execute("UPDATE abonnements SET montant_ht=2000 WHERE id=700")
    cx.commit()
    assert _ecarts(c)["MONTANT"]["titre"].endswith("du loyer convenu")
    cx.execute("UPDATE abonnements SET statut='finished', fin='2026-11-01' WHERE id=700")
    cx.commit()
    assert _ecarts(c)["TERME_ECHU"]["gravite"] == "bloquant"


def test_la_creation_reconduit_les_lignes_au_loyer_convenu(base):
    p = copy.deepcopy(PARAMETRES)
    p["lignes"].append({**p["lignes"][1], "label": "Taxe foncière", "prix": "50.00", "montant_ht": 50.0})
    p["mention"] = "Loyer de base. Prochaine ré-indexation annuelle au 01/04/2027."
    _, c, cx, _ = base(True, p)
    cx.execute("UPDATE abonnements SET montant_ht=2296.77 WHERE id=700")
    cx.commit()
    _poster(c, "/baux/1/convenu", **RETENIR)
    assert cx.execute("SELECT autres FROM loyers_convenus").fetchone()[0] == 600.0
    assert "MONTANT" not in _ecarts(c)                    # la troisième ligne est comptée
    page = c.get("/baux/1/abonnement").text
    corps = _corps(page, "billing_subscriptions")
    lignes = corps["customer_invoice_data"]["invoice_lines"]
    assert [l["raw_currency_unit_price"] for l in lignes] == ["2146.77", "100.00", "50.00"]
    assert corps["recurring_rule"]["count"] == 12 and "loyer convenu" in corps["label"]
    assert corps["customer_invoice_data"]["special_mention"] == p["mention"]        # mention conservée, et signalée
    assert "Mention de la facture à relire" in page and "sans clause d" not in page
    assert "Création impossible" not in page
    r = c.post("/baux/1/abonnement", data={"empreinte": page.split('name="empreinte" value="')[1].split('"')[0], "confirmation": "B01"}, follow_redirects=False)
    assert r.headers["location"].startswith("/envois/")


def test_point_annuel_puis_creation(base):
    _, c, cx, chemin = base(True, PARAMETRES)
    _poster(c, "/baux/1/convenu", **{**RETENIR, "revue": "2026-12-20"})             # un point tout proche
    assert _ecarts(c)["POINT_ANNUEL"]["gravite"] == "a_traiter"
    accueil = c.get("/").text
    assert "point(s) annuel(s) à faire" in accueil and "Faire le point" in c.get("/?action=point").text
    assert "Point annuel fait sur le loyer convenu" in c.get("/baux/1/abonnement").text and "Création impossible" in c.get("/baux/1/abonnement").text
    for url in ("/societes", "/controle", "/dossiers/HALLES/abonnements", "/dossiers/HALLES/revisions", "/dossiers/HALLES", "/dossiers/HALLES/journal"):
        assert c.get(url).status_code == 200, url
    r = _poster(c, "/baux/1/convenu", acte="reconduire", revue="2027-12-20", commentaire="vu avec le gérant", retour="/?action=point")
    assert r.headers["location"].startswith("/?action=point&message=")
    assert "POINT_ANNUEL" not in _ecarts(c) and "Création impossible" not in c.get("/baux/1/abonnement").text
    h = convenu.historique(cx, 1)
    assert len(h) == 2 and h[1]["clos_le"] == AUJ.isoformat() and h[0]["clos_le"] is None and h[0]["motif"] == "bail_a_jour"
    journal = c.get("/dossiers/HALLES/journal").text
    assert "loyer convenu" in journal and "vu avec le gérant" in journal
    # un point dépassé reste visible, sans abonnement à créer
    cx.execute("UPDATE loyers_convenus SET revue='2026-01-01' WHERE clos_le IS NULL")
    cx.execute("UPDATE abonnements SET fin=NULL WHERE id=700")
    cx.commit()
    assert "Faire le point" in c.get("/").text


def test_nouveau_montant_a_venir(base):
    _, c, cx, _ = base(True, PARAMETRES)
    assert "pas de loyer convenu" in _message(_poster(c, "/baux/1/convenu", acte="nouveau", loyer="2200"))
    _poster(c, "/baux/1/convenu", **RETENIR)
    r = _poster(c, "/baux/1/convenu", acte="nouveau", loyer="2 200,00", depuis="2027-01-01", revue="2027-11-20")
    assert "à compter du 01/01/2027" in _message(r)
    e = _ecarts(c)
    assert "MONTANT" not in e and "NON_BORNE" not in e     # l'abonnement en cours finit avant : l'ancien montant reste juste
    prix = _corps(c.get("/baux/1/abonnement").text, "billing_subscriptions")["customer_invoice_data"]["invoice_lines"]
    assert [l["raw_currency_unit_price"] for l in prix] == ["2200.00", "100.00"]
    cx.execute("UPDATE abonnements SET fin='2027-03-01' WHERE id=700")
    cx.commit()
    assert "nouveau loyer" in _ecarts(c)["NON_BORNE"]["titre"]
    # l'abonnement suivant, déjà créé au nouveau montant, est conforme
    cx.execute("UPDATE abonnements SET fin='2026-12-01' WHERE id=700")
    cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, type_regle, intervalle, montant_ht)
                  VALUES (710, 'HALLES', 4242, 'x', 'not_started', 'awaiting_validation', '2027-01-01', '2027-12-01', 'monthly', 1, 2300)""")
    cx.commit()
    assert not {"MONTANT", "MONTANT_SUIVANT", "CONTINUITE"} & set(_ecarts(c))
    # le jour venu, le nouveau montant devient la référence sans aucun geste
    b = depot.charger(cx, "HALLES", date(2027, 1, 2))[0]["baux"][0]
    assert b["loyer_attendu_annuel"] == 26400.0


def test_saisies_refusees(base):
    _app, c, cx, _chemin = base(True, PARAMETRES)
    for champs in ({"motif": ""}, {"revue": "2026-11-01"}, {"revue": "2035-01-01"}, {"total": "1"}, {"acte": "autre"}):
        assert _message(_poster(c, "/baux/1/convenu", **{**RETENIR, **champs})).startswith("Loyer convenu refusé"), champs
    _poster(c, "/baux/1/convenu", **RETENIR)
    for champs in ({"loyer": ""}, {"loyer": "abc"}, {"loyer": "0"}, {"loyer": "10", "depuis": "2028-01-01"}):
        assert _message(_poster(c, "/baux/1/convenu", acte="nouveau", revue="2027-11-20", **champs)).startswith("Loyer convenu refusé"), champs
    assert cx.execute("SELECT COUNT(*) FROM loyers_convenus").fetchone()[0] == 1
    assert client_connecte(_app, _chemin, "lecture").post("/baux/1/convenu", data=RETENIR).status_code == 403


def test_revenir_au_bail(base):
    _, c, cx, _ = base(True, PARAMETRES)
    # une révision déjà décidée, dont le numéro va changer avec le point de reprise
    _poster(c, "/baux/1/revisions/3", decision="Appliquer", commentaire="ok")
    _poster(c, "/baux/1/convenu", **RETENIR)
    fiche = c.get("/baux/1").text
    assert 'name="reprise_date" value="2026-04-01"' in fiche and 'name="reprise_trimestre" value="2025-T4"' in fiche
    assert "refusé" in _message(_poster(c, "/baux/1/convenu/fin", base="reprise", reprise_date="2026-04-01"))
    assert "à venir" in _message(_poster(c, "/baux/1/convenu/fin", base="reprise", reprise_date="2027-04-01", reprise_loyer_annuel="25761,24", reprise_trimestre="2025-T4"))
    r = _poster(c, "/baux/1/convenu/fin", base="reprise", reprise_date="2026-04-01", reprise_loyer_annuel="25761,24", reprise_trimestre="2025-T4")
    assert "il repart du loyer" in _message(r)
    assert not {"REVISION_NON_REPERCUTEE", "MONTANT", "LOYER_CONVENU"} & set(_ecarts(c))              # aucun rappel sur le passé
    assert "01/04/2027" in c.get("/baux/1").text
    # la décision de 2026 ne doit pas valider la révision de 2027, devenue n° 1
    assert [r["numero"] for r in cx.execute("SELECT numero FROM decisions WHERE bail_id=1")] == [-date(2026, 4, 1).toordinal()]
    assert cx.execute("SELECT clos_le FROM loyers_convenus").fetchone()[0] == AUJ.isoformat()
    # deuxième voie : le loyer du bail tel quel, avec tout ce qu'il réclame
    _poster(c, "/baux/2/convenu", **RETENIR)
    assert "loyer calculé" in _message(_poster(c, "/baux/2/convenu/fin", base="bail"))
    assert not cx.execute("SELECT 1 FROM loyers_convenus WHERE clos_le IS NULL").fetchone()


def test_suivre_sans_bail(base):
    _, c, cx, _ = base(True, PARAMETRES)
    _abonnement(cx, 720, 5555, 350.0)
    assert "/dossiers/HALLES/sans-bail/720" in c.get("/controle").text and "/dossiers/HALLES/sans-bail/720" in c.get("/dossiers/HALLES").text
    page = c.get("/dossiers/HALLES/sans-bail/720").text
    assert "4 200,00" in page.replace("\u202f", " ") or "4\u202f200,00" in page
    champs = {"locataire": "Parking Dupré", "local": "Place n° 7", "date_effet": "2024-01-01", "revue": "2027-11-20"}
    assert "choisir le taux" in c.post("/dossiers/HALLES/sans-bail/720", data=champs).text                 # lignes non lues : TVA jamais supposée
    assert cx.execute("SELECT COUNT(*) FROM baux").fetchone()[0] == 2
    r = _poster(c, "/dossiers/HALLES/sans-bail/720", **champs, tva_pct="20")
    bail_id = int(r.headers["location"].split("/baux/")[1].split("?")[0])
    b = cx.execute("SELECT * FROM baux WHERE id=?", (bail_id,)).fetchone()
    assert (b["code"], b["subscription_id"], b["customer_id"], b["indice"], b["loyer_initial_annuel"]) == ("B03", 720, 5555, "Sans indexation", 4200.0)
    e = _ecarts(c, bail_id)
    assert set(e) <= {"LOYER_CONVENU", "RENOUVELLEMENT"} and not [x for x in c.get("/api/ecarts").json() if x["type"] == "ORPHELIN"]
    assert "Une fois le bail signé" in c.get(f"/baux/{bail_id}").text
    assert c.get("/dossiers/HALLES/sans-bail/720").status_code == 404              # déjà suivi
    assert c.get("/dossiers/HALLES/sans-bail/999").status_code == 404


def test_etats_et_controle(base):
    _, c, cx, _ = base(True, PARAMETRES)
    _poster(c, "/baux/1/convenu", **RETENIR)
    controle = c.get("/controle").text
    assert "Loyers convenus, hors bail" in controle and "avenant à signer" in controle
    wb = load_workbook(io.BytesIO(c.get("/etats/situation-loyers.xlsx?dossier=HALLES").content))
    l = [x.value for x in wb["Loyers convenus"][2]]
    assert l[4] == "Bail à mettre à jour" and l[7] == 25761.24 and abs(l[8] - (26140.11 - 25761.24)) < 0.02
    ws = load_workbook(io.BytesIO(c.get("/etats/etat-reindexations.xlsx?dossier=HALLES&annee=2026").content)).active
    entete = [x.value for x in ws[1]]
    b01 = next(dict(zip(entete, [x.value for x in r])) for r in ws.iter_rows(min_row=2) if r[1].value == "B01")
    assert b01["Suite donnée"] == "Loyer convenu, hors indexation" and b01["Loyer annuel au 31 décembre"] == 25761.24
    for url in ("/dossiers/HALLES/situation-loyers.pdf", "/dossiers/HALLES/etat-revisions.pdf?annee=2026", "/etats/loyers-12-mois.pdf", "/etats/loyers-12-mois.xlsx", "/etats"):
        assert c.get(url).status_code == 200, url
    b = depot.charger(cx, "HALLES", AUJ)[0]["baux"][0]
    assert b["convenu"]["indice_bail"] == "ILC" and b["indice"] == "Sans indexation"


def test_modifier_le_calendrier_deplace_les_validations(base):
    """Même hors loyer convenu : changer la reprise d'un bail ne doit pas faire passer une révision pour validée."""
    _, c, cx, _ = base(True)
    from tests.test_console_lot import BAIL
    _poster(c, "/baux/1/revisions/3", decision="Appliquer", commentaire="ok")
    c.post("/baux/1", data={**BAIL, "reprise_date": "2025-04-01", "reprise_loyer_annuel": "25000", "reprise_trimestre": "2024-T4"})
    assert [r["numero"] for r in cx.execute("SELECT numero FROM decisions WHERE bail_id=1")] == [1]      # avril 2026 est maintenant la première
    c.post("/baux/1", data=BAIL)
    assert [r["numero"] for r in cx.execute("SELECT numero FROM decisions WHERE bail_id=1")] == [3]


def test_un_bail_importe_peut_revenir_a_son_loyer(tmp_path):
    """Bail aux valeurs importées, que la console ne recalcule pas : ni piégé hors de son bail, ni modifié en silence."""
    from console import db, simulation
    from console.app import creer_app
    chemin = tmp_path / "demo.sqlite"
    cx = db.connecter(chemin)
    simulation.charger_demo(cx, AUJ)
    c = client_connecte(creer_app(chemin, AUJ), chemin)
    i = next(e["bail_id"] for e in c.get("/api/ecarts").json() if e["type"] == "REVISION_NON_REPERCUTEE")
    _poster(c, f"/baux/{i}/convenu", **RETENIR)
    assert "REVISION_NON_REPERCUTEE" not in _ecarts(c, i)
    fiche = c.get(f"/baux/{i}").text
    assert 'name="reprise_date"' in fiche and "Le loyer calculé du bail" in fiche
    _poster(c, f"/baux/{i}/convenu/fin", base="bail")
    assert "REVISION_NON_REPERCUTEE" in _ecarts(c, i)
