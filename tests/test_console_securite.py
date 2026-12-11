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


# ------------------------------------------------------------------ archiver et supprimer un bail
def test_archiver_un_bail_le_sort_du_suivi_sans_rien_effacer(console):
    c, cx, bail_id, tmp = console
    cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, type_regle, intervalle, montant_ht)
                  VALUES (700, 'HALLES', 4242, 'Loyer', 'in_progress', 'awaiting_validation', '2026-04-01', NULL, 'monthly', 1, 2000)""")
    cx.execute("INSERT INTO decisions (bail_id, numero, decision, commentaire) VALUES (?, 1, 'Appliquer', 'vu')", (bail_id,))
    cx.commit()
    c.post(f"/baux/{bail_id}/pieces", data={"nature": "Bail"}, files={"fichier": ("bail.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n", "application/pdf")})
    gestion = client_connecte(c.app, tmp / "base.sqlite", "gestion")
    assert gestion.post(f"/baux/{bail_id}/archiver", data={"motif": "essai"}).status_code == 403          # validation au moins
    assert "indiquer le motif" in c.post(f"/baux/{bail_id}/archiver", data={"motif": " "}).text
    assert "Boulangerie Martin" in c.get("/baux").text and "à créer" in c.get("/?etape=creer").text.lower()
    r = c.post(f"/baux/{bail_id}/archiver", data={"motif": "Locataire parti"})
    assert "Bail archivé le" in r.text and "Motif : Locataire parti" in r.text and "Désarchiver le bail" in r.text
    # rien n'est effacé : fiche, décision, pièce, historique
    assert cx.execute("SELECT COUNT(*) AS n FROM decisions").fetchone()["n"] == 1 and cx.execute("SELECT COUNT(*) AS n FROM pieces").fetchone()["n"] == 1
    assert cx.execute("SELECT COUNT(*) AS n FROM historique WHERE action='Bail archivé'").fetchone()["n"] == 1
    # il sort de toutes les listes et de toutes les propositions
    for url in ("/baux", "/", "/?etape=creer", "/?etape=indice", "/indices", "/dossiers/HALLES/clients"):
        page = c.get(url).text
        assert f'/baux/{bail_id}"' not in page and f'/baux/{bail_id}/' not in page and f'name="bail_{bail_id}"' not in page, url
    assert c.get("/api/synthese").json()["nb_baux"] == 0
    for url in ("/dossiers/HALLES/situation-loyers.pdf", "/dossiers/HALLES/etat-revisions.pdf"):
        assert c.get(url).status_code in (200, 404), url           # plus aucun bail suivi : rien à éditer, mais pas d'erreur
    societe = c.get("/dossiers/HALLES").text
    assert "1 bail/baux archivé(s)" in societe and f'href="/baux/{bail_id}"' in societe
    # contrôle : son abonnement tourne encore dans Pennylane, la console le dit au lieu de proposer de recréer le bail
    assert "Abonnement n° 700 encore actif pour le bail archivé B01" in societe and "Créer le bail à partir de cet abonnement" not in societe
    # consultation seule : ni modification, ni décision, ni pièce, ni création
    assert c.get(f"/baux/{bail_id}/modifier").status_code == 409 and c.post(f"/baux/{bail_id}", data=BAIL).status_code == 409
    assert c.post(f"/baux/{bail_id}/revisions/1", data={"decision": "Appliquer"}).status_code == 409
    assert c.get(f"/baux/{bail_id}/abonnement").status_code == 409 and c.get(f"/baux/{bail_id}/rappel").status_code == 409
    assert c.post(f"/baux/{bail_id}/abonnement", data={"empreinte": "x", "confirmation": "B01"}).status_code == 409
    assert "Non envoyé" in c.post("/creations", data={"choix": [f"{bail_id}:abonnement:x"], "confirmation": "1"}).text   # formulaire ancien
    assert cx.execute("SELECT COUNT(*) AS n FROM envois").fetchone()["n"] == 0
    assert c.get(f"/baux/{bail_id}/revisions/1/courrier.pdf").status_code == 200          # ses documents restent consultables
    # le code reste pris : un nouveau bail ne peut pas s'appeler B01, et le formulaire propose B02
    assert "existe déjà" in c.post("/dossiers/HALLES/baux", data=BAIL).text
    assert 'value="B02"' in c.get("/dossiers/HALLES/baux/nouveau").text
    # réversible
    r = c.post(f"/baux/{bail_id}/desarchiver")
    assert "de nouveau suivi" in r.text and "Boulangerie Martin" in c.get("/baux").text
    assert c.get(f"/baux/{bail_id}/modifier").status_code == 200


def test_supprimer_un_bail_archive_sans_trace_dans_pennylane(console):
    c, cx, bail_id, tmp = console
    c.post(f"/baux/{bail_id}/pieces", data={"nature": "Bail"}, files={"fichier": ("bail.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n", "application/pdf")})
    cx.execute("INSERT INTO decisions (bail_id, numero, decision, commentaire) VALUES (?, 1, 'Appliquer', 'vu')", (bail_id,))
    cx.execute("""INSERT INTO envois (horodatage, dossier, bail_id, bail_code, locataire, cle, empreinte, corps, etat, mode)
                  VALUES ('2026-11-20T10:00:00', 'HALLES', ?, 'B01', 'Boulangerie Martin', 'HALLES|B01|2027-01-01', 'e', '{}', 'créé', 'simulation')""", (bail_id,))
    cx.commit()
    fichier = next((tmp / "pieces").rglob("*"), None)
    fichiers = [p for p in (tmp / "pieces").rglob("*") if p.is_file()]
    assert len(fichiers) == 1
    # un bail actif ne se supprime pas : il s'archive d'abord
    assert "archiver d&#39;abord" in c.post(f"/baux/{bail_id}/supprimer", data={"confirmation": "B01"}).text
    c.post(f"/baux/{bail_id}/archiver", data={"motif": "Créé par erreur"})
    validation = client_connecte(c.app, tmp / "base.sqlite", "validation")
    assert validation.post(f"/baux/{bail_id}/supprimer", data={"confirmation": "B01"}).status_code == 403     # administrateur seulement
    assert "saisir le code du bail" in c.post(f"/baux/{bail_id}/supprimer", data={"confirmation": "B02"}).text
    # une trace dans Pennylane interdit la suppression : envoi réel au journal, ou facture portant la référence du bail
    cx.execute("UPDATE envois SET mode='pennylane'")
    cx.commit()
    r = c.post(f"/baux/{bail_id}/supprimer", data={"confirmation": "B01"})
    assert "Suppression refusée" in r.text and "envoi(s) vers Pennylane" in r.text and "Suppression impossible" in r.text
    cx.execute("UPDATE envois SET mode='simulation'")
    cx.execute("INSERT INTO factures (id, dossier, customer_id, reference, date, montant_ht, statut) VALUES (19938902016, 'HALLES', 4242, 'console-HALLES-B01-rappel-2026-04-01', '2026-11-01', 10, 'draft')")
    cx.commit()
    assert "porte(nt) la référence de ce bail" in c.post(f"/baux/{bail_id}/supprimer", data={"confirmation": "B01"}).text
    cx.execute("DELETE FROM factures")
    cx.commit()
    assert cx.execute("SELECT COUNT(*) AS n FROM baux").fetchone()["n"] == 1
    # suppression : sauvegarde d'abord, puis la fiche, ses décisions et ses pièces ; l'historique et le journal restent
    r = c.post(f"/baux/{bail_id}/supprimer", data={"confirmation": "b01"})
    assert "Bail B01 supprimé" in r.text and "Base sauvegardée avant" in r.text
    sauvegardes = list((tmp / "sauvegardes").glob("console-*.sqlite"))
    assert len(sauvegardes) == 1 and db.connecter(sauvegardes[0]).execute("SELECT COUNT(*) AS n FROM baux").fetchone()["n"] == 1
    for table in ("baux", "decisions", "pieces"):
        assert cx.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] == 0, table
    assert not [p for p in (tmp / "pieces").rglob("*") if p.is_file()]
    trace = cx.execute("SELECT detail FROM historique WHERE action='Bail supprimé'").fetchone()["detail"]
    assert "Boulangerie Martin" in trace and "Créé par erreur" in trace and "sauvegarde console-" in trace
    assert cx.execute("SELECT COUNT(*) AS n FROM envois").fetchone()["n"] == 1                 # le journal n'est jamais purgé
    assert c.get(f"/baux/{bail_id}").status_code == 404
    journal = c.get("/envois").text
    assert "bail supprimé depuis" in journal and f'href="/baux/{bail_id}"' not in journal
    assert "supprimé depuis" in c.get(f"/envois/{cx.execute('SELECT id FROM envois').fetchone()['id']}").text
    # toutes les pages tiennent encore, et le code B01 est de nouveau libre
    for url in ("/", "/baux", "/dossiers/HALLES", "/dossiers/HALLES/clients", "/envois", "/reglages", "/indices"):
        assert c.get(url).status_code == 200, url
    r = c.post("/dossiers/HALLES/baux", data=BAIL, follow_redirects=False)
    assert r.status_code == 303
    # l'ancien envoi simulé du bail supprimé ne bloque pas le nouveau bail de même code
    nouveau = int(r.headers["location"].rsplit("/", 1)[1])
    from console import ecriture
    journal_dossier = ecriture.journal(cx, "HALLES")
    assert journal_dossier and all(e["bail_id"] != nouveau for e in journal_dossier)


# ------------------------------------------------------------------ archiver et supprimer une société
def test_archiver_une_societe_la_sort_du_suivi_et_retire_ses_jetons(console, monkeypatch):
    from console import jetons
    c, cx, bail_id, tmp = console
    jetons.enregistrer("PENNYLANE_TOKEN_HALLES", "jeton-de-lecture-suffisamment-long")
    jetons.enregistrer("PENNYLANE_TOKEN_HALLES_ECRITURE", "jeton-d-ecriture-suffisamment-long")
    validation = client_connecte(c.app, tmp / "base.sqlite", "validation")
    assert validation.post("/dossiers/HALLES/archiver", data={"motif": "x"}).status_code == 403          # administrateur seulement
    assert "indiquer le motif" in c.post("/dossiers/HALLES/archiver", data={"motif": ""}).text
    r = c.post("/dossiers/HALLES/archiver", data={"motif": "Client parti"})
    assert "Société archivée le" in r.text and "Motif : Client parti" in r.text and "Désarchiver la société" in r.text
    assert not jetons.source("PENNYLANE_TOKEN_HALLES") and not jetons.source("PENNYLANE_TOKEN_HALLES_ECRITURE")   # coffre vidé
    # elle sort de toutes les listes ; rien n'est effacé
    for url in ("/", "/baux", "/?etape=creer", "/indices"):
        assert "SCI des Halles" not in c.get(url).text, url
    reglages = c.get("/reglages").text
    assert "1 société(s) archivée(s)" in reglages and "/dossiers/HALLES/modifier" in reglages
    assert c.get("/api/synthese").json()["nb_baux"] == 0 and cx.execute("SELECT COUNT(*) AS n FROM baux").fetchone()["n"] == 1
    # « Actualiser » ne lit plus Pennylane pour elle
    monkeypatch.setattr("console.pennylane_api.urllib.request.urlopen", lambda *a, **k: pytest.fail("aucune lecture pour une société archivée"))
    c.post("/actions/synchroniser")
    # tout se consulte, rien ne se modifie : la société, ses baux, ses jetons, ses créations
    assert c.get("/dossiers/HALLES").status_code == 200 and c.get(f"/baux/{bail_id}").status_code == 200
    for url, donnees in (("/dossiers/HALLES", {"nom": "Autre"}), ("/dossiers/HALLES/baux", BAIL), (f"/baux/{bail_id}", BAIL),
                         ("/dossiers/HALLES/jeton", {"jeton": "x" * 40}), ("/dossiers/HALLES/mode-finalisation", {"mode": "email", "confirme": "oui"}),
                         (f"/baux/{bail_id}/archiver", {"motif": "x"}), (f"/baux/{bail_id}/abonnement", {"empreinte": "x", "confirmation": "B01"})):
        assert c.post(url, data=donnees).status_code == 409, url
    assert c.get(f"/baux/{bail_id}/modifier").status_code == 409
    assert cx.execute("SELECT nom FROM dossiers").fetchone()["nom"] == "SCI des Halles"
    # un import ne peut pas y ajouter de baux, et son code reste pris
    from console import import_tableur
    analyse = import_tableur.analyser(cx, [{"n": 2, "dossier": "HALLES", "locataire": "L", "local": "X", "date_effet": "2024-01-01",
                                            "loyer_initial_annuel": "1000"}], {}, AUJ)
    assert not analyse["possible"] and "archivée" in analyse["lignes"][0]["erreurs"][0]
    assert c.post("/dossiers", data={"code": "HALLES", "nom": "Autre SCI"}).status_code == 400
    # réversible ; les jetons sont à redéposer
    r = c.post("/dossiers/HALLES/desarchiver")
    assert "de nouveau suivie" in r.text and "SCI des Halles" in c.get("/baux").text and not jetons.source("PENNYLANE_TOKEN_HALLES")
    assert c.post("/dossiers/HALLES", data={"nom": "SCI des Halles"}, follow_redirects=False).status_code == 303


def test_supprimer_une_societe_archivee_sans_bail_ni_trace(console):
    c, cx, bail_id, tmp = console
    cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, type_regle, intervalle, montant_ht)
                  VALUES (700, 'HALLES', 4242, 'Loyer', 'in_progress', 'awaiting_validation', '2026-04-01', NULL, 'monthly', 1, 2000)""")
    cx.execute("INSERT INTO clients_pennylane (id, dossier, nom) VALUES (4242, 'HALLES', 'Boulangerie Martin')")
    cx.commit()
    assert "archiver d&#39;abord la société" in c.post("/dossiers/HALLES/supprimer", data={"confirmation": "HALLES"}).text
    c.post("/dossiers/HALLES/archiver", data={"motif": "Créée par erreur"})
    assert "saisir le code de la société" in c.post("/dossiers/HALLES/supprimer", data={"confirmation": "QUAIS"}).text
    # refusée tant qu'il reste un bail, même archivé
    r = c.post("/dossiers/HALLES/supprimer", data={"confirmation": "HALLES"})
    assert "il lui reste 1 bail/baux" in r.text and "Suppression impossible" in r.text
    # le bail d'une société archivée se supprime après désarchivage de la société : on passe par là
    c.post("/dossiers/HALLES/desarchiver")
    c.post(f"/baux/{bail_id}/archiver", data={"motif": "Créé par erreur"})
    c.post(f"/baux/{bail_id}/supprimer", data={"confirmation": "B01"})
    assert cx.execute("SELECT COUNT(*) AS n FROM baux").fetchone()["n"] == 0
    c.post("/dossiers/HALLES/archiver", data={"motif": "Créée par erreur"})
    # refusée s'il reste un envoi réel au journal
    cx.execute("""INSERT INTO envois (horodatage, dossier, bail_id, bail_code, locataire, cle, empreinte, corps, etat, mode)
                  VALUES ('2026-11-20T10:00:00', 'HALLES', 99, 'B09', 'Ancien', 'HALLES|B09|2027-01-01', 'e', '{}', 'créé', 'pennylane')""")
    cx.commit()
    assert "envoi(s) vers Pennylane" in c.post("/dossiers/HALLES/supprimer", data={"confirmation": "HALLES"}).text
    cx.execute("UPDATE envois SET mode='simulation'")
    cx.commit()
    r = c.post("/dossiers/HALLES/supprimer", data={"confirmation": "halles"})
    assert "Société SCI des Halles supprimée" in r.text and "Base sauvegardée avant" in r.text
    for table in ("dossiers", "abonnements", "clients_pennylane", "factures", "synchros"):
        assert cx.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] == 0, table
    assert cx.execute("SELECT COUNT(*) AS n FROM envois").fetchone()["n"] == 1                 # journal conservé
    assert "SCI des Halles" in cx.execute("SELECT detail FROM historique WHERE action='Société supprimée'").fetchone()["detail"]
    assert len(list((tmp / "sauvegardes").glob("console-*.sqlite"))) == 2                     # une pour le bail, une pour la société
    for url in ("/", "/baux", "/envois", "/reglages", "/indices", "/import"):
        assert c.get(url).status_code == 200, url
    assert c.get("/dossiers/HALLES").status_code == 404
    assert c.post("/dossiers", data={"code": "HALLES", "nom": "SCI des Halles"}, follow_redirects=False).status_code == 303   # code de nouveau libre


