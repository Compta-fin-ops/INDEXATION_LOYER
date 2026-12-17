"""Le menu suit les tâches : à faire, réindexations, courriers, abonnements, contrôle Pennylane, états.
Loyers des douze prochains mois : seul le connu est retenu."""
import io
from datetime import date
from types import SimpleNamespace

from openpyxl import load_workbook

from console import projection
from indexation_loyer import insee
from tests.test_console_baux import AUJ, BAIL, ILC, console, indices  # noqa: F401  (fixtures)


def _rev(d: date, avant, apres, trimestre="2026-T4", decision="Appliquer"):
    return SimpleNamespace(echeance=SimpleNamespace(date_revision=d, trimestre_reference=trimestre, numero=1),
                           loyer_precedent=avant, loyer_retenu=apres, decision=decision)


def test_projection_a_douze_mois_seul_le_connu_est_retenu():
    bail = {"code": "B01", "indice": "ILC", "loyer_attendu_annuel": 12000.0, "date_effet": "2020-04-01"}
    debut = date(2027, 1, 1)
    # réindexation connue au 01/04/2027 : trois mois à 1 000 €, neuf mois à 1 100 €
    p = projection.projeter(bail, [_rev(date(2027, 4, 1), 12000.0, 13200.0)], AUJ, debut)
    assert p["mois"][:3] == [1000.0] * 3 and p["mois"][3:] == [1100.0] * 9
    assert (p["total"], p["sans"], p["impact"], p["fin"]) == (12900.0, 12000.0, 900.0, 13200.0)
    assert abs(p["impact_pct"] - 0.075) < 1e-9 and not p["non_publiees"]
    # indice non publié : comptée sans hausse, et signalée comme telle
    p = projection.projeter(bail, [_rev(date(2027, 4, 1), 12000.0, None)], AUJ, debut)
    assert (p["total"], p["impact"], p["fin"]) == (12000.0, 0.0, 12000.0) and len(p["non_publiees"]) == 1
    # réindexation en cours de mois : prorata des jours ; sortie du locataire dans la période
    p = projection.projeter(bail, [_rev(date(2027, 4, 16), 12000.0, 13200.0)], AUJ, debut)
    assert p["mois"][3] == round(1000 * 15 / 30 + 1100 * 15 / 30, 2)
    p = projection.projeter({**bail, "date_sortie": "2027-06-30"}, [], AUJ, debut)
    assert p["mois"][5] == 1000.0 and p["mois"][6:] == [0.0] * 6 and p["fin"] == 0.0 and p["impact"] == 0.0
    assert projection.projeter({**bail, "date_sortie": "2026-12-31"}, [], AUJ, debut) is None
    # bail aux valeurs importées : sa prochaine révision et le loyer importé
    importe = {**bail, "date_prochaine_revision": "2027-07-01", "loyer_prochain_annuel": 12600.0}
    assert projection.projeter(importe, [], AUJ, debut)["impact"] == 300.0
    t = projection.totaliser([projection.projeter(importe, [], AUJ, debut), projection.projeter(bail, [], AUJ, debut)])
    assert (t["nb"], t["impact"], t["total"], t["nb_reindexes"]) == (2, 300.0, 24300.0, 1)


