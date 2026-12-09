"""Base de production et base de test : marquage, copie, sessions distinctes, aucune écriture depuis le test."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from console import db, ecriture
from console.__main__ import main
from console.app import creer_app
from tests.outils import MOT_DE_PASSE, client_connecte

AUJ = date(2026, 11, 22)
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
BAIL = {"code": "B01", "locataire": "Locataire", "local": "1 rue Test", "date_effet": "2023-04-01", "loyer_initial_annuel": "12000",
        "indice": "ILC", "trimestre_base": "2022-T4", "customer_id": "77"}


@pytest.fixture
def production(tmp_path):
    chemin = tmp_path / "data" / "cabinet.sqlite"
    c = client_connecte(creer_app(chemin, AUJ), chemin)
    c.post("/dossiers", data={"code": "HALLES", "nom": "SCI des Halles", "variable_jeton": "PENNYLANE_TOKEN_HALLES"})
    c.post("/dossiers/HALLES/baux", data=BAIL)
    c.post("/baux/1/pieces", data={"nature": "Bail"}, files={"fichier": ("bail.pdf", PDF, "application/pdf")})
    return chemin, c, tmp_path / "data" / "test" / "test.sqlite"


def test_copie_vers_le_test_et_marquage(production):
    prod, c, test = production
    assert "base de production" in c.get("/baux").text and "Base de test" not in c.get("/baux").text
    bilan = db.copier_vers_test(prod, test)
    assert (bilan["dossiers"], bilan["baux"], bilan["pieces"], bilan["utilisateurs"]) == (1, 1, 1, 1)
    assert db.environnement(db.connecter(test)) == "test" and db.environnement(db.connecter(prod)) == "production"
    assert db.connecter(test).execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"] == 0     # aucune session ne suit la copie
    app_test = creer_app(test, AUJ)
    anonyme = TestClient(app_test, headers={"origin": "http://testserver"})
    assert "Base de test" in anonyme.get("/connexion").text                  # visible avant même de saisir son mot de passe
    t = client_connecte(app_test, test)                                      # même compte, même mot de passe que la production
    page = t.get("/baux/1").text
    assert "Base de test" in page and "[TEST]" in page and "Locataire" in page
    assert t.get("/pieces/1").content == PDF                                 # les pièces ont suivi
    # les deux consoles tournent sur le même poste : leurs sessions ne se marchent pas dessus
    assert "console_session_test" in t.cookies and "console_session_test" not in c.cookies and "console_session" in c.cookies
    croise = TestClient(app_test, headers={"origin": "http://testserver"}, cookies={"console_session_test": c.cookies["console_session"]})
    assert croise.get("/baux/1", follow_redirects=False).status_code == 303  # une session de production ne vaut rien dans le test
    # ce qu'on saisit dans le test ne touche pas la production
    t.post("/dossiers/HALLES/baux", data={**BAIL, "code": "B02", "locataire": "Essai"})
    assert db.connecter(test).execute("SELECT COUNT(*) AS n FROM baux").fetchone()["n"] == 2
    assert db.connecter(prod).execute("SELECT COUNT(*) AS n FROM baux").fetchone()["n"] == 1


def test_base_de_test_ne_cree_rien_dans_pennylane(production, monkeypatch):
    """Même avec l'écriture activée et un jeton d'écriture présent, une base de test simule la création."""
    prod, c, test = production
    db.copier_vers_test(prod, test)
    monkeypatch.setenv("PENNYLANE_TOKEN_HALLES", "jeton-lecture")
    monkeypatch.setenv("PENNYLANE_TOKEN_HALLES_ECRITURE", "jeton-ecriture")

    def interdit(*a, **k):
        raise AssertionError("appel réseau depuis une base de test")

    monkeypatch.setattr(ecriture.urllib.request, "urlopen", interdit)
    monkeypatch.setattr(ecriture, "creer_dans_pennylane", interdit)
    t = client_connecte(creer_app(test, AUJ), test)
    page = t.get("/baux/1/abonnement").text
    assert "Simuler la création" in page and "Créer l’abonnement dans Pennylane" not in page
    empreinte = page.split('name="empreinte" value="')[1].split('"')[0]
    r = t.post("/baux/1/abonnement", data={"empreinte": empreinte, "confirmation": "B01"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/envois/")
    e = db.connecter(test).execute("SELECT mode, etat FROM envois").fetchone()
    assert (e["mode"], e["etat"]) == ("simulation", "créé")
    assert db.connecter(prod).execute("SELECT COUNT(*) AS n FROM envois").fetchone()["n"] == 0


def test_une_base_de_production_n_est_jamais_ecrasee(production, tmp_path, capsys):
    prod, c, test = production
    autre_prod = tmp_path / "data" / "autre.sqlite"
    db.connecter(autre_prod).close()
    with pytest.raises(RuntimeError, match="jamais écrasée"):
        db.copier_vers_test(prod, autre_prod, remplacer=True)
    with pytest.raises(RuntimeError, match="elle-même"):
        db.copier_vers_test(prod, prod, remplacer=True)
    db.copier_vers_test(prod, test)
    with pytest.raises(RuntimeError, match="existe déjà"):
        db.copier_vers_test(prod, test)                                      # pas de remplacement sans le demander
    with pytest.raises(RuntimeError, match="déjà une base de test"):
        db.copier_vers_test(test, tmp_path / "data" / "test2.sqlite")
    # le test diverge, puis on le rafraîchit : il redevient la copie de la production
    cx = db.connecter(test)
    cx.execute("UPDATE baux SET locataire='Modifié dans le test'")
    cx.commit()
    cx.close()
    assert main(["--base", str(prod), "copier-vers-test", "--vers", str(test), "--remplacer"]) == 0
    assert db.connecter(test).execute("SELECT locataire FROM baux").fetchone()["locataire"] == "Locataire"
    assert db.connecter(prod).execute("SELECT locataire FROM baux").fetchone()["locataire"] == "Locataire"
    # une base de test ne redevient pas une base de production
    assert main(["--base", str(test), "environnement", "production"]) == 2
    assert main(["--base", str(test), "environnement"]) == 0 and "TEST" in capsys.readouterr().out


def test_preparer_test_est_idempotent(production, tmp_path, capsys):
    prod, c, test = production
    assert main(["--base", str(prod), "preparer-test", "--vers", str(test)]) == 0 and test.exists()
    cx = db.connecter(test)
    cx.execute("UPDATE baux SET locataire='Travail en cours'")
    cx.commit()
    cx.close()
    assert main(["--base", str(prod), "preparer-test", "--vers", str(test)]) == 0        # déjà là : rien n'est touché
    assert db.connecter(test).execute("SELECT locataire FROM baux").fetchone()["locataire"] == "Travail en cours"
    # sans production à copier : base de test vide, et aucune base de production créée par mégarde
    absente, vide = tmp_path / "ailleurs" / "cabinet.sqlite", tmp_path / "ailleurs" / "test" / "test.sqlite"
    assert main(["--base", str(absente), "preparer-test", "--vers", str(vide)]) == 0
    assert db.environnement(db.connecter(vide)) == "test" and not absente.exists()


class _Reponse:
    status = 200

    def __init__(self, corps):
        self.corps = corps

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        import json
        return json.dumps(self.corps).encode()


def test_tester_la_connexion_pennylane_lecture_seule(production, monkeypatch):
    import io
    import urllib.error
    from console import pennylane_api
    prod, c, _ = production
    # sans jeton sur le poste : aucun appel, et la marche à suivre
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES", raising=False)
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", lambda *a, **k: pytest.fail("appel sans jeton"))
    page = c.post("/dossiers/HALLES/connexion-pennylane").text
    assert "aucun jeton Pennylane enregistré" in page and "Coller le jeton" in page
    # jeton d'un environnement de test : deux lectures GET, la marque Sandbox est reconnue, le jeton n'est jamais affiché
    appels = []

    def faux(req, timeout=30):
        appels.append((req.get_method(), req.full_url, req.get_header("Authorization")))
        if req.full_url.endswith("/me"):
            return _Reponse({"user": {"id": 7, "email": "moi@exemple.fr"}, "company": {"id": 99, "name": "Sandbox - moi@exemple.fr", "reg_no": "sandbox-99"}})
        return _Reponse({"items": [], "has_more": False, "next_cursor": None})

    monkeypatch.setenv("PENNYLANE_TOKEN_HALLES", "jeton-secret-de-test")
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", faux)
    page = c.post("/dossiers/HALLES/connexion-pennylane").text
    assert [m for m, _, _ in appels] == ["GET", "GET"] and all(a == "Bearer jeton-secret-de-test" for _, _, a in appels)
    assert appels[0][1].endswith("/api/external/v2/me") and "/billing_subscriptions?limit=1" in appels[1][1]
    assert "jeton-secret-de-test" not in page and "company.name = Sandbox - moi@exemple.fr" in page
    assert "Reconnu" in page and "Possible" in page
    # dossier réel : aucune marque, la console le dit
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", lambda req, timeout=30: _Reponse(
        {"company": {"id": 5, "name": "SCI des Halles"}} if req.full_url.endswith("/me") else {"items": []}))
    assert "à considérer comme celui d" in c.post("/dossiers/HALLES/connexion-pennylane").text
    # jeton refusé : l'échec est affiché, rien ne plante
    def refuse(req, timeout=30):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error": "The access token is invalid", "status": 401}'))
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", refuse)
    page = c.post("/dossiers/HALLES/connexion-pennylane").text
    assert "HTTP 401" in page and "The access token is invalid" in page and "refuse le jeton" in page
    assert pennylane_api.marques_sandbox({"a": [{"n": "sandbox-123"}], "b": "Bac à sable", "c": 3}) == ["a[0].n = sandbox-123"]
    h = [r["detail"] for r in db.connecter(prod).execute("SELECT detail FROM historique WHERE action='Connexion Pennylane testée'")]
    assert len(h) == 4 and "environnement de test reconnu" in h[1] and "jeton-secret" not in " ".join(h)
    lecteur = client_connecte(creer_app(prod, AUJ), prod, "lecture")
    assert lecteur.post("/dossiers/HALLES/connexion-pennylane").status_code == 403


def test_jeton_depose_dans_le_coffre_depuis_la_console(production, monkeypatch, coffre):
    """Le jeton se colle une fois dans la console : il va au coffre du système, jamais dans la base ni à l'écran."""
    from console import jetons, pennylane_api
    prod, c, _ = production
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES", raising=False)
    JETON = "pl_test_0123456789abcdefghijklmnopqrstuvwxyz"
    vus = []

    def faux(req, timeout=30):
        vus.append(req.get_header("Authorization"))
        return _Reponse({"company": {"name": "Sandbox - moi@exemple.fr"}} if req.full_url.endswith("/me") else {"items": []})

    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", faux)
    page = c.get("/dossiers/HALLES/pennylane").text
    assert "Absent" in page and "Coller le jeton" in page and not vus                      # afficher la page ne déclenche aucun appel
    for mauvais, attendu in (("", "Jeton vide"), ("trop court", "espace"), ("PENNYLANE_TOKEN_HALLES", "nom de variable"), ("x" * 19, "Longueur")):
        r = c.post("/dossiers/HALLES/jeton", data={"jeton": mauvais})
        assert r.status_code == 400 and attendu in r.text, mauvais
    assert not coffre.contenu and not vus
    page = c.post("/dossiers/HALLES/jeton", data={"jeton": f"  {JETON}\n"}).text          # espaces de copier-coller tolérés autour
    assert coffre.contenu == {("console-loyers", "PENNYLANE_TOKEN_HALLES"): JETON}
    assert vus == [f"Bearer {JETON}"] * 2 and "Reconnu" in page and "Enregistré" in page    # enregistré, puis testé dans la foulée
    assert JETON not in page and JETON not in c.get("/dossiers/HALLES/pennylane").text
    # rien dans la base : ni le jeton, ni dans l'historique
    import sqlite3
    brut = "\n".join(sqlite3.connect(prod).iterdump())
    assert JETON not in brut and "Jeton Pennylane enregistré" in brut
    assert jetons.source("PENNYLANE_TOKEN_HALLES") == "coffre" and jetons.lire("PENNYLANE_TOKEN_HALLES") == JETON
    # la variable d'environnement, quand elle existe, passe devant le coffre
    monkeypatch.setenv("PENNYLANE_TOKEN_HALLES", "jeton-de-la-variable-d-environnement")
    assert jetons.source("PENNYLANE_TOKEN_HALLES") == "environnement" and jetons.lire("PENNYLANE_TOKEN_HALLES").startswith("jeton-de-la")
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES")
    # réservé à un administrateur
    gestionnaire = client_connecte(creer_app(prod, AUJ), prod, "gestion")
    assert gestionnaire.post("/dossiers/HALLES/jeton", data={"jeton": JETON}).status_code == 403
    assert gestionnaire.get("/dossiers/HALLES/pennylane").status_code == 200
    assert gestionnaire.post("/dossiers/HALLES/connexion-pennylane").status_code == 200      # tester reste permis à la gestion
    # retrait
    assert "Jeton de lecture retiré" in c.post("/dossiers/HALLES/jeton", data={"action": "retirer"}).text and not coffre.contenu
    assert "Aucun jeton à retirer" in c.post("/dossiers/HALLES/jeton", data={"action": "retirer"}).text
    # un dossier sans nom technique en reçoit un tout seul au dépôt
    c.post("/dossiers", data={"code": "SANDBOX", "nom": "Bac à sable Pennylane"})
    c.post("/dossiers/SANDBOX/jeton", data={"jeton": JETON})
    assert db.connecter(prod).execute("SELECT variable_jeton FROM dossiers WHERE code='SANDBOX'").fetchone()[0] == "PENNYLANE_TOKEN_SANDBOX"
    assert ("console-loyers", "PENNYLANE_TOKEN_SANDBOX") in coffre.contenu