def test_les_impayes_ne_figurent_que_sur_la_fiche_du_bail(tmp_path):
    """Dans les listes, l'état d'un bail dit si la facturation suit le bail ; les factures impayées n'y pèsent pas."""
    from console import depot, rapprochement as rp, simulation
    chemin = tmp_path / "demo.sqlite"
    cx = db.connecter(chemin)
    simulation.charger_demo(cx, AUJ)
    c = client_connecte(creer_app(chemin, AUJ), chemin)
    x = depot.charger(cx, None, AUJ)[0]
    situations = rp.analyser_dossier(x["dossier"], x["baux"], x["abonnements"], x["factures"], AUJ)["situations"]
    seul = next((s for s in [s for d in depot.charger(cx, None, AUJ) for s in rp.analyser_dossier(
        d["dossier"], d["baux"], d["abonnements"], d["factures"], AUJ)["situations"]]
        if s.ecarts and all(e.type == "IMPAYE" or e.gravite == "info" for e in s.ecarts) and any(e.type == "IMPAYE" for e in s.ecarts)), None)
    assert seul is not None and situations
    for url in ("/baux", f"/dossiers/{seul.bail['dossier']}", "/baux?filtre=corriger"):
        assert "impayée depuis" not in c.get(url).text, url
    # un bail dont le seul défaut est un impayé n'est ni « bloquant » ni « à traiter » dans la liste de sa société
    ligne = c.get(f"/dossiers/{seul.bail['dossier']}").text.split(f'href="/baux/{seul.bail["id"]}">{seul.bail["code"]}</a>')[1].split("</tr>")[0]
    assert "Bloquant" not in ligne and "À traiter" not in ligne
    # sur sa fiche, l'impayé reste affiché avec sa gravité
    assert "impayée depuis" in c.get(f"/baux/{seul.bail['id']}").text


