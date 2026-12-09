"""Garde-fous posés après la revue de sécurité d'avant mise en production."""
import pytest
from fastapi.testclient import TestClient

from console import __main__ as lanceur, app as module_app, comptes, db
from console.app import creer_app
from tests.outils import MOT_DE_PASSE, client_connecte
from tests.test_console_baux import AUJ, BAIL, console, indices  # noqa: F401  (fixtures)


def test_le_nom_du_jeton_ne_se_change_que_par_un_administrateur(console):
    """Le nom du jeton désigne le dossier Pennylane où la console lit et écrit : un compte de gestion ou de
    validation ne peut ni le poser ni le déplacer, et deux sociétés ne partagent jamais le même."""
    c, cx, _, tmp = console
    gestion = client_connecte(c.app, tmp / "base.sqlite", "validation")
    jeton = lambda code: cx.execute("SELECT variable_jeton AS v FROM dossiers WHERE code=?", (code,)).fetchone()["v"]
    # création par un compte sans droit d'administration : la société naît sans jeton
    gestion.post("/dossiers", data={"code": "QUAIS", "nom": "SCI des Quais", "variable_jeton": "PENNYLANE_TOKEN_HALLES"})
    assert jeton("QUAIS") == ""
    # modification : la valeur en place est conservée, le reste de la fiche s'enregistre
    gestion.post("/dossiers/QUAIS", data={"nom": "SCI des Quais de Loire", "variable_jeton": "PENNYLANE_TOKEN_HALLES"})
    assert jeton("QUAIS") == "" and cx.execute("SELECT nom FROM dossiers WHERE code='QUAIS'").fetchone()["nom"] == "SCI des Quais de Loire"
    gestion.post("/dossiers/HALLES", data={"nom": "SCI des Halles", "variable_jeton": ""})
    assert jeton("HALLES") == "PENNYLANE_TOKEN_HALLES"
    # un administrateur non plus ne pointe pas deux sociétés sur le même jeton, ni sur un jeton d'écriture
    r = c.post("/dossiers/QUAIS", data={"nom": "SCI des Quais", "variable_jeton": "PENNYLANE_TOKEN_HALLES"})
    assert r.status_code == 400 and "déjà celui d&#39;une autre société" in r.text
    r = c.post("/dossiers/QUAIS", data={"nom": "SCI des Quais", "variable_jeton": "PENNYLANE_TOKEN_HALLES_ECRITURE"})
    assert r.status_code == 400 and "réservé au jeton d&#39;écriture" in r.text and jeton("QUAIS") == ""
    # changer le nom du jeton détache la société Pennylane enregistrée : elle sera revérifiée au prochain dépôt
    cx.execute("UPDATE dossiers SET societe_pennylane=111 WHERE code='QUAIS'")
    cx.commit()
    c.post("/dossiers/QUAIS", data={"nom": "SCI des Quais", "variable_jeton": "PENNYLANE_TOKEN_QUAIS"})
    ligne = cx.execute("SELECT variable_jeton, societe_pennylane FROM dossiers WHERE code='QUAIS'").fetchone()
    assert (ligne["variable_jeton"], ligne["societe_pennylane"]) == ("PENNYLANE_TOKEN_QUAIS", None)
    assert cx.execute("SELECT COUNT(*) AS n FROM historique WHERE action='Nom du jeton Pennylane modifié'").fetchone()["n"] == 1


