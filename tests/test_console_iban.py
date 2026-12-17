"""Coordonnées bancaires : elles viennent du pied de page du modèle de facture, que la console reconduit sans le contrôler.
Un IBAN écrit en toutes lettres dans un texte de l'abonnement existant survit tout de même à la création."""
from tests.test_console_lot import PARAMETRES, _corps, base   # noqa: F401  (fixture)

from console import ecriture, rapprochement as rp

IBAN = "FR76 3000 6000 0112 3456 7890 189"          # IBAN d'exemple, clé valide
AUTRE = "DE89 3704 0044 0532 0130 00"


def test_lecture_des_iban():
    assert rp.ibans(f"Règlement par virement : {IBAN} – BIC AGRIFRPP") == [IBAN.replace(" ", "")]
    assert rp.ibans("IBAN : FR7630006000011234567890189BIC AGRIFRPP") == [IBAN.replace(" ", "")]     # mot collé à la suite
    assert rp.ibans("FR76 3000 6000 0112 3456 7890 188") == []                  # clé fausse : ce n'est pas un IBAN
    assert rp.ibans("ILC 2022 T4 : 126,05 – Révision au 01/04/2026") == [] and rp.ibans(None) == []
    assert rp.ibans("TVA FR12345678901 Loyer du 01/01/2027 au 31/03/2027") == []      # un numéro de TVA n'est pas un IBAN
    assert rp.ibans("Compte FR76 3000 6000 0112 3456 7890 189 Loyer") == [IBAN.replace(" ", "")]
    assert rp.ibans(f"{IBAN}\n{AUTRE}\n{IBAN}") == [IBAN.replace(" ", ""), AUTRE.replace(" ", "")]
    assert rp.iban_lisible(IBAN.replace(" ", "")) == IBAN
    # seules les lignes bancaires de l'ancienne mention sont reportées, et rien si l'IBAN est déjà dans la nouvelle
    ancienne = f"ILC 2019 T1 : 114,64\nVirement sur le compte {IBAN}\nBIC : AGRIFRPP"
    assert rp.lignes_bancaires(ancienne, "Suivi des révisions") == [f"Virement sur le compte {IBAN}", "BIC : AGRIFRPP"]
    assert rp.lignes_bancaires(ancienne, f"Suivi\n{IBAN}") == [] and rp.lignes_bancaires("BIC : AGRIFRPP", "Suivi") == []


def test_iban_de_la_mention_reporte_dans_la_nouvelle(base):
    mention = f"Ancienne mention saisie à la main\nIBAN : {IBAN}\nBIC : AGRIFRPP"
    _, c, cx, _ = base(True, {**PARAMETRES, "mention": mention})
    page = c.get("/baux/1/abonnement").text
    donnees = _corps(page, "billing_subscriptions")["customer_invoice_data"]
    # la mention devient le suivi des révisions, et les deux lignes bancaires sont reportées à la fin
    assert donnees["special_mention"].startswith("ILC 2022 T4")
    assert donnees["special_mention"].endswith(f"IBAN : {IBAN}\nBIC : AGRIFRPP")
    assert "IBAN de l&#39;abonnement existant" not in page and "Coordonnées bancaires" not in page       # reporté sans bruit
    rappel = _corps(c.get("/baux/1/rappel").text, "customer_invoices")
    assert rappel["special_mention"].endswith(f"IBAN : {IBAN}\nBIC : AGRIFRPP")


def test_iban_du_texte_libre_reconduit_tel_quel(base):
    _, c, cx, _ = base(True, {**PARAMETRES, "texte_libre": f"Virement : {IBAN}"})
    page = c.get("/baux/1/abonnement").text
    assert _corps(page, "billing_subscriptions")["customer_invoice_data"]["pdf_invoice_free_text"] == f"Virement : {IBAN}"
    assert "Coordonnées bancaires" not in page and "reportée(s)" not in page


def test_le_modele_de_facture_est_reconduit_et_montre(base):
    _, c, cx, _ = base(True, PARAMETRES)
    page = c.get("/baux/1/abonnement").text
    assert "Aucun IBAN" not in page and "Coordonnées bancaires" not in page and "modèle de facture n° 77" in page
    assert _corps(page, "billing_subscriptions")["customer_invoice_data"]["customer_invoice_template_id"] == 77
    societe = c.get("/dossiers/HALLES/abonnements").text
    assert "Modèle de facture et paiement" in societe and "n° 77 · 1 abonnement(s)" in societe and "pied de page" in societe
    controle = c.get("/controle").text                        # pour information, tout en bas, sans écart
    assert "Modèles de facture utilisés" in controle and "n° 77" in controle and "Coordonnées bancaires" not in controle
    assert controle.index("Par société") < controle.index("Modèles de facture utilisés")
    assert not [e for e in c.get("/api/ecarts").json() if e["type"] == "IBAN"]