def test_sans_coffre_la_console_le_dit(production, monkeypatch):
    from console import jetons
    prod, c, _ = production
    jetons.definir_coffre(None)
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES", raising=False)
    page = c.get("/dossiers/HALLES/pennylane").text
    assert "pas de coffre utilisable" in page and "Coller le jeton" not in page
    assert c.post("/dossiers/HALLES/jeton", data={"jeton": "x" * 40}).status_code == 400


def test_lister_les_clients_pennylane(production, monkeypatch):
    """Lecture seule : la liste des clients Pennylane est relue et enregistrée ; les baux s'y rattachent par le nom."""
    import io
    import urllib.error
    from console import pennylane_api
    prod, c, _ = production
    monkeypatch.setenv("PENNYLANE_TOKEN_HALLES", "jeton-de-test-suffisamment-long")
    appels = []

    def faux(req, timeout=60):
        appels.append((req.get_method(), req.full_url))
        return _Reponse({"items": [{"id": 77, "name": "Locataire SARL", "emails": ["compta@locataire.fr"], "reg_no": "123456789"},
                                   {"id": 78, "first_name": "Anne", "last_name": "Durand"}, {"id": 79}],
                         "has_more": False, "next_cursor": None})

    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", faux)
    page = c.post("/dossiers/HALLES/clients-pennylane").text
    assert appels == [("GET", "https://app.pennylane.com/api/external/v2/customers?limit=100")]
    assert "Liste des clients relue" in page and "Anne Durand" in page and "compta@locataire.fr" not in page
    assert '<option value="77" selected>Locataire SARL · n° 77</option>' in page     # le bail B01 porte déjà le client 77
    assert "Clients Pennylane sans bail dans la console : 2" in page and "(sans nom)" in page
    assert "/dossiers/HALLES/baux/nouveau?customer_id=78" in page and "jeton-de-test" not in page
    # le formulaire de bail propose les clients par leur nom ; un bail créé depuis un client reprend ce nom
    form = c.get("/dossiers/HALLES/baux/nouveau?customer_id=78").text
    assert '<select name="customer_id">' in form and '<option value="78" selected>Anne Durand · n° 78</option>' in form
    assert 'name="locataire" value="Anne Durand"' in form
    # rattachement en liste : un second bail, sans client, se rattache par son nom
    c.post("/dossiers/HALLES/baux", data={**BAIL, "code": "B02", "locataire": "Mme Anne DURAND", "customer_id": ""})
    page = c.get("/dossiers/HALLES/clients").text
    assert "Suggestion</span>" in page and '<option value="78" selected>' in page
    assert c.post("/dossiers/HALLES/clients", data={"bail_2": "999"}).status_code == 400          # client inconnu de la société
    r = c.post("/dossiers/HALLES/clients", data={"bail_1": "77", "bail_2": "78"})
    assert "1 bail/baux rattaché(s) ou modifié(s)" in r.text
    cx = db.connecter(prod)
    assert cx.execute("SELECT customer_id FROM baux WHERE code='B02'").fetchone()[0] == 78
    assert "Client Pennylane : — → Anne Durand · n° 78" in cx.execute("SELECT detail FROM historique ORDER BY id DESC").fetchone()[0]
    assert "Anne Durand" in c.get("/baux/2").text and "Clients Pennylane sans bail dans la console : 1" in r.text

    def refuse(req, timeout=60):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", refuse)
    r = c.post("/dossiers/HALLES/clients-pennylane")
    assert r.status_code == 502 and "403" in r.text and "droit de lecture des clients" in r.text