# ------------------------------------------------------------------ loyer fixe, produits de facturation
def test_bail_a_loyer_fixe_sans_indexation(console):
    """« Sans indexation » : aucune révision, loyer inchangé, visible comme tel, abonnement renouvelé pour douze mois."""
    from console import depot, ecriture, rapprochement as rp
    c, cx, bail_id, tmp = console
    r = c.post("/dossiers/HALLES/baux", data={**BAIL, "code": "B02", "locataire": "Garage Fixe", "indice": "Sans indexation",
                                              "trimestre_base": "", "loyer_initial_annuel": "12000", "customer_id": "4343"}, follow_redirects=False)
    fixe = int(r.headers["location"].rsplit("/", 1)[1])
    b = next(x for x in depot.charger(cx, "HALLES", AUJ, tmp / "indices.csv")[0]["baux"] if x["id"] == fixe)
    assert (b["loyer_attendu_annuel"], b["date_prochaine_revision"], b["trimestre_attendu"]) == (12000.0, None, None)
    assert rp.mention_speciale(b, AUJ).splitlines()[0] == "Loyer fixe, sans clause d'indexation"
    # visible : pastille dans la liste, filtre dédié, note sur la fiche ; absent des réindexations et des courriers
    liste = c.get("/baux").text
    assert "Loyer fixe</span>" in liste and "Sans indexation (loyer fixe)" in liste
    filtre = c.get("/baux?indice=fixe").text
    assert "Garage Fixe" in filtre and "Boulangerie Martin" not in filtre
    assert "ne prévoit aucune indexation" in c.get(f"/baux/{fixe}").text
    assert "Garage Fixe" not in c.get("/?etape=indice").text and "Garage Fixe" not in c.get("/?etape=courrier").text
    assert c.get("/dossiers/HALLES/situation-loyers.pdf").status_code == 200
    # abonnement proposé : douze mois, au même loyer, et il passe le contrôle de bornage
    p = rp.proposer_abonnement(b, None, AUJ)
    assert p["occurrences"] == 12 and p["loyer_connu"] and "douze mois" in p["note"]
    assert p["corps"]["label"] == "Loyer B02 – 12 rue des Halles – 12/2026 à 11/2027 – loyer fixe"
    assert p["corps"]["customer_invoice_data"]["invoice_lines"][0]["raw_currency_unit_price"] == "1000.00"
    sit = rp.SituationBail(bail=b)
    borne = next(k for k in ecriture.controler(sit, {**p, "corps": ecriture.imposer_brouillon(p["corps"])}, {}, [], AUJ, True)
                 if k.libelle.startswith("Abonnement borné"))
    assert borne.ok
    # un abonnement qui se termine est signalé pour renouvellement, sans réindexation
    cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, type_regle, intervalle, montant_ht)
                  VALUES (701, 'HALLES', 4343, 'Loyer', 'in_progress', 'awaiting_validation', '2025-12-01', '2026-12-01', 'monthly', 1, 1100)""")
    cx.commit()
    assert "Garage Fixe" in c.get("/abonnements").text and "Renouvellement" in c.get("/reindexations").text
    # import : la valeur est acceptée
    from console import import_tableur
    analyse = import_tableur.analyser(cx, [{"n": 2, "dossier": "HALLES", "locataire": "L", "local": "X", "date_effet": "2024-01-01",
                                            "loyer_initial_annuel": "1000", "indice": "Sans indexation"}], {}, AUJ)
    assert analyse["possible"] and analyse["lignes"][0]["loyer_en_vigueur"] == 1000.0


def test_produits_de_facturation_par_societe():
    """Chaque ligne de loyer et de charges doit porter un produit ; la société affiche ceux qu'elle utilise."""
    from console import rapprochement as rp
    ligne = lambda label, prix, produit: {"label": label, "unit": "mois", "quantite": 1.0, "prix": prix, "tva": "FR_200", "description": "",
                                          "produit": produit, "section": None, "remise": None, "montant_ht": float(prix)}
    bail = lambda i: {"id": i, "dossier": "D", "code": f"B0{i}", "locataire": f"L{i}", "customer_id": 100 + i, "periodicite": "Mensuelle",
                      "loyer_attendu_annuel": 12000.0, "charges_annuelles": 1200.0, "tva_pct": 20.0}
    abo = lambda i, lignes: {"id": 500 + i, "customer_id": 100 + i, "statut": "in_progress", "mode": "awaiting_validation", "debut": "2026-01-01",
                             "fin": "2026-12-01", "montant_ht": 1100.0, "type_regle": "monthly", "intervalle": 1, "parametres": {"lignes": lignes}}
    abos = [abo(1, [ligne("Loyer mensuel", "1000.00", 11), ligne("Provision sur charges", "100.00", 22)]),
            abo(2, [ligne("Loyer mensuel", "1000.00", 11), ligne("Provision sur charges", "100.00", 22)]),
            abo(3, [ligne("Loyer mensuel", "1000.00", 33), ligne("Provision sur charges", "100.00", None)]),     # autre produit, charges libres
            abo(4, [ligne("Loyer mensuel", "1000.00", 11), ligne("Provision sur charges", "100.00", 11)]),       # même produit
            {**abo(5, None), "parametres": {}}]                                                                   # lignes non lues
    a = rp.analyser_dossier({"code": "D", "nom": "SCI"}, [bail(i) for i in range(1, 6)], abos, [], date_ref := __import__("datetime").date(2026, 6, 1))
    p = a["produits"]
    assert [(x["id"], x["baux"]) for x in p["loyer"]] == [(11, 3), (33, 1)] and p["loyer"][0]["libelle"] == "Loyer mensuel"
    assert {x["id"]: x["baux"] for x in p["charges"]} == {22: 2, 11: 1} and (p["sans"], p["non_lus"], p["lus"]) == (1, 1, 4)
    par_bail = {s.bail["id"]: [(e.gravite, e.titre) for e in s.ecarts if e.type == "PRODUIT"] for s in a["situations"]}
    assert par_bail[1] == [] and par_bail[2] == [] and par_bail[5] == []
    assert ("a_traiter", "Ligne de charges sans produit Pennylane") in par_bail[3]
    assert ("info", "Produit de la ligne de loyer différent de celui des autres baux") in par_bail[3]
    assert ("a_traiter", "Loyer et charges facturés sur le même produit") in par_bail[4]


