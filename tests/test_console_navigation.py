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


def test_a_faire_abonnements_controle_et_cycle_du_bail(console):
    c, cx, bail_id, _ = console
    accueil = c.get("/").text
    for texte in ("Courriers à envoyer", "Abonnements à créer", "Écarts avec Pennylane", "Indices attendus", "Prochaines réindexations"):
        assert texte in accueil
    # sans abonnement dans Pennylane, le bail est à créer, et le contrôle le signale comme bloquant
    abonnements = c.get("/abonnements").text
    bloques = abonnements.split('id="bloques"')[1].split('id="plus-tard"')[0]       # base sans jeton d'écriture : bloqué, et dit pourquoi
    assert 'Bloqués <span class="compteur">1</span>' in abonnements and "Boulangerie Martin" in bloques and "Aucun jeton d&#39;écriture" in bloques
    controle = c.get("/controle").text
    assert "Bail sans abonnement" in controle and "bloquant(s)" in controle
    assert "Aucun écart" in c.get("/controle?type=DOUBLON").text
    # abonnement en cours jusqu'au 31/03/2027, borné à la réindexation : rien à créer avant l'indice 2026-T4
    cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, type_regle, intervalle, montant_ht)
                  VALUES (701, 'HALLES', 4242, 'Loyer', 'in_progress', 'awaiting_validation', '2026-04-01', '2027-03-01', 'monthly', 1, ?)""",
               (round((cx.execute("SELECT loyer_attendu_annuel FROM baux WHERE id=?", (bail_id,)).fetchone()[0] + 1200) / 12, 2),))
    cx.commit()
    abonnements = c.get("/abonnements").text
    plus_tard = abonnements.split('id="plus-tard"')[1].split('id="a-jour"')[0]
    assert "Boulangerie Martin" in plus_tard and "Dès la publication de l&#39;indice ILC 2026 T4" in plus_tard and "01/04/2027" in plus_tard
    fiche = c.get(f"/baux/{bail_id}").text
    cycle = fiche.split("Cycle du bail")[1].split('<div class="deux">')[0]
    assert "Indice attendu" in cycle and "Après l&#39;indice" in cycle and "Le saisir" in cycle