def test_resultat_de_la_lecture_de_pennylane_visible(production, monkeypatch):
    """Après « Actualiser », la page du dossier dit ce qui a été lu, ou pourquoi la lecture a échoué."""
    import io
    import urllib.error
    from console import pennylane_api
    prod, c, _ = production
    assert "Pennylane n'est pas encore lu pour cette société" in c.get("/dossiers/HALLES").text.replace("&#39;", "'")
    # sans jeton, « Actualiser » ne lit rien et ne signale aucun échec : le dossier n'est pas raccordé, voilà tout
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES", raising=False)
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", lambda *a, **k: pytest.fail("appel sans jeton"))
    c.post("/actions/synchroniser")
    assert "en échec" not in c.get("/baux").text and db.connecter(prod).execute("SELECT COUNT(*) AS n FROM synchros").fetchone()["n"] == 0
    monkeypatch.setenv("PENNYLANE_TOKEN_HALLES", "jeton-de-test-suffisamment-long")
    monkeypatch.setattr(pennylane_api.time, "sleep", lambda s: None)

    def refuse(req, timeout=60):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(
            b'{"error": "Access to this resource requires scope customer_invoices", "status": 403}'))
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", lambda req, timeout=60: _Reponse(
        {"items": [], "has_more": False, "next_cursor": None}) if "billing_subscriptions" in req.full_url else refuse(req))
    r = c.post("/actions/synchroniser", headers={"referer": "http://testserver/dossiers/HALLES"}, follow_redirects=False)
    assert r.headers["location"] == "/dossiers/HALLES"                       # retour à la page d'où l'on a cliqué
    page = c.get("/dossiers/HALLES").text
    assert "en échec" in page and "403 sur /customer_invoices" in page and "requires scope customer_invoices" in page
    assert "Lecture de Pennylane en échec pour" in c.get("/baux").text
    abonnement = {"id": 501, "status": "in_progress", "mode": "awaiting_validation", "start": "2026-01-01", "finish": None,
                  "next_occurrence": "2026-12-01", "prev_occurrence": "2026-11-01", "label": "Loyer", "customer": {"id": 77, "url": "x"},
                  "recurring_rule": {"rule_type": "monthly", "interval": 1, "count": None},
                  "customer_invoice_data": {"currency_amount_before_tax": "1000.00"}}
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", lambda req, timeout=60: _Reponse(
        {"items": [abonnement] if "billing_subscriptions" in req.full_url else [], "has_more": False, "next_cursor": None}))
    c.post("/actions/synchroniser")
    page = c.get("/dossiers/HALLES").text
    assert "1 abonnement(s), 0 facture(s)" in page and "en échec" not in page
    assert "n° 501" in c.get("/baux/1").text                                 # l'abonnement lu est rattaché au bail du client 77
    # un abonnement d'un client sans bail : la console propose de créer le bail, client et périodicité repris
    orphelin = {**abonnement, "id": 19875901440, "label": "Facture SOCOBAT", "customer": {"id": 4321, "url": "x"},
                "recurring_rule": {"rule_type": "monthly", "interval": 3, "count": None},
                "customer_invoice_data": {"currency_amount_before_tax": "120.00"}}
    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", lambda req, timeout=60: _Reponse(
        {"items": [abonnement, orphelin] if "billing_subscriptions" in req.full_url else [], "has_more": False, "next_cursor": None}))
    c.post("/actions/synchroniser")
    page = c.get("/dossiers/HALLES").text
    assert "Abonnement n° 19875901440 sans bail dans la console" in page and "client Pennylane n° 4321" in page
    lien = "/dossiers/HALLES/baux/nouveau?customer_id=4321&amp;abonnement=19875901440"
    assert lien in page
    formulaire = c.get(lien.replace("&amp;", "&")).text
    assert '<option value="4321" selected>' in formulaire and "Facture SOCOBAT" in formulaire and "480,00" in formulaire
    # ce client n'est connu que par son abonnement : il apparaît tout de même dans l'onglet « Clients Pennylane »
    clients = c.get("/dossiers/HALLES/clients").text
    assert "Client de l&#39;abonnement « Facture SOCOBAT »" in clients and "connu(s) seulement par leur abonnement" in clients
    assert '<option value="Trimestrielle" selected>' in formulaire
    # un jeton retiré depuis : l'ancien échec ou succès ne s'affiche plus comme un état courant
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES")
    page = c.get("/dossiers/HALLES").text
    assert "Dernière lecture de Pennylane" not in page and "Pennylane lu le" not in page


