"""Dépôt de garantie : nombre de mois, réajustement avec le loyer, montant détenu, complément à appeler."""
import re
from datetime import date

from console import garantie as g
from tests.test_console_lot import PARAMETRES, base   # noqa: F401  (fixture)

BAIL = {"id": 1, "code": "B01", "locataire": "L", "type_bail": "Commercial", "periodicite": "Mensuelle",
        "loyer_initial_annuel": 24000.0, "loyer_attendu_annuel": 26400.0}


def test_regles_de_calcul():
    assert g.montant(3, 24000) == 6000.0 and g.montant(None, 24000) is None and g.mois_lisible(1.5) == "1,5 mois"
    assert g.situation(BAIL) is None                                          # le bail ne dit rien du dépôt
    # fixe : le dû est le détenu, à défaut N mois du loyer initial ; rien à appeler à la révision
    fixe = g.situation({**BAIL, "depot_mois": 3, "depot_reajustement": "non"})
    assert (fixe["du"], fixe["detenu"], fixe["ecart"]) == (6000.0, None, None)
    assert g.pour_revision({**BAIL, "depot_mois": 3, "depot_reajustement": "non"}, 24000, 26400, date(2026, 4, 1)) is None
    # réajusté : N mois du loyer en vigueur ; complément = dû − détenu
    s = g.situation({**BAIL, "depot_mois": 3, "depot_reajustement": "hausse", "depot_detenu": 6000.0, "depot_detenu_date": "2023-04-01"})
    assert (s["du"], s["ecart"]) == (6600.0, 600.0)
    # hausse seulement : une baisse du loyer ne diminue pas le dépôt
    baisse = {**BAIL, "loyer_attendu_annuel": 22000.0, "depot_mois": 3, "depot_detenu": 6000.0}
    assert g.situation({**baisse, "depot_reajustement": "hausse"})["ecart"] == 0.0
    assert g.situation({**baisse, "depot_reajustement": "hausse_baisse"})["ecart"] == -500.0
    # écart d'arrondi : rien à appeler
    assert g.situation({**BAIL, "depot_mois": 3, "depot_reajustement": "hausse", "depot_detenu": 6599.5})["ecart"] == 0.0
    # prochaine révision au loyer connu
    p = g.situation({**BAIL, "depot_mois": 3, "depot_reajustement": "hausse", "depot_detenu": 6600.0,
                     "date_prochaine_revision": "2027-04-01", "loyer_prochain_annuel": 27600.0})["prochain"]
    assert p == {"date": "2027-04-01", "du": 6900.0, "ecart": 300.0}
    # plus de deux termes, bail commercial mensuel : la note sur les intérêts s'affiche
    assert g.situation({**BAIL, "depot_mois": 3})["deux_termes"] and not g.situation({**BAIL, "depot_mois": 3, "periodicite": "Trimestrielle"})["deux_termes"]


def test_ce_que_dit_le_courrier_d_une_revision():
    reajuste = {**BAIL, "depot_mois": 3, "depot_reajustement": "hausse_baisse"}
    assert g.pour_revision(reajuste, 24000, 26400, date(2026, 4, 1)) == {"avant": 6000.0, "apres": 6600.0, "ecart": 600.0, "mois": 3}
    # le détenu constaté avant la révision sert de point de départ : un complément oublié est rattrapé
    avec = {**reajuste, "depot_detenu": 5000.0, "depot_detenu_date": "2025-01-01"}
    assert g.pour_revision(avec, 24000, 26400, date(2026, 4, 1))["ecart"] == 1600.0
    # constaté après la révision : le courrier repart de N mois de l'ancien loyer
    apres = {**reajuste, "depot_detenu": 6600.0, "depot_detenu_date": "2026-05-01"}
    assert g.pour_revision(apres, 24000, 26400, date(2026, 4, 1))["ecart"] == 600.0
    assert g.pour_revision(reajuste, 26400, 24000, date(2026, 4, 1))["ecart"] == -600.0
    assert g.pour_revision({**reajuste, "depot_reajustement": "hausse"}, 26400, 24000, date(2026, 4, 1)) is None
    assert g.pour_revision(reajuste, 24000, None, date(2026, 4, 1)) is None          # indice non publié


def test_lecture_de_la_regle_saisie():
    assert [g.lire_reajustement(x) for x in ("", "Non", "Hausse", "hausse et baisse", "Réajusté à la hausse seulement", "hausse_baisse")] == [
        "non", "non", "hausse", "hausse_baisse", "hausse", "hausse_baisse"]
    assert g.lire_reajustement("parfois") == "parfois"                              # signalée par la validation


def _form(c, bail_id=1, **depot):
    page = c.get(f"/baux/{bail_id}/modifier").text
    champs = dict(re.findall(r'<input[^>]*name="([a-z_]+)"[^>]*value="([^"]*)"', page))
    for nom in ("type_bail", "periodicite", "indice", "methode", "tva_pct", "periodicite_revision_ans"):
        m = re.search(rf'<select name="{nom}">.*?<option value="([^"]*)" selected', page, re.S)
        if m:
            champs[nom] = m.group(1)
    champs.update(depot)
    return c.post(f"/baux/{bail_id}", data=champs, follow_redirects=False)