def test_le_courrier_au_locataire_tient_sur_une_page(console, indices):
    """Même dans le cas le plus long (adresses sur plusieurs lignes, charges, plafond appliqué), une seule page ; et le
    courrier ne cite que le montant du virement à mettre en place, jamais l'ancien."""
    import re
    from indexation_loyer import insee
    from tests.test_console_baux import ILC
    c, cx, bail_id, _ = console
    insee.ecrire_cache([insee.Observation("ILC", "001532540", t, v, "A", "2026-12-20", "TEST", "2026-12-21")
                        for t, v in {**ILC, "2026-T4": 150.00}.items()], indices)
    cx.execute("UPDATE baux SET plafond_annuel_pct=2, adresse_locataire=?, local=? WHERE id=?",
               ("Zone d'activité des Grands Champs\nBâtiment C, 2e étage, porte 14\n12 bis avenue du Général de Gaulle\n37000 Tours Cedex 9",
                "12 rue des Halles, Tours – local commercial en rez-de-chaussée avec réserve et deux emplacements de stationnement", bail_id))
    cx.execute("UPDATE dossiers SET adresse='Résidence du Marché, bâtiment A\n1 place du Marché\nBP 1234\n37000 Tours Cedex 1' WHERE code='HALLES'")
    cx.commit()
    for numero in (1, 4):
        pdf = c.get(f"/baux/{bail_id}/revisions/{numero}/courrier.pdf").content
        assert len(re.findall(rb"/Type\s*/Page[^s]", pdf)) == 1, numero
    from indexation_loyer import courriers
    modele = courriers.charger_modele()
    assert "au lieu de" not in modele["virement"] and "{total_ttc_precedent}" not in modele["virement"]
    assert courriers.ECHELLES[0] == 1.0 and min(courriers.ECHELLES) >= 0.8             # jamais sous 8 points