def test_jeton_d_ecriture_verifie_et_ecriture_en_sandbox_depuis_la_base_de_test(production, monkeypatch, coffre):
    """Le jeton d'écriture se dépose depuis la console ; il doit ouvrir la même société que celui de lecture. Depuis
    une base de test, la création n'est réelle que pour un dossier que Pennylane confirme comme environnement de test."""
    import json as _json
    from console import pennylane_api
    from tests.outils import identite
    prod, c, test = production
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES", raising=False)
    monkeypatch.delenv("PENNYLANE_TOKEN_HALLES_ECRITURE", raising=False)
    LECTURE, ECRITURE, AUTRE = "pl_lecture_0123456789abcdefghijkl", "pl_ecriture_0123456789abcdefghij", "pl_autre_ecriture_0123456789abcdef"
    etat = {"sandbox": True, "posts": []}

    def faux(req, timeout=30):
        jeton = (req.get_header("Authorization") or "").removeprefix("Bearer ")
        if req.get_method() == "POST":
            etat["posts"].append((req.full_url, jeton, _json.loads(req.data)))
            cree = _Reponse({"id": 777, "status": "not_started", "customer_invoice_data": {"currency_amount_before_tax": "1000.00"}})
            cree.status = 201
            return cree
        if req.full_url.endswith("/me"):
            return _Reponse(identite(req, societe_id=999 if jeton == AUTRE else 179821, sandbox=etat["sandbox"]))
        return _Reponse({"items": [], "has_more": False, "next_cursor": None})

    monkeypatch.setattr(pennylane_api.urllib.request, "urlopen", faux)
    monkeypatch.setattr(pennylane_api.time, "sleep", lambda s: None)
    monkeypatch.setattr(ecriture.urllib.request, "urlopen", faux)
    # sans jeton de lecture, le jeton d'écriture est refusé ; sans autorisation cochée aussi
    assert "Déposer d&#39;abord le jeton de lecture" in c.post("/dossiers/HALLES/jeton", data={"type": "ecriture", "jeton": ECRITURE, "autorise": "oui"}).text
    c.post("/dossiers/HALLES/jeton", data={"jeton": LECTURE})
    assert "Cocher l&#39;autorisation" in c.post("/dossiers/HALLES/jeton", data={"type": "ecriture", "jeton": ECRITURE}).text
    assert "celui de lecture" in c.post("/dossiers/HALLES/jeton", data={"type": "ecriture", "jeton": LECTURE, "autorise": "oui"}).text
    # un jeton d'écriture d'une autre société est refusé et retiré du coffre
    r = c.post("/dossiers/HALLES/jeton", data={"type": "ecriture", "jeton": AUTRE, "autorise": "oui"})
    assert r.status_code == 400 and "refusé et retiré du coffre" in r.text and ("console-loyers", "PENNYLANE_TOKEN_HALLES_ECRITURE") not in coffre.contenu
    r = c.post("/dossiers/HALLES/jeton", data={"type": "ecriture", "jeton": ECRITURE, "autorise": "oui"})
    assert "même société que le jeton de lecture" in r.text and coffre.contenu[("console-loyers", "PENNYLANE_TOKEN_HALLES_ECRITURE")] == ECRITURE
    assert ECRITURE not in r.text and "billing_subscriptions:all" in r.text
    # une gestionnaire ne dépose pas de jeton
    gestion = client_connecte(creer_app(prod, AUJ), prod, "gestion")
    assert gestion.post("/dossiers/HALLES/jeton", data={"type": "ecriture", "jeton": ECRITURE, "autorise": "oui"}).status_code == 403
    # base de test : simulée tant que le dossier n'est pas déclaré environnement de test
    db.copier_vers_test(prod, test)
    t = client_connecte(creer_app(test, AUJ), test)
    page = t.get("/baux/1/abonnement").text
    assert "Simuler la création" in page
    empreinte = page.split('name="empreinte" value="')[1].split('"')[0]
    t.post("/baux/1/abonnement", data={"empreinte": empreinte, "confirmation": "B01"})       # une simulation d'abord
    assert db.connecter(test).execute("SELECT mode FROM envois").fetchone()["mode"] == "simulation" and not etat["posts"]
    etat["sandbox"] = False
    assert "ne confirme pas un environnement de test" in t.post("/dossiers/HALLES/sandbox").text
    etat["sandbox"] = True
    assert "Dossier déclaré environnement de test Pennylane" in t.post("/dossiers/HALLES/sandbox").text
    t.post("/actions/synchroniser")
    page = t.get("/baux/1/abonnement").text
    assert "Créer l’abonnement dans Pennylane" in page and "Jeton d&#39;écriture déposé pour ce dossier" in page
    empreinte = page.split('name="empreinte" value="')[1].split('"')[0]
    r = t.post("/baux/1/abonnement", data={"empreinte": empreinte, "confirmation": "B01"}, follow_redirects=False)
    assert r.status_code == 303 and len(etat["posts"]) == 1 and etat["posts"][0][1] == ECRITURE
    e = db.connecter(test).execute("SELECT mode, etat FROM envois ORDER BY id DESC").fetchone()
    assert (e["mode"], e["etat"]) == ("pennylane", "créé")                       # la simulation antérieure n'a pas bloqué
    # la production n'a rien vu de cet envoi, et la déclaration se retire
    assert db.connecter(prod).execute("SELECT COUNT(*) FROM envois").fetchone()[0] == 0
    assert "Déclaration retirée" in t.post("/dossiers/HALLES/sandbox", data={"action": "retirer"}).text
    assert "Mode simulation" in t.get("/baux/1/abonnement").text                 # de nouveau simulé depuis la base de test