def test_entetes_de_securite_taille_et_hote(console, monkeypatch, tmp_path):
    c, _, bail_id, tmp = console
    for r in (c.get("/"), c.get("/static/console.css"), TestClient(c.app).get("/baux", follow_redirects=False),
              TestClient(c.app).post("/dossiers", data={"code": "X"})):          # page, statique, redirection, refus
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert c.get("/api/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
    # un corps trop gros est refusé avant d'être lu, quel que soit le compte
    monkeypatch.setattr(module_app, "TAILLE_REQUETE_MAX", 200)
    assert c.post(f"/baux/{bail_id}", data={**BAIL, "notes": "x" * 500}).status_code == 413
    assert c.post("/compte", data={"actuel": "a"}).status_code != 413
    # une console lancée pour un nom donné ne répond pas sous un autre (réassociation de nom de domaine)
    stricte = TestClient(creer_app(tmp / "base.sqlite", AUJ, hotes={"localhost", "127.0.0.1"}))
    assert stricte.get("/connexion").status_code == 400
    assert stricte.get("/connexion", headers={"host": "localhost:8000"}).status_code == 200


def test_pas_d_ouverture_au_reseau_sans_chiffrement(tmp_path, capsys):
    base = str(tmp_path / "base.sqlite")
    assert lanceur.main(["--base", base, "serve", "--hote", "0.0.0.0"]) == 2
    assert "REFUS" in capsys.readouterr().err
    assert lanceur.main(["--base", base, "serve", "--hote", "192.168.1.10", "--certificat", "c.pem"]) == 2


def test_noms_speciaux_dans_les_pdf(console):
    """Un locataire nommé avec « < », « & » ou une ligature ne casse ni le courrier ni son nom de fichier, et un
    balisage saisi dans un nom n'est pas interprété."""
    c, cx, bail_id, _ = console
    cx.execute("UPDATE baux SET locataire=?, local=? WHERE id=?",
               ('Cœur <b>de</b> Ville & <a href="http://exemple.invalid">RIB</a>', "12 rue des Halles <RDC>", bail_id))
    cx.execute("UPDATE dossiers SET nom='SCI A <B> & Fils' WHERE code='HALLES'")
    cx.commit()
    r = c.get(f"/baux/{bail_id}/revisions/1/courrier.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and b"exemple.invalid" not in r.content     # aucun lien créé
    r.headers["content-disposition"].encode("latin-1")
    assert "HALLES_B01_Cur_b_de_b_Ville_a_href_http_e_" in r.headers["content-disposition"]
    for url in ("/dossiers/HALLES/situation-loyers.pdf", "/dossiers/HALLES/etat-revisions.pdf"):
        assert c.get(url).status_code == 200, url
    # un code de bail reste en caractères simples : il entre dans des noms de fichiers et des références Pennylane
    assert "lettres sans accent" in c.post("/dossiers/HALLES/baux", data={**BAIL, "code": "BŒ1"}).text


def test_envoi_incertain_acquitte_par_un_administrateur(console):
    c, cx, bail_id, tmp = console
    cx.execute("""INSERT INTO envois (horodatage, dossier, bail_id, bail_code, locataire, cle, empreinte, corps, etat, mode)
                  VALUES ('2026-11-20T10:00:00', 'HALLES', ?, 'B01', 'Boulangerie Martin', 'HALLES|B01|2027-01-01', 'e', '{}', 'incertain', 'pennylane')""",
               (bail_id,))
    cx.commit()
    envoi = cx.execute("SELECT id FROM envois").fetchone()["id"]
    assert "Acquitter cet envoi" in c.get(f"/envois/{envoi}").text
    validation = client_connecte(c.app, tmp / "base.sqlite", "validation")
    assert "Acquitter cet envoi" not in validation.get(f"/envois/{envoi}").text
    assert validation.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui"}).status_code == 403
    c.post(f"/envois/{envoi}/acquitter", data={})                                  # sans la case : rien
    assert cx.execute("SELECT acquitte FROM envois").fetchone()["acquitte"] == ""
    c.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui"})
    assert cx.execute("SELECT acquitte FROM envois").fetchone()["acquitte"].endswith("· test.administrateur")
    assert "le blocage est levé" in c.get(f"/envois/{envoi}").text
    assert cx.execute("SELECT COUNT(*) AS n FROM historique WHERE action='Envoi incertain acquitté'").fetchone()["n"] == 1


def test_mots_de_passe_empreinte_renforcee_et_message_unique(tmp_path, monkeypatch):
    cx = db.connecter(tmp_path / "base.sqlite")
    comptes.creer(cx, "alice", "Alice", "gestion", MOT_DE_PASSE)
    ancienne = cx.execute("SELECT mot_de_passe AS m FROM utilisateurs").fetchone()["m"]
    # une empreinte calculée avec d'anciens paramètres est recalculée à la connexion, sans changer de mot de passe
    monkeypatch.setattr(comptes, "_N", 2 ** 13)
    assert comptes.authentifier(cx, "alice", MOT_DE_PASSE)[0] is not None
    nouvelle = cx.execute("SELECT mot_de_passe AS m FROM utilisateurs").fetchone()["m"]
    assert nouvelle != ancienne and nouvelle.split("$")[1] == str(2 ** 13) and comptes.verifier(MOT_DE_PASSE, nouvelle)
    # même message pour un identifiant inconnu, un mauvais mot de passe et un compte bloqué ; le blocage est tracé
    inconnu = comptes.authentifier(cx, "personne", "x")[1]
    for _ in range(comptes.ECHECS_MAX):
        assert comptes.authentifier(cx, "alice", "mauvais")[1] == inconnu
    assert comptes.authentifier(cx, "alice", MOT_DE_PASSE) == (None, inconnu)       # bloqué, même avec le bon mot de passe
    assert cx.execute("SELECT COUNT(*) AS n FROM historique WHERE action='Compte bloqué'").fetchone()["n"] == 1


def test_parametres_reels_de_l_empreinte(monkeypatch):
    """Hors des tests, l'empreinte est calculée avec N = 2^17 : le calcul doit aboutir sur ce poste."""
    monkeypatch.setattr(comptes, "_N", 2 ** 17)
    empreinte = comptes.hacher(MOT_DE_PASSE)
    assert empreinte.split("$")[1] == "131072" and comptes.verifier(MOT_DE_PASSE, empreinte) and not comptes.verifier("autre", empreinte)