def test_etats_pages_et_exports(console, indices):
    c, cx, bail_id, _ = console
    page = c.get("/etats").text
    assert "déc. 2026 à nov. 2027" in page and "non publié</span>" in page and "comptée sans hausse" in page
    # l'indice 2026-T4 publié : la réindexation du 01/04/2027 compte pour huit mois de la période
    insee.ecrire_cache([insee.Observation("ILC", "001532540", t, v, "A", "2026-12-20", "TEST", "2026-12-21")
                        for t, v in {**ILC, "2026-T4": 139.00}.items()], indices)
    page = c.get("/etats?dossier=HALLES&debut=2026-12").text
    assert "non publié</span>" not in page and "Apport des réindexations" in page
    r = c.get("/etats/loyers-12-mois.xlsx?dossier=HALLES&debut=2026-12")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content))["Loyers 12 mois"]
    entete = [x.value for x in ws[1]]
    ligne = dict(zip(entete, [x.value for x in ws[2]]))
    avant, apres = ligne["Loyer annuel en vigueur"], ligne["Loyer annuel en fin de période"]
    assert ligne["Bail"] == "B01" and ligne["Indice publié ?"] == "oui" and apres > avant
    assert abs(ligne["Apport des réindexations"] - round((apres - avant) * 8 / 12, 2)) <= 0.02
    assert ligne["déc. 2026"] == round(avant / 12, 2) and ligne["nov. 2027"] == round(apres / 12, 2)
    r = c.get("/etats/loyers-12-mois.pdf?debut=2026-12")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    for url in ("/etats/situation-loyers.xlsx?dossier=HALLES", "/etats/etat-reindexations.xlsx?dossier=HALLES&annee=2026",
                "/etats/situation-loyers.xlsx", "/etats/etat-reindexations.xlsx?annee=2027"):
        r = c.get(url)
        assert r.status_code == 200 and r.content[:2] == b"PK", url
    ws = load_workbook(io.BytesIO(c.get("/etats/etat-reindexations.xlsx?annee=2026").content)).active
    assert ws["A2"].value == "SCI des Halles" and ws["B2"].value == "B01" and ws["E2"].value.date() == date(2026, 4, 1)
    assert c.get("/etats/loyers-12-mois.csv").status_code == 404 and c.get("/etats/etat-reindexations.xlsx?annee=1990").status_code == 400
    assert c.get("/etats?debut=n'importe").status_code == 200            # date illisible : le mois prochain
    assert "Loyers à douze mois édités" in " ".join(r["action"] for r in cx.execute("SELECT action FROM historique"))