def test_carte_de_la_societe(base):
    _, c, cx, _ = base(True, {**PARAMETRES, "texte_libre": f"Virement : {IBAN}"})
    page = c.get("/dossiers/HALLES/abonnements").text
    assert "Modèle de facture et paiement" in page and f"« Virement : {IBAN} »" in page and "IBAN non lu" not in page


def test_iban_perdu_bloque_la_creation():
    # l'IBAN est sur la description d'une ligne, et les lignes ne peuvent pas être recopiées : création bloquée
    lignes = [{**PARAMETRES["lignes"][0], "prix": "2246.77", "description": f"Virement : {IBAN}"}]
    modele = {"id": 9, "parametres": {**PARAMETRES, "lignes": lignes}}
    repris = rp.reprendre_lignes(modele, {"periodicite": "Mensuelle", "charges_annuelles": 1200.0}, 100.0)
    assert repris["lignes"] is None
    corps = {"customer_invoice_data": {"special_mention": "Suivi", "invoice_lines": [{"label": "Loyer"}]}}
    reprise = rp._reprise(modele, repris, "Suivi", corps, [])
    assert reprise["ibans"] == [{"iban": IBAN, "ou": "ligne « Loyer mensuel »", "repris": False}]
    c = ecriture.controles_iban({"reprise": reprise, "corps": corps})[0]
    assert (c.ok, c.bloquant) == (False, True) and IBAN in c.detail
    # sur une facture de rappel, née en brouillon, l'absence est signalée sans bloquer
    c = ecriture.controles_iban({"reprise": reprise, "corps": {"special_mention": "Rappel", "invoice_lines": []}})[0]
    assert (c.ok, c.bloquant) == (False, False) and "brouillon" in c.detail
    # garde-fou silencieux : tant que rien ne se perd, aucun contrôle n'est affiché
    assert ecriture.controles_iban({"reprise": {**reprise, "ibans": [{**reprise["ibans"][0], "repris": True}]}, "corps": corps}) == []
    assert ecriture.controles_iban({"reprise": {**reprise, "ibans": []}, "corps": corps}) == []


def test_reponse_de_pennylane_iban_et_modele():
    donnees = {"customer_invoice_template_id": 77, "special_mention": f"Suivi\n{IBAN}",
               "invoice_lines": [{"raw_currency_unit_price": "100.00", "quantity": 1}]}
    corps = {"mode": {"type": "finalized"}, "customer_invoice_data": donnees}
    rep = lambda **k: {"mode": "finalized", "customer_invoice_data": {"currency_amount_before_tax": "100.0", **k}}
    assert ecriture.verifier_reponse("abonnement", corps, rep()).startswith("Conforme")            # textes absents de la réponse
    assert ecriture.verifier_reponse("abonnement", corps, rep(special_mention=f"Suivi\n{IBAN}",
                                                               customer_invoice_template={"id": 77})).startswith("Conforme")
    assert "IBAN" in ecriture.verifier_reponse("abonnement", corps, rep(special_mention="Suivi"))
    assert "modèle de facture n° 12" in ecriture.verifier_reponse("abonnement", corps, rep(customer_invoice_template={"id": 12}))


def test_modeles_de_facture_de_la_societe():
    class S:                                                     # situation réduite à ce que la synthèse lit
        def __init__(self, i, modele, texte=""):
            self.bail, self.ecarts = {"id": i, "code": f"B{i:02d}", "locataire": "L"}, []
            self.courant = {"id": 100 + i, "parametres": {"modele": modele, "texte_libre": texte, "mention": IBAN, "lignes": []}}
    sits = [S(1, 77), S(2, 77, "Payable à réception"), S(3, 12), S(4, None)]
    m = rp.modeles_de_facture(sits)
    assert m["modeles"] == [{"id": 77, "nb": 2, "baux": ["B01", "B02"]}, {"id": 12, "nb": 1, "baux": ["B03"]}]
    assert m["sans"] == ["B04"] and m["textes"] == [{"texte": "Payable à réception", "nb": 1, "baux": ["B02"]}] and m["divers"] and m["lus"] == 4
    assert not any(s.ecarts for s in sits)                       # une information, jamais un écart : l'IBAN n'est plus contrôlé
    uniforme = rp.modeles_de_facture([S(1, 77), S(2, 77)])
    assert not uniforme["divers"] and uniforme["sans"] == [] and uniforme["textes"] == []