def test_abonnement_suivant_propose_des_que_le_loyer_revise_est_connu():
    """Abonnement mensuel clos le 31/12, révision au 01/01 : la période suivante commence le 01/01, pas le 31/01, et se
    prépare dès que l'indice est publié, sans attendre les 45 derniers jours."""
    from datetime import date
    from console import rapprochement as rp
    bail = lambda **k: {"id": 1, "dossier": "D", "code": "B01", "locataire": "L", "local": "X", "customer_id": 101, "periodicite": "Mensuelle",
                        "indice": "ILC", "loyer_attendu_annuel": 36192.0, "charges_annuelles": 0.0, "tva_pct": 20.0, "date_effet": "2020-01-01",
                        "date_derniere_revision": "2026-01-01", "date_prochaine_revision": "2027-01-01",
                        "loyer_prochain_annuel": 38042.66, "date_revision_suivante": "2028-01-01", **k}
    abo = lambda fin: {"id": 500, "customer_id": 101, "statut": "in_progress", "mode": "awaiting_validation", "debut": "2026-01-01",
                       "fin": fin, "montant_ht": 3016.0, "type_regle": "monthly", "intervalle": 1, "parametres": {}}
    assert rp.echeance_suivante(abo("2026-12-31")) == date(2027, 1, 1) == rp.echeance_suivante(abo("2026-12-01"))
    assert rp.echeance_suivante({**abo("2026-12-30"), "debut": "2026-01-30"}) == date(2027, 1, 30)      # facturé le 30 : le jour est gardé
    assert rp.echeance_suivante(abo(None)) is None
    proposition = lambda b, fin, jour: rp.analyser_dossier({"code": "D", "nom": "S"}, [b], [abo(fin)], [], jour)["situations"][0].proposition
    for fin in ("2026-12-31", "2026-12-01"):                 # terme lu comme fin de mois, ou comme dernière échéance
        p = proposition(bail(), fin, date(2026, 12, 9))
        assert p and (p["debut"], p["occurrences"], p["derniere_occurrence"]) == ("2027-01-01", 12, "2027-12-01"), fin
        assert p["corps"]["customer_invoice_data"]["invoice_lines"][0]["raw_currency_unit_price"] == "3170.22"
        assert p["corps"]["label"] == "Loyer B01 – X – 01/2027 à 12/2027 – ILC révisé au 01/01/2027"
    # loyer révisé connu : proposé dès la publication de l'indice, quelle que soit l'échéance ; inconnu : à l'approche du terme
    assert proposition(bail(), "2026-12-31", date(2026, 9, 15)) is not None
    assert proposition(bail(), "2026-12-31", date(2026, 7, 1)) is not None
    assert proposition(bail(loyer_prochain_annuel=None), "2026-12-31", date(2026, 9, 15)) is None
    assert proposition(bail(loyer_prochain_annuel=None), "2026-12-31", date(2026, 12, 9)) is not None    # à 23 jours, le terme approche