def test_parcours_je_vois_j_agis_je_controle(console, indices):
    """Indice attendu, publié, validé par le bailleur, courrier, puis création : une seule action proposée à chaque étape."""
    c, cx, bail_id, _ = console
    # abonnement en cours jusqu'au 01/03/2027, borné à la réindexation du 01/04/2027
    loyer = cx.execute("SELECT loyer_attendu_annuel FROM baux WHERE id=?", (bail_id,)).fetchone()[0]
    cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, type_regle, intervalle, montant_ht)
                  VALUES (701, 'HALLES', 4242, 'Loyer', 'in_progress', 'awaiting_validation', '2026-04-01', '2027-03-01', 'monthly', 1, ?)""",
               (round((loyer + 1200) / 12, 2),))
    cx.commit()
    corps = lambda url: c.get(url).text.split("</header>")[1]
    # je vois : la ligne attend son indice, aucune action
    accueil = corps("/?horizon=180")
    assert "SCI des Halles" in accueil and "Boulangerie Martin" in accueil and "01/04/2027" in accueil
    assert "Attendre l&#39;indice ILC 2026 T4" in accueil and ">Valider<" not in accueil
    plus_tard = corps("/dossiers/HALLES/abonnements").split('id="plus-tard"')[1].split('id="a-jour"')[0]
    assert "Dès la publication de l&#39;indice ILC 2026 T4" in plus_tard
    # l'indice paraît : en attente de validation du bailleur, et rien d'autre n'est proposé
    insee.ecrire_cache([insee.Observation("ILC", "001532540", t, v, "A", "2026-12-20", "TEST", "2026-12-21")
                        for t, v in {**ILC, "2026-T4": 139.00}.items()], indices)
    accueil = corps("/?horizon=180")
    assert "En attente de validation bailleur" in accueil and f'action="/baux/{bail_id}/validation"' in accueil
    assert "Créer l&#39;abonnement" not in accueil and "Dater comme envoyé" not in accueil
    fiche = corps(f"/baux/{bail_id}")
    cycle = fiche.split("Cycle du bail")[1].split('<div class="deux">')[0]
    assert cycle.index("Réindexation") < cycle.index("Validation du bailleur") < cycle.index("Courrier au locataire") < cycle.index("Abonnement suivant")
    assert "Après validation" in cycle and "Valider</a>" in cycle
    assert "Révision validée par le bailleur" in corps(f"/baux/{bail_id}/abonnement")        # verrou sur la création
    # j'agis : le bailleur valide, l'action suivante est le courrier, puis l'abonnement
    r = c.post(f"/baux/{bail_id}/validation", follow_redirects=False, data={
        "date_revision": "2027-04-01", "decision": "Appliquer", "valide_le": "2026-11-21", "commentaire": "OK confirmé par mail du 21/11", "retour": "/?horizon=180"})
    assert r.status_code == 303 and r.headers["location"].startswith("/?horizon=180&message=")
    accueil = corps("/?horizon=180")
    assert "Validée</span>" in accueil and "le 21/11/2026, test.administrateur" in accueil and "Dater comme envoyé" in accueil
    r = c.post("/courriers", data={"revision": [f"{bail_id}:4"], "envoye_le": "2026-11-22", "retour": "/?horizon=180"}, follow_redirects=False)
    assert r.headers["location"].startswith("/?horizon=180&message=")
    accueil = corps("/?horizon=180")
    assert "Courrier envoyé le 22/11/2026" in accueil and f'href="/baux/{bail_id}/abonnement"' in accueil
    assert "Révision validée par le bailleur" in corps(f"/baux/{bail_id}/abonnement")        # le contrôle est passé au vert
    # je contrôle : le journal garde la validation, l'état annuel aussi ; les écarts sont sur leur page
    journal = corps("/dossiers/HALLES/journal")
    assert "OK confirmé par mail du 21/11" in journal and "saisie par test.administrateur" in journal and "envoyé le 22/11/2026" in journal
    assert "réputée validée" in journal                       # révisions antérieures à la mise en service
    ws = load_workbook(io.BytesIO(c.get("/etats/etat-reindexations.xlsx?dossier=HALLES&annee=2027").content)).active
    ligne = dict(zip([x.value for x in ws[1]], [x.value for x in ws[2]]))
    assert ligne["Validée le"].date() == date(2026, 11, 21) and ligne["Validation saisie par"] == "test.administrateur"
    assert ligne["Commentaire de validation"] == "OK confirmé par mail du 21/11"
    assert c.get("/dossiers/HALLES/etat-revisions.pdf?annee=2027").content.startswith(b"%PDF")
    controle = corps("/controle")
    assert "Par société" in controle and "SCI des Halles" in controle
    assert "Aucun écart" in corps("/controle?type=DOUBLON")


def test_validation_exigee_a_partir_de_la_mise_en_service(console):
    """Une décision saisie comme avant vaut validation ; une révision antérieure à la mise en service est réputée validée."""
    c, cx, bail_id, _ = console
    assert cx.execute("SELECT valeur FROM reglages WHERE cle='validation_depuis'").fetchone()[0] == AUJ.isoformat()
    c.post(f"/baux/{bail_id}/revisions/3", data={"decision": "Geler – sans rattrapage", "commentaire": "accord du gérant"})
    v = cx.execute("SELECT * FROM decisions WHERE bail_id=? AND numero=3", (bail_id,)).fetchone()
    assert (v["valide_le"], v["valide_par"]) == (AUJ.isoformat(), "test.administrateur")
    # dater le courrier ne touche ni à la décision ni à la validation
    c.post(f"/baux/{bail_id}/revisions/3", data={"courrier_le": "2026-11-22"})
    v = cx.execute("SELECT * FROM decisions WHERE bail_id=? AND numero=3", (bail_id,)).fetchone()
    assert (v["decision"], v["commentaire"], v["courrier_le"], v["valide_le"]) == ("Geler – sans rattrapage", "accord du gérant", "2026-11-22", AUJ.isoformat())
    fiche = c.get(f"/baux/{bail_id}").text
    assert "réputée validée" in fiche and "validée le 22/11/2026, saisie par test.administrateur" in fiche


def test_base_d_une_version_anterieure(tmp_path):
    """Une base d'avant la validation s'ouvre : colonnes ajoutées, décisions déjà saisies reprises comme validées."""
    from console import db, simulation
    from console.app import creer_app
    chemin = tmp_path / "ancienne.sqlite"
    cx = db.connecter(chemin)
    simulation.charger_demo(cx, AUJ)
    bail = cx.execute("SELECT id FROM baux LIMIT 1").fetchone()["id"]
    cx.execute("""INSERT INTO decisions (bail_id, numero, decision, commentaire, auteur, horodatage)
                  VALUES (?, 3, 'Geler – sans rattrapage', 'accord du gérant', 'jm', '2026-10-05T10:00:00')""", (bail,))
    cx.execute("ALTER TABLE decisions DROP COLUMN valide_le")
    cx.execute("ALTER TABLE decisions DROP COLUMN valide_par")
    cx.execute("DELETE FROM reglages WHERE cle='validation_depuis'")
    cx.commit()
    cx.close()
    creer_app(chemin, date(2026, 12, 17))
    cx = db.connecter(chemin)
    v = cx.execute("SELECT * FROM decisions").fetchone()
    assert (v["decision"], v["valide_le"], v["valide_par"], v["commentaire"]) == ("Geler – sans rattrapage", "2026-10-05", "jm", "accord du gérant")
    assert cx.execute("SELECT valeur FROM reglages WHERE cle='validation_depuis'").fetchone()[0] == "2026-12-17"
    creer_app(chemin, date(2027, 3, 1))                      # la date de mise en service ne bouge plus ensuite
    assert db.connecter(chemin).execute("SELECT valeur FROM reglages WHERE cle='validation_depuis'").fetchone()[0] == "2026-12-17"


def test_actualiser_releve_aussi_les_indices_insee(tmp_path, indices):
    """« Actualiser » interroge l'INSEE : les valeurs nouvelles vont dans un fichier local, jamais dans le fichier suivi
    par le dépôt ; un échec laisse les indices connus en place et se dit."""
    from console import db, referentiel
    from console.app import creer_app
    from tests.outils import client_connecte
    suivi_avant = indices.read_bytes()
    obs = lambda t, v, jour="2026-12-18": insee.Observation("ILC", "001532540", t, v, "A", jour, "INSEE_SDMX", jour)
    reponses = [lambda: [obs(t, v) for t, v in {**ILC, "2026-T4": 139.00}.items()]]
    app = creer_app(tmp_path / "base.sqlite", AUJ, chemin_indices=indices, releve_insee=lambda: reponses[-1]())
    c = client_connecte(app, tmp_path / "base.sqlite")
    c.post("/dossiers", data={"code": "halles", "nom": "SCI des Halles"})
    c.post("/dossiers/HALLES/baux", data=BAIL)
    assert "Attendre l&#39;indice ILC 2026 T4" in c.get("/?horizon=180").text
    assert c.post("/actions/synchroniser", follow_redirects=False).status_code == 303
    local = referentiel.chemin_indices_locaux(indices)
    assert indices.read_bytes() == suivi_avant                               # le fichier du dépôt n'est pas touché
    assert [(o.periode, o.valeur) for o in insee.lire_cache(local)] == [("2026-T4", 139.0)]      # seule la valeur nouvelle
    page = c.get("/?horizon=180").text
    assert "En attente de validation bailleur" in page and "Attendre l&#39;indice" not in page    # le loyer révisé est calculé
    assert "nouveau, ILC 2026 T4 : 139" in c.get("/indices").text
    cx = db.connecter(tmp_path / "base.sqlite")
    assert cx.execute("SELECT COUNT(*) FROM historique WHERE action='Indices INSEE relevés'").fetchone()[0] == 1
    # second relevé, rien de neuf : rien n'est réécrit
    marque = local.stat().st_mtime_ns
    c.post("/actions/synchroniser")
    assert local.stat().st_mtime_ns == marque and "aucune valeur nouvelle" in c.get("/indices").text
    # INSEE injoignable : message, indices inchangés
    def panne():
        raise RuntimeError("Impossible de joindre l'INSEE")
    reponses.append(panne)
    assert c.post("/actions/synchroniser", follow_redirects=False).status_code == 303
    assert "Relevé des indices INSEE en échec" in c.get("/").text and "En attente de validation bailleur" in c.get("/?horizon=180").text
    # le relevé hebdomadaire apporte ensuite la même valeur par le dépôt, plus récente : c'est elle qui est lue
    insee.ecrire_cache([obs(t, v, "2026-12-21") for t, v in {**ILC, "2026-T4": 139.00}.items()], indices)
    lue = next(o for o in referentiel.lire_indices(indices) if o.periode == "2026-T4")
    assert (lue.valeur, lue.date_extraction) == (139.0, "2026-12-21")
    # sans fonction de relevé (tests, démonstration), « Actualiser » ne relit que Pennylane
    sans = creer_app(tmp_path / "autre.sqlite", AUJ, chemin_indices=indices)
    assert client_connecte(sans, tmp_path / "autre.sqlite").post("/actions/synchroniser", follow_redirects=False).status_code == 303