# ------------------------------------------------------------------ conditions et moyen de paiement choisis à la création
def test_choix_du_paiement_sur_la_page_de_creation(base):
    _, c, cx, _ = base(True, PARAMETRES)                     # abonnement existant : 30 jours, prélèvement GoCardless
    page = c.get("/baux/1/abonnement").text
    corps = _corps(page, "billing_subscriptions")
    assert (corps["payment_conditions"], corps["payment_method"]) == ("30_days", "gocardless_direct_debit")
    assert "Conditions et moyen de paiement" in page and "repris de l’abonnement n°" in page
    assert "Prélèvement GoCardless" in page and "Paiement différent" not in page
    # choix sur la page : le corps change, le contrôle le dit, le formulaire de confirmation le porte
    page = c.get("/baux/1/abonnement?conditions=upon_receipt&paiement=offline").text
    corps = _corps(page, "billing_subscriptions")
    assert (corps["payment_conditions"], corps["payment_method"]) == ("upon_receipt", "offline")
    assert "Paiement différent de l&#39;abonnement existant" in page and "Moyen : prélèvement GoCardless → hors prélèvement" not in page and "moyen : prélèvement GoCardless → hors prélèvement" in page
    assert 'name="paiement" value="offline"' in page and "choisi sur cette page" in page
    # prélèvement SEPA du compte pro : ce que dit le schéma de Pennylane est rappelé
    page = c.get("/baux/1/abonnement?paiement=pro_account_sepa_core").text
    assert _corps(page, "billing_subscriptions")["payment_method"] == "pro_account_sepa_core"
    assert "mandat SEPA Core" in page
    # une valeur hors du schéma est ignorée : l'abonnement existant s'applique
    corps = _corps(c.get("/baux/1/abonnement?paiement=cheque&conditions=90_days").text, "billing_subscriptions")
    assert (corps["payment_conditions"], corps["payment_method"]) == ("30_days", "gocardless_direct_debit")


def test_le_choix_doit_accompagner_la_confirmation(base):
    import re
    _, c, cx, _ = base(True, PARAMETRES)
    page = c.get("/baux/1/abonnement?paiement=offline").text
    empreinte = re.search(r'name="empreinte" value="([0-9a-f]+)"', page).group(1)
    # sans le choix, le corps recalculé n'est plus celui affiché : la création est refusée
    r = c.post("/baux/1/abonnement", data={"empreinte": empreinte, "confirmation": "B01"})
    assert r.status_code == 409 and "La situation a changé" in r.text
    r = c.post("/baux/1/abonnement", data={"empreinte": empreinte, "confirmation": "B01", "paiement": "offline"},
               follow_redirects=False)
    assert r.status_code == 303
    envoi = cx.execute("SELECT corps FROM envois ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert '"payment_method": "offline"' in envoi


def test_reponse_de_pennylane_moyen_de_paiement():
    donnees = {"invoice_lines": [{"raw_currency_unit_price": "100.00", "quantity": 1}]}
    corps = {"mode": {"type": "finalized"}, "payment_method": "offline", "payment_conditions": "30_days", "customer_invoice_data": donnees}
    rep = lambda **k: {"mode": "finalized", "customer_invoice_data": {"currency_amount_before_tax": "100.0"}, **k}
    assert ecriture.verifier_reponse("abonnement", corps, rep(payment_method="offline", payment_conditions="30_days")).startswith("Conforme")
    assert "moyen de paiement « prélèvement SEPA" in ecriture.verifier_reponse("abonnement", corps, rep(payment_method="pro_account_sepa_core"))
    assert "conditions de paiement « à réception »" in ecriture.verifier_reponse("abonnement", corps, rep(payment_conditions="upon_receipt"))


def test_synthese_des_paiements_de_la_societe(base):
    _, c, cx, _ = base(True, PARAMETRES)
    page = c.get("/dossiers/HALLES/abonnements").text
    assert "prélèvement GoCardless · 1 abonnement(s)" in page and "30 jours · 1 abonnement(s)" in page

