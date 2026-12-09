"""Outils de test de la console : un client web déjà connecté."""
from fastapi.testclient import TestClient

from console import comptes, db

MOT_DE_PASSE = "phrase de test assez longue"


def client_connecte(app, chemin_db, role: str = "administrateur", identifiant: str | None = None) -> TestClient:
    """Crée le compte s'il manque, se connecte, et envoie l'en-tête Origin qu'un navigateur envoie."""
    identifiant = identifiant or f"test.{role}"
    cx = db.connecter(chemin_db)
    if not cx.execute("SELECT 1 FROM utilisateurs WHERE identifiant=?", (identifiant,)).fetchone():
        comptes.creer(cx, identifiant, f"Test {role}", role, MOT_DE_PASSE)
    c = TestClient(app, headers={"origin": "http://testserver"})
    r = c.post("/connexion", data={"identifiant": identifiant, "mot_de_passe": MOT_DE_PASSE}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return c


def identite(req, societe_id: int = 179821, sandbox: bool = False) -> dict:
    """Réponse de GET /me au format constaté le 09/12/2026 ; droits d'écriture si le jeton est un jeton d'écriture."""
    jeton = (req.get_header("Authorization") or "").removeprefix("Bearer ")
    ecrit = "ecriture" in jeton
    return {"user": {"id": 1, "first_name": "Test", "last_name": "Test", "email": "test@example.invalid", "locale": "fr"},
            "company": {"id": societe_id, "name": ("Sandbox Société" if sandbox else "SCI des Halles"),
                        "reg_no": (f"sandbox-{societe_id}" if sandbox else "123456789"), "accounting_logic": "FR_PCG", "trade_name": None},
            "scopes": (["billing_subscriptions:all", "customer_invoices:all"] if ecrit
                       else ["billing_subscriptions:readonly", "customer_invoices:readonly", "customers:readonly"])}