def test_lever_le_blocage_d_un_envoi_dont_l_abonnement_a_ete_supprime_dans_pennylane(console):
    """Un abonnement créé par la console puis supprimé à la main dans Pennylane : l'envoi bloque la nouvelle création
    tant qu'un administrateur ne lève pas le blocage, ce qui n'est offert que si Pennylane, relu, ne l'a plus."""
    from console import ecriture
    c, cx, bail_id, tmp = console
    cx.execute("""INSERT INTO envois (horodatage, dossier, bail_id, bail_code, locataire, cle, empreinte, corps, etat, mode, subscription_id)
                  VALUES ('2026-11-20T10:00:00', 'HALLES', ?, 'B01', 'Boulangerie Martin', 'HALLES|B01|2027-01-01', 'e', '{}', 'créé', 'pennylane', 8001)""",
               (bail_id,))
    cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, type_regle, intervalle, montant_ht)
                  VALUES (8001, 'HALLES', 4242, 'Loyer', 'not_started', 'awaiting_validation', '2027-01-01', '2027-12-01', 'monthly', 1, 2000)""")
    cx.execute("UPDATE dossiers SET derniere_synchro='2026-11-20T10:30:00' WHERE code='HALLES'")
    cx.commit()
    envoi = cx.execute("SELECT id FROM envois").fetchone()["id"]
    bloque = lambda: any(e["cle"] == "HALLES|B01|2027-01-01" and e["etat"] == "créé" and not e["acquitte"] for e in ecriture.journal(cx, "HALLES"))
    # l'abonnement est toujours dans Pennylane : rien à lever
    page = c.get(f"/envois/{envoi}").text
    assert "Toujours dans Pennylane" in page and "Rien à lever" in page
    assert f'action="/envois/{envoi}/acquitter"' not in page and "toujours dans Pennylane" in c.get("/envois").text
    c.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui"})
    assert bloque()
    # supprimé dans Pennylane, mais pas encore relu depuis : on ne sait pas, donc rien à lever non plus
    cx.execute("DELETE FROM abonnements WHERE id=8001")
    cx.execute("UPDATE dossiers SET derniere_synchro='2026-11-20T10:02:00' WHERE code='HALLES'")      # lecture trop proche de l'envoi
    cx.commit()
    page = c.get(f"/envois/{envoi}").text
    assert "À relire" in page and "Actualiser" in page and f'action="/envois/{envoi}/acquitter"' not in page
    assert "Pennylane pas relu depuis" in c.get("/envois").text
    c.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui"})
    assert bloque()
    # relu après la suppression : l'administrateur, et lui seul, lève le blocage
    cx.execute("UPDATE dossiers SET derniere_synchro='2026-11-21T09:00:00' WHERE code='HALLES'")
    cx.commit()
    page = c.get(f"/envois/{envoi}").text
    assert "de Pennylane</span>" in page and f'action="/envois/{envoi}/acquitter"' in page and "le 21/11/2026 à 09:00" in page
    journal = c.get("/envois").text
    assert "n&#39;est plus dans Pennylane" in journal or "n'est plus dans Pennylane" in journal
    assert f'href="/envois/{envoi}#blocage">Lever le blocage</a>' in journal
    validation = client_connecte(c.app, tmp / "base.sqlite", "validation")
    assert validation.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui"}).status_code == 403
    c.post(f"/envois/{envoi}/acquitter", data={})                                      # sans la case : rien
    assert bloque()
    r = c.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui"})
    assert not bloque() and "Blocage levé</span> le" in r.text and "blocage levé" in c.get("/envois").text
    # le contrôle de création ne retient plus cet envoi
    e = dict(cx.execute("SELECT * FROM envois").fetchone())
    assert e["acquitte"].endswith("· test.administrateur") and e["etat"] == "créé"       # le journal garde la trace de la création


def test_lever_le_blocage_depuis_la_page_de_creation(console):
    """La page de création dit quel envoi la bloque, ce que Pennylane en dit, et permet de lever le blocage sur place."""
    import re
    c, cx, bail_id, _ = console
    debut = re.search(r"&#34;start&#34;: &#34;(\d{4}-\d{2}-\d{2})&#34;", c.get(f"/baux/{bail_id}/abonnement").text).group(1)
    cx.execute("""INSERT INTO envois (horodatage, dossier, bail_id, bail_code, locataire, cle, empreinte, corps, etat, mode, subscription_id)
                  VALUES ('2026-11-20T10:00:00', 'HALLES', ?, 'B01', 'Boulangerie Martin', ?, 'e', '{}', 'créé', 'pennylane', 8001)""",
               (bail_id, f"HALLES|B01|{debut}"))
    cx.execute("UPDATE dossiers SET derniere_synchro='2026-11-20T10:01:00' WHERE code='HALLES'")
    cx.commit()
    envoi = cx.execute("SELECT id FROM envois").fetchone()["id"]
    # Pennylane n'a pas été relu depuis l'envoi : la page nomme l'envoi et dit d'actualiser, sans offrir la levée
    page = c.get(f"/baux/{bail_id}/abonnement").text
    assert f"L'envoi n° {envoi} bloque cette création" in page and "Actualiser" in page and 'name="retour"' not in page
    # l'abonnement a été supprimé dans Pennylane, puis Pennylane relu : la levée se fait ici, et ramène à la page de création
    cx.execute("UPDATE dossiers SET derniere_synchro='2026-11-21T09:00:00' WHERE code='HALLES'")
    cx.commit()
    page = c.get(f"/baux/{bail_id}/abonnement").text
    assert "le blocage peut être levé" in page and f'action="/envois/{envoi}/acquitter"' in page
    r = c.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui", "retour": f"/baux/{bail_id}/abonnement"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/baux/{bail_id}/abonnement"
    apres = c.get(f"/baux/{bail_id}/abonnement").text
    assert "bloque cette création" not in apres and "Le journal ne contient aucun envoi pour cette clé" not in apres.split("Aucun envoi antérieur")[0]
    assert "✖</span>\n        <span><span class=\"fort\">Aucun envoi antérieur" not in apres          # ce contrôle-là est repassé au vert
    # un retour qui n'est pas une page de création du bail n'est pas suivi
    cx.execute("UPDATE envois SET acquitte=''")
    cx.commit()
    r = c.post(f"/envois/{envoi}/acquitter", data={"verifie": "oui", "retour": "https://exemple.invalid/"}, follow_redirects=False)
    assert r.headers["location"] == f"/envois/{envoi}"