def test_saisie_constat_et_suivi_dans_la_console(base):
    _, c, cx, _ = base(True, PARAMETRES)
    assert "Aucun dépôt de garantie renseigné" in c.get("/baux/1").text
    # réajusté sans nombre de mois, ou bail d'habitation réajusté : refusé
    assert "indiquer le nombre de mois" in _form(c, depot_reajustement="hausse").text
    r = _form(c, depot_mois="3", depot_reajustement="hausse", type_bail="Habitation")
    assert r.status_code == 400 and "article 22" in r.text
    # 3 mois, réajusté, 6 000 € reçus à la prise d'effet : le loyer a été révisé depuis, un complément est dû
    assert _form(c, depot_mois="3", depot_reajustement="Hausse", depot_detenu="6000", depot_detenu_date="2023-04-01").status_code == 303
    b = dict(cx.execute("SELECT depot_mois, depot_reajustement, depot_detenu FROM baux WHERE id=1").fetchone())
    assert b == {"depot_mois": 3.0, "depot_reajustement": "hausse", "depot_detenu": 6000.0}
    page = c.get("/baux/1").text
    assert "Complément à appeler" in page and "Complément de dépôt de garantie à appeler" in page and "L.145-40" in page
    # la société totalise ; la liste des baux n'en fait pas un état à régulariser
    societe = c.get("/dossiers/HALLES").text
    assert "Dépôts de garantie" in societe and "Compléments à appeler" in societe
    # constat du versement : le détenu est mis à jour, tracé, et le complément disparaît
    complement = re.search(r'name="montant" inputmode="decimal" value="([0-9,]+)"', page).group(1)
    r = c.post("/baux/1/depot", data={"sens": "versement", "montant": complement, "date": "2026-11-20", "commentaire": "virement"},
               follow_redirects=False)
    assert r.status_code == 303
    detenu = cx.execute("SELECT depot_detenu, depot_detenu_date FROM baux WHERE id=1").fetchone()
    assert detenu[1] == "2026-11-20" and abs(detenu[0] - 6000 - float(complement.replace(",", "."))) < 0.01
    page = c.get("/baux/1").text
    assert "Complément à appeler" not in page and "versement reçu le 20/11/2026" in page
    # garde-fous : date future, restitution supérieure au détenu
    assert "date future" in c.get(c.post("/baux/1/depot", data={"sens": "versement", "montant": "10", "date": "2027-01-01"},
                                         follow_redirects=False).headers["location"]).text
    assert "dépasse le montant détenu" in c.get(c.post("/baux/1/depot", data={"sens": "restitution", "montant": "999999", "date": "2026-11-20"},
                                                      follow_redirects=False).headers["location"]).text


def test_courrier_et_situation_disent_le_depot(base, monkeypatch):
    _, c, cx, _ = base(True, PARAMETRES)
    _form(c, depot_mois="3", depot_reajustement="hausse_baisse")
    from indexation_loyer import courriers
    textes = []
    vrai = courriers.Paragraph
    monkeypatch.setattr(courriers, "Paragraph", lambda texte, *a, **k: (textes.append(str(texte)), vrai(texte, *a, **k))[1])
    pdf = c.get("/baux/1/revisions/3/courrier.pdf")
    assert pdf.status_code == 200 and len(re.findall(rb"/Type\s*/Page[^s]", pdf.content)) == 1
    phrase = next(t for t in textes if "dépôt de garantie" in t)
    assert "égal à 3 mois de loyer" in phrase and "complément de" in phrase
    situation = c.get("/dossiers/HALLES/situation-loyers.pdf")
    assert situation.status_code == 200 and situation.content.startswith(b"%PDF")


def test_import_en_lot_avec_depot(tmp_path):
    from console import db, import_tableur
    lignes = [{"n": 2, "dossier": "HALLES", "nom": "SCI des Halles", "locataire": "Boulangerie", "local": "12 rue des Halles",
               "date_effet": "2023-04-01", "loyer_initial_annuel": "24000", "depot_mois": "3", "depot_reajustement": "Hausse et baisse",
               "depot_detenu": "6000", "depot_detenu_date": "01/04/2023"},
              {"n": 3, "dossier": "HALLES", "locataire": "Logement", "local": "Appartement", "type_bail": "Habitation", "indice": "IRL",
               "date_effet": "2023-04-01", "loyer_initial_annuel": "9600", "depot_mois": "1", "depot_reajustement": "Hausse"}]
    analyse = import_tableur.analyser(db.connecter(tmp_path / "b.sqlite"), lignes, {}, date(2026, 11, 22))
    assert analyse["lignes"][0]["etat"] == "creer" and analyse["lignes"][0]["valeurs"]["depot_reajustement"] == "hausse_baisse"
    assert analyse["lignes"][0]["valeurs"]["depot_detenu_date"] == "2023-04-01"
    assert analyse["lignes"][1]["etat"] == "erreur" and any("article 22" in e for e in analyse["lignes"][1]["erreurs"])
