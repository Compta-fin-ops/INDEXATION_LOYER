"""Application web de la console (FastAPI, rendu serveur, aucun outillage JavaScript).

    python -m console demo      charge le portefeuille fictif
    python -m console serve     http://127.0.0.1:8000

Les baux sont saisis et calculés ici. Côté Pennylane, la console lit ; elle ne crée un abonnement que
sur confirmation explicite, verrous levés (console/ecriture.py), et ne modifie ni ne supprime jamais rien.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import sqlite3
import tempfile
import unicodedata
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from indexation_loyer import calcul
from indexation_loyer.baux import DECISIONS, INDICES, INDICES_BAIL, METHODES, PERIODICITES_FACTURATION, SANS_INDEXATION, TYPES_BAIL, est_gel

from . import (__version__, comptes, convenu, db, depot, ecriture, editions, garantie, import_tableur, jetons, pieces, projection,
               rapprochement as rp, referentiel, simulation)

ICI = Path(__file__).resolve().parent
STATUTS_ABONNEMENT = {"in_progress": "en cours", "not_started": "programmé", "finished": "terminé", "stopped": "arrêté",
                      "draft": "brouillon", "pending": "en attente"}
MODES = {"awaiting_validation": "brouillon à valider", "finalized": "finalisée", "email": "finalisée et envoyée"}
TYPES = {
    "REVISION_NON_REPERCUTEE": "Révision non répercutée", "TERME_ECHU": "Abonnement à terme échu",
    "SANS_ABONNEMENT": "Bail sans abonnement", "ECHEANCE_MANQUANTE": "Échéance non facturée",
    "DOUBLON": "Abonnements en doublon", "MONTANT": "Montant à vérifier",
    "PRODUIT": "Produit de facturation", "DEPOT": "Dépôt de garantie", "NON_BORNE": "Abonnement non borné", "RENOUVELLEMENT": "Période suivante à préparer",
    "FACTURE_BROUILLON": "Facture en brouillon", "ABONNEMENT_BROUILLON": "Abonnement en brouillon",
    "PERIODICITE": "Périodicité différente", "ORPHELIN": "Abonnement sans bail",
    "INDICE_ATTENDU": "Indice attendu", "GEL": "Révision gelée", "FIN_BAIL": "Terme du bail", "DEMARRAGE": "Abonnement programmé",
    "CONTINUITE": "Enchaînement des abonnements", "MONTANT_SUIVANT": "Montant de l'abonnement suivant",
    "APRES_SORTIE": "Abonnement après la sortie", "CLIENT": "Client Pennylane", "TVA": "Taux de TVA", "MODE": "Mode de finalisation",
    "LOYER_CONVENU": "Loyer convenu, hors bail", "POINT_ANNUEL": "Point annuel sur un loyer convenu",
}
SUIVI_LOCATAIRE = ("POINT_ANNUEL", "LOYER_CONVENU", "DEPOT")      # écarts qui relèvent du suivi du locataire, pas de la concordance avec Pennylane


def _eur(x, decimales: int = 0) -> str:
    if x is None or x == "":
        return "—"
    x = round(x, decimales) + 0.0          # + 0.0 : pas de « -0 »
    return f"{x:,.{decimales}f}".replace(",", chr(0x202f)).replace(".", ",") + chr(0xa0) + "€"


def _date_fr(v) -> str:
    d = rp._d(v)
    return d.strftime("%d/%m/%Y") if d else "—"


FICTIF = "portefeuille fictif"
TEMOIN_BASE = "console_session"
LIBRES = ("/connexion",)                     # seules pages servies sans session
RE_VARIABLE_JETON = re.compile(r"^PENNYLANE_TOKEN_[A-Z0-9_]+$")


TAILLE_REQUETE_MAX = 30 * 1024 * 1024       # une pièce jointe pèse 25 Mo au plus
DELAI_CORPS = 30                             # secondes laissées à un formulaire pour arriver en entier
ENTETES = {"X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                                      "img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"}


def creer_app(chemin_db: Path | str = db.CHEMIN_DEFAUT, aujourdhui: date | None = None,
              chemin_indices: Path | None = None, stockage: Path | None = None, hotes: set[str] | None = None,
              releve_insee=None) -> FastAPI:
    """`hotes` : noms sous lesquels la console accepte d'être appelée (en-tête Host). Aucun : pas de contrôle (tests).
    `releve_insee` : fonction qui interroge l'INSEE et retourne ses observations ; « Actualiser » l'appelle après avoir
    relu Pennylane. Aucune : « Actualiser » ne relit que Pennylane (tests, démonstration)."""
    stockage = Path(stockage) if stockage else (
        db.RACINE / "data" / "pieces" if str(chemin_db) == ":memory:" else Path(chemin_db).parent / "pieces")
    app = FastAPI(title="Console des loyers", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")
    gabarits = Jinja2Templates(directory=ICI / "templates")
    gabarits.env.filters.update(eur=_eur, eur2=lambda x: _eur(x, 2), date_fr=_date_fr,
                                pct=lambda x: f"{x * 100:.0f} %".replace(".", ","))
    cx = db.connecter(chemin_db)
    jour = lambda: aujourdhui or date.today()
    ENV = db.environnement(cx)                           # production | test, inscrit dans la base
    TEMOIN = TEMOIN_BASE + ("_test" if ENV == "test" else "")    # deux consoles sur le même poste : deux sessions distinctes

    if cx.execute("SELECT 1 FROM reglages WHERE cle='validation_depuis'").fetchone() is None:
        # la validation du bailleur est exigée pour les révisions prenant effet à partir de ce jour : les précédentes
        # sont réputées validées, sinon toute la facturation déjà en place serait bloquée d'un coup
        cx.execute("INSERT INTO reglages (cle, valeur) VALUES ('validation_depuis', ?)", (jour().isoformat(),))
        cx.commit()
    VALIDATION_DEPUIS = date.fromisoformat(cx.execute("SELECT valeur FROM reglages WHERE cle='validation_depuis'").fetchone()["valeur"])
    CONTROLE_VALIDATION = "Révision validée par le bailleur"
    CONTROLE_POINT = "Point annuel fait sur le loyer convenu"

    verrous: dict = {}

    def role_requis(methode: str, chemin: str) -> str:
        if chemin.startswith("/dossiers/") and chemin.endswith(("/archiver", "/desarchiver")) and methode == "POST":
            return "administrateur"                      # archiver une société retire aussi ses jetons
        if chemin.startswith("/utilisateurs") or (chemin.endswith(("/jeton", "/sandbox", "/mode-finalisation", "/acquitter", "/supprimer")) and methode == "POST"):
            return "administrateur"                      # comptes, jetons Pennylane, mode de finalisation, envoi incertain acquitté
        if methode in ("GET", "HEAD", "OPTIONS") or chemin in ("/compte", "/deconnexion"):
            return "lecture"
        if chemin.endswith(("/abonnement", "/rappel", "/archiver", "/desarchiver")) or chemin == "/creations":   # création dans Pennylane, archivage
            return "validation"
        return "gestion"

    def meme_origine(request: Request) -> bool:
        """Un formulaire doit venir de la console elle-même : en-tête Origin, à défaut Referer, obligatoire."""
        source = request.headers.get("origin") or request.headers.get("referer")
        return bool(source) and urllib.parse.urlsplit(source).netloc == request.headers.get("host")

    @app.middleware("http")
    async def garde(request: Request, suite):
        reponse = await filtrer(request, suite)
        for nom, valeur in ENTETES.items():              # sur toutes les réponses, refus compris
            reponse.headers.setdefault(nom, valeur)
        if not request.url.path.startswith("/static/"):
            reponse.headers.setdefault("Cache-Control", "no-store")
        return reponse

    async def filtrer(request: Request, suite):
        chemin, lecture = request.url.path, request.method in ("GET", "HEAD", "OPTIONS")
        if hotes is not None and (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower() not in hotes:
            return PlainTextResponse("Requête refusée : nom d'hôte inconnu de la console.", status_code=400)
        if chemin.startswith("/static/"):
            return await suite(request)
        if not lecture and not meme_origine(request):
            return PlainTextResponse("Requête refusée : elle ne vient pas de la console.", status_code=403)
        if not lecture:                                  # corps borné, et arrivé en entier avant de bloquer la console pour lui
            try:
                taille = int(request.headers.get("content-length") or 0)
            except ValueError:
                taille = -1
            if taille < 0 or taille > TAILLE_REQUETE_MAX or "chunked" in (request.headers.get("transfer-encoding") or "").lower():
                return PlainTextResponse("Requête refusée : trop volumineuse ou de taille inconnue.", status_code=413)
        u = comptes.session(cx, request.cookies.get(TEMOIN))
        request.state.utilisateur = u
        if chemin not in LIBRES:
            if u is None:
                if lecture and not chemin.startswith("/api/"):
                    cible = chemin + ("?" + request.url.query if request.url.query else "")
                    return RedirectResponse("/connexion?" + urllib.parse.urlencode({"suite": cible}), status_code=303)
                return PlainTextResponse("Session absente ou expirée : se reconnecter.", status_code=401)
            if u["doit_changer"] and chemin not in ("/compte", "/deconnexion"):
                return RedirectResponse("/compte", status_code=303)
            requis = role_requis(request.method, chemin)
            if not comptes.peut(u["role"], requis):
                return gabarits.TemplateResponse(request, "refus.html", contexte(request, page="", requis=requis), status_code=403)
        if not lecture and not chemin.endswith(("/desarchiver", "/supprimer")):
            vise = re.match(r"^/dossiers/([A-Za-z0-9_]+)(?:/|$)", chemin)
            bail_vise = re.match(r"^/baux/(\d+)(?:/|$)", chemin)
            code_vise = vise.group(1).upper() if vise else None
            if bail_vise:
                ligne = cx.execute("SELECT dossier FROM baux WHERE id=?", (int(bail_vise.group(1)),)).fetchone()
                code_vise = ligne["dossier"] if ligne else None
            if code_vise and societe_archivee(code_vise):
                return PlainTextResponse("Société archivée : elle se consulte, elle ne se modifie plus. La désarchiver d'abord.", status_code=409)
        if not lecture:
            try:
                await asyncio.wait_for(request.body(), DELAI_CORPS)
            except asyncio.TimeoutError:
                return PlainTextResponse("Requête incomplète : le formulaire n'est pas arrivé en entier.", status_code=408)
        jeton_auteur = referentiel.auteur_courant.set(u["identifiant"] if u else "")
        verrou = verrous.setdefault(asyncio.get_running_loop(), asyncio.Lock())
        try:
            async with verrou:                           # une requête à la fois sur la base : pas d'écritures entremêlées
                return await suite(request)
        finally:
            referentiel.auteur_courant.reset(jeton_auteur)

    def societe_archivee(code: str) -> bool:
        r = cx.execute("SELECT archive FROM dossiers WHERE code=?", (code,)).fetchone()
        return r is not None and bool(r["archive"])

    def analyses(code: str | None = None, archives: bool = False) -> list[dict]:
        """Analyse de chaque dossier. Les baux archivés n'y entrent pas, sauf `archives=True` (fiche d'un bail archivé)."""
        return [rp.analyser_dossier(x["dossier"], x["baux"], x["abonnements"], x["factures"], jour(), liens=x["liens"],
                                    archives=[] if archives else x["archives"])
                for x in depot.charger(cx, code, jour(), chemin_indices, archives)]

    def table_indices() -> dict:
        return calcul.table_indices(referentiel.lire_indices(chemin_indices))

    def est_simule() -> bool:
        """Vrai tant que la base ne porte que le portefeuille fictif (ou rien) : aucun appel à Pennylane."""
        r = cx.execute("SELECT COUNT(*) AS n, SUM(source_referentiel<>?) AS reels FROM dossiers", (FICTIF,)).fetchone()
        return r["n"] > 0 and not r["reels"]

    def est_fictif(code: str) -> bool:
        r = cx.execute("SELECT source_referentiel FROM dossiers WHERE code=?", (code,)).fetchone()
        return r is not None and r["source_referentiel"] == FICTIF

    def sans_appel(code: str) -> bool:
        """Création simulée, sans aucun appel : dossier fictif ; ou base de test, sauf pour un dossier déclaré
        environnement de test Pennylane (Sandbox) par un administrateur."""
        if est_fictif(code):
            return True
        if ENV == "test":
            r = cx.execute("SELECT sandbox_confirme FROM dossiers WHERE code=?", (code,)).fetchone()
            return not (r and r["sandbox_confirme"])
        return False

    verifications: dict = {}

    def verifier_ecriture(code: str, d: dict) -> str | None:
        """Avant toute écriture réelle : le jeton d'écriture ouvre la même société Pennylane que le jeton de lecture,
        et, depuis une base de test, cette société est un environnement de test. Deux lectures de GET /me, mises en
        cache dix minutes par dossier. Retourne le motif du refus, ou None."""
        from .pennylane_api import ClientReel
        cle = (code, d.get("variable_jeton"))
        deja = verifications.get(cle)
        if deja and datetime.now() - deja < timedelta(minutes=10):
            return None
        lecture = ClientReel({code: d["variable_jeton"]}).tester_connexion(code)
        ecrit = ClientReel({code: ecriture.variable_jeton_ecriture(d["variable_jeton"])}).tester_connexion(code)
        sl, se = lecture.get("societe") or {}, ecrit.get("societe") or {}
        if not ecrit.get("jeton_present"):
            return "aucun jeton d'écriture pour ce dossier"
        if not se.get("societe_id") or not sl.get("societe_id"):
            return "Pennylane n'a pas confirmé l'identité des jetons (route /me) : réessayer, ou tester la connexion"
        if se["societe_id"] != sl["societe_id"]:
            return (f"le jeton d'écriture ouvre la société n° {se['societe_id']}, le jeton de lecture la société n° {sl['societe_id']} : "
                    "ils doivent viser le même dossier Pennylane")
        attendue = cx.execute("SELECT societe_pennylane AS s FROM dossiers WHERE code=?", (code,)).fetchone()
        if attendue and attendue["s"] and attendue["s"] != se["societe_id"]:
            return (f"les jetons ouvrent la société Pennylane n° {se['societe_id']}, alors que ce dossier a été rattaché à la société "
                    f"n° {attendue['s']} au dépôt de son jeton d'écriture : un administrateur doit redéposer le jeton d'écriture")
        if ENV == "test" and not se.get("sandbox"):
            return "depuis une base de test, la console n'écrit que dans un environnement de test Pennylane, et cette société n'en est pas un"
        verifications[cle] = datetime.now()
        return None


    async def formulaire(request: Request) -> dict[str, str]:
        return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}

    def contexte(request: Request, **kw) -> dict:
        derniere = cx.execute("SELECT MAX(horodatage) AS h, MAX(source) AS s FROM synchros").fetchone()
        simule = est_simule()
        return {"request": request, "version": __version__, "aujourdhui": jour(), "TYPES": TYPES,
                "utilisateur": getattr(request.state, "utilisateur", None), "ROLES": comptes.LIBELLES_ROLE,
                "STATUTS": STATUTS_ABONNEMENT, "MODES": MODES, "MODES_FINALISATION": ecriture.MODES_FINALISATION, "MOTIFS_CONVENU": convenu.MOTIFS, "EFFET_MODE": ecriture.EFFET_MODE,
                "GRAVITE": rp.LIBELLE_GRAVITE, "derniere_synchro": derniere["h"], "simule": simule, "DECISIONS_APPLIQUER": DECISIONS[0],
                "CONDITIONS": rp.LIBELLE_CONDITIONS, "PAIEMENTS": rp.LIBELLE_PAIEMENT,
                "environnement": ENV, "collectes": collectes(), "insee": etat_insee(), **kw}

    def etat_insee() -> dict | None:
        """Dernier relevé des indices fait depuis la console : {quand, message, echec}. None s'il n'y en a jamais eu."""
        r = {x["cle"]: x["valeur"] for x in cx.execute("SELECT cle, valeur FROM reglages WHERE cle IN ('insee_releve', 'insee_message')")}
        if "insee_releve" not in r:
            return None
        message = r.get("insee_message", "")
        return {"quand": r["insee_releve"], "message": message.replace("ÉCHEC : ", ""), "echec": message.startswith("ÉCHEC")}

    def collectes() -> dict[str, dict]:
        """Dernière collecte Pennylane de chaque dossier : date, volumes lus, ou message d'échec."""
        raccordes = {r["code"] for r in cx.execute("SELECT code, variable_jeton FROM dossiers WHERE archive IS NULL") if jetons.source(r["variable_jeton"])}
        return {r["dossier"]: dict(r) for r in cx.execute(
            """SELECT s.* FROM synchros s JOIN (SELECT dossier, MAX(id) AS id FROM synchros GROUP BY dossier) d ON d.id = s.id
               WHERE s.source='pennylane'""") if r["dossier"] in raccordes}        # un dossier sans jeton n'a pas d'échec à montrer

    def synthese(an: list[dict]) -> dict:
        ecarts = [e for a in an for e in a["ecarts"]]
        horizon = rp.echeancier(an, jour(), 60)
        return {
            "attendu": round(sum(a["attendu_annuel"] for a in an), 2),
            "facture": round(sum(a["facture_annuel"] for a in an), 2),
            "ecart": round(sum(a["ecart_annuel"] for a in an), 2),
            "nb_baux": sum(a["nb_baux"] for a in an), "nb_dossiers": len(an),
            "nb_ok": sum(a["nb_ok"] for a in an),
            "compte": {g: sum(a["compte"][g] for a in an) for g in rp.GRAVITES},
            "revisions_60j": sum(1 for l in horizon if l["nature"] == "Révision du loyer"),
            "sous_facturation": round(sum(e.montant for e in ecarts
                                          if e.type in ("REVISION_NON_REPERCUTEE", "TERME_ECHU", "SANS_ABONNEMENT")), 2),
        }

    # -------------------------------------------------------------------- comptes
    def destination(suite: str) -> str:
        return suite if suite.startswith("/") and not suite.startswith("//") and "\\" not in suite else "/"

    def page_connexion(request: Request, suite: str = "/", erreur: str = "", statut: int = 200):
        aucun = cx.execute("SELECT COUNT(*) AS n FROM utilisateurs").fetchone()["n"] == 0
        return gabarits.TemplateResponse(request, "connexion.html", contexte(
            request, page="", suite=destination(suite), erreur=erreur, aucun_compte=aucun), status_code=statut)

    @app.get("/connexion", response_class=HTMLResponse)
    def connexion(request: Request, suite: str = "/"):
        if request.state.utilisateur:
            return RedirectResponse(destination(suite), status_code=303)
        return page_connexion(request, suite)

    @app.post("/connexion")
    async def se_connecter(request: Request):
        champs = await formulaire(request)
        u, erreur = comptes.authentifier(cx, champs.get("identifiant", ""), champs.get("mot_de_passe", ""))
        if u is None:
            return page_connexion(request, champs.get("suite", "/"), erreur, 401)
        reponse = RedirectResponse(destination(champs.get("suite", "/")), status_code=303)
        reponse.set_cookie(TEMOIN, comptes.ouvrir_session(cx, u["id"]), httponly=True, samesite="lax",
                           secure=request.url.scheme == "https", max_age=int(comptes.DUREE_SESSION.total_seconds()), path="/")
        return reponse

    @app.post("/deconnexion")
    def se_deconnecter(request: Request):
        comptes.fermer_session(cx, request.cookies.get(TEMOIN))
        reponse = RedirectResponse("/connexion", status_code=303)
        reponse.delete_cookie(TEMOIN, path="/")
        return reponse

    @app.get("/compte", response_class=HTMLResponse)
    def compte(request: Request, erreur: str = ""):
        return gabarits.TemplateResponse(request, "compte.html", contexte(request, page="compte", erreur=erreur, message=""))

    @app.post("/compte")
    async def compte_mot_de_passe(request: Request):
        u, champs = request.state.utilisateur, await formulaire(request)
        erreur = ""
        if comptes.authentifier(cx, u["identifiant"], champs.get("actuel", ""))[0] is None:
            erreur = "Mot de passe actuel incorrect."
        elif champs.get("nouveau", "") != champs.get("confirmation", ""):
            erreur = "Les deux saisies du nouveau mot de passe diffèrent."
        elif champs.get("nouveau", "") == champs.get("actuel", ""):
            erreur = "Le nouveau mot de passe doit différer de l'actuel."
        else:
            try:
                comptes.changer_mot_de_passe(cx, u["id"], champs.get("nouveau", ""))
            except ValueError as exc:
                erreur = str(exc)
        if erreur:
            return gabarits.TemplateResponse(request, "compte.html", contexte(request, page="compte", erreur=erreur, message=""),
                                             status_code=400)
        referentiel.tracer(cx, "Mot de passe changé", u["identifiant"])
        cx.commit()
        reponse = RedirectResponse("/", status_code=303)             # les autres sessions sont tombées : on en rouvre une
        reponse.set_cookie(TEMOIN, comptes.ouvrir_session(cx, u["id"]), httponly=True, samesite="lax",
                           secure=request.url.scheme == "https", max_age=int(comptes.DUREE_SESSION.total_seconds()), path="/")
        return reponse

    def page_utilisateurs(request: Request, erreur: str = "", message: str = "", statut: int = 200):
        return gabarits.TemplateResponse(request, "utilisateurs.html", contexte(
            request, page="utilisateurs", erreur=erreur, message=message, LONGUEUR_MIN=comptes.LONGUEUR_MIN,
            comptes=[dict(r) for r in cx.execute("SELECT * FROM utilisateurs ORDER BY actif DESC, nom")],
            journal=[dict(r) for r in cx.execute(
                "SELECT * FROM historique WHERE action LIKE 'Compte%' OR action LIKE 'Mot de passe%' ORDER BY id DESC LIMIT 12")]),
            status_code=statut)

    @app.get("/utilisateurs", response_class=HTMLResponse)
    def utilisateurs(request: Request):
        return page_utilisateurs(request)

    @app.post("/utilisateurs")
    async def utilisateur_creer(request: Request):
        c = await formulaire(request)
        try:
            comptes.creer(cx, c.get("identifiant", ""), c.get("nom", ""), c.get("role", "lecture"), c.get("mot_de_passe", ""),
                          doit_changer=True)
        except ValueError as exc:
            return page_utilisateurs(request, erreur=str(exc), statut=400)
        referentiel.tracer(cx, "Compte créé", f"{comptes.normaliser(c.get('identifiant', ''))} · rôle {c.get('role', 'lecture')}")
        cx.commit()
        return page_utilisateurs(request, message="Compte créé. Le mot de passe provisoire devra être changé à la première connexion.")

    @app.post("/utilisateurs/{utilisateur_id}")
    async def utilisateur_modifier(request: Request, utilisateur_id: int):
        c = await formulaire(request)
        cible = cx.execute("SELECT * FROM utilisateurs WHERE id=?", (utilisateur_id,)).fetchone()
        if cible is None:
            raise HTTPException(404, "Compte inconnu")
        role, actif = c.get("role", cible["role"]), 1 if c.get("actif", str(cible["actif"])) == "1" else 0
        if role not in comptes.ROLES:
            return page_utilisateurs(request, erreur="Rôle inconnu.", statut=400)
        perd_admin = cible["role"] == "administrateur" and cible["actif"] and (role != "administrateur" or not actif)
        if perd_admin and comptes.nb_administrateurs(cx, sauf=utilisateur_id) == 0:
            return page_utilisateurs(request, erreur="Refusé : il doit rester au moins un administrateur actif.", statut=400)
        faits = []
        if c.get("mot_de_passe"):
            try:
                comptes.changer_mot_de_passe(cx, utilisateur_id, c["mot_de_passe"], doit_changer=True)
            except ValueError as exc:
                return page_utilisateurs(request, erreur=str(exc), statut=400)
            faits.append("mot de passe provisoire réinitialisé")
        if role != cible["role"]:
            faits.append(f"rôle {cible['role']} → {role}")
        if actif != cible["actif"]:
            faits.append("réactivé" if actif else "désactivé")
        cx.execute("UPDATE utilisateurs SET role=?, actif=?, nom=? WHERE id=?",
                   (role, actif, c.get("nom", "").strip() or cible["nom"], utilisateur_id))
        if not actif or role != cible["role"]:
            cx.execute("DELETE FROM sessions WHERE utilisateur_id=?", (utilisateur_id,))    # effet immédiat
        if faits:
            referentiel.tracer(cx, "Compte modifié", f"{cible['identifiant']} · " + ", ".join(faits))
        cx.commit()
        return page_utilisateurs(request, message=f"{cible['identifiant']} : " + (", ".join(faits) or "aucun changement") + ".")

    def pilotage(an: list[dict], horizon: int) -> list[dict]:
        """Réindexations à piloter : révisions échues sans indice, et prochaine révision de chaque bail dans l'horizon.

        Chaque ligne dit où en est la préparation : indice publié ou non, décision de gel, courrier envoyé,
        abonnement de la période suivante déjà créé dans Pennylane."""
        table = table_indices()
        lignes = []
        for a in an:
            for sit in a["situations"]:
                b = sit.bail
                candidates = []
                if b.get("calcule") and b.get("date_effet"):
                    dec = referentiel.decisions_du_bail(cx, b["id"])
                    _, revs = referentiel.reviser(b, table, {n: d["decision"] for n, d in dec.items()}, jour())
                    en_retard = [l for l in revs if l.statut == calcul.STATUT_ATTENDU]
                    prochaine = next((l for l in revs if l.echeance.date_revision > jour()), None)
                    for l in [*en_retard[-1:], *([prochaine] if prochaine else [])]:
                        d = dec.get(l.echeance.numero, {})
                        candidates.append({"date": l.echeance.date_revision, "numero": l.echeance.numero,
                                           "indice": f"{b['indice']} {l.echeance.trimestre_reference}",
                                           "publie": l.indice_reference is not None, "gel": est_gel(l.decision),
                                           "avant": l.loyer_precedent, "apres": l.loyer_retenu, "variation": l.variation_pct,
                                           "courrier_le": d.get("courrier_le"), "commentaire": d.get("commentaire") or "",
                                           "valeur": l.indice_reference, "precedent": l.trimestre_precedent_effectif,
                                           "valeur_precedente": l.indice_precedent, "decision_saisie": bool(d),
                                           "cle": l.echeance.numero, "decision": l.decision,
                                           "valide": validation(b, l.echeance.date_revision, l.echeance.numero),
                                           "depot": None if est_gel(l.decision) else garantie.pour_revision(
                                               b, l.loyer_precedent, l.loyer_retenu, l.echeance.date_revision)})
                elif b.get("date_prochaine_revision"):            # bail aux valeurs importées : pas de détail de calcul
                    candidates.append({"date": rp._d(b["date_prochaine_revision"]), "numero": None, "indice": b.get("indice") or "",
                                       "publie": b.get("loyer_prochain_annuel") is not None, "gel": False,
                                       "avant": b.get("loyer_attendu_annuel"), "apres": b.get("loyer_prochain_annuel"),
                                       "variation": None, "courrier_le": None, "commentaire": "", "valeur": None,
                                       "precedent": "", "valeur_precedente": None, "decision_saisie": False, "depot": None,
                                       "cle": -rp._d(b["date_prochaine_revision"]).toordinal(), "decision": DECISIONS[0],
                                       "valide": validation(b, rp._d(b["date_prochaine_revision"]))})
                for c in candidates:
                    jours = (c["date"] - jour()).days
                    if jours > horizon:
                        continue
                    debut_suivant = rp._d(sit.suivant.get("debut")) if sit.suivant else None
                    abonnement_pret = c["date"] > jour() and debut_suivant is not None and debut_suivant >= c["date"]
                    if not c["publie"] and not c["gel"]:
                        etat = "retard" if jours < 0 else "attente"
                    elif c["date"] <= jour():
                        continue                          # révision échue et chiffrée : c'est l'affaire des écarts
                    elif c["gel"]:
                        etat = "faite" if c["courrier_le"] else "a_faire"
                    else:
                        etat = "faite" if c["courrier_le"] and abonnement_pret else "a_faire"
                    lignes.append({**c, "jours": jours, "bail": b, "dossier": a["dossier"], "abonnement_pret": abonnement_pret, "etat": etat})
        ordre = {"retard": 0, "a_faire": 1, "attente": 2, "faite": 3}
        return sorted(lignes, key=lambda l: (ordre[l["etat"]], l["date"]))

    FILTRES_BAUX = {"corriger": "À corriger", "regulariser": "À régulariser"}

    PERIODES = {"mois": "Mois en cours", "mois_suivant": "Mois prochain", "trimestre": "Trimestre à venir (3 prochains mois)",
                "annee": "Année civile en cours", "annee_suivante": "Année civile suivante", "perso": "Période personnalisée"}
    INDICES_DISPO = {"publie": "Indice publié", "attendu": "Indice pas encore publié", "fixe": "Sans indexation (loyer fixe)"}

    def bornes(periode: str, du: str, au: str) -> tuple[date | None, date | None]:
        j = jour()
        debut_mois = date(j.year, j.month, 1)
        if periode == "mois":
            return debut_mois, rp.ajouter_mois(debut_mois, 1) - timedelta(days=1)
        if periode == "mois_suivant":
            return rp.ajouter_mois(debut_mois, 1), rp.ajouter_mois(debut_mois, 2) - timedelta(days=1)
        if periode == "trimestre":
            return j, rp.ajouter_mois(j, 3)
        if periode == "annee":
            return date(j.year, 1, 1), date(j.year, 12, 31)
        if periode == "annee_suivante":
            return date(j.year + 1, 1, 1), date(j.year + 1, 12, 31)
        if periode == "perso":
            lire = lambda v: date.fromisoformat(v) if v else None
            try:
                return lire(du), lire(au)
            except ValueError:
                return None, None
        return None, None

    def composer(an: list[dict], filtre: str = "", mot: str = "", debut: date | None = None, fin: date | None = None,
                 indice: str = "", periode: str = "", horizon: int = 90) -> tuple[list[dict], dict]:
        """Lignes de la liste des baux, société par société, et compteurs des tuiles. Sert à l'accueil et à la page
        d'une société : même tableau, mêmes états."""
        pilote = pilotage(an, horizon)
        pilotes = {l["bail"]["id"] for l in pilote}
        etats: dict[int, set] = {}
        for a in an:
            for e in a["ecarts"]:
                if e.bail_id is None or e.gravite == "info" or e.type in SUIVI_LOCATAIRE or (e.type == "RENOUVELLEMENT" and e.bail_id in pilotes):
                    continue
                etats.setdefault(e.bail_id, set()).add("corriger" if e.gravite == "bloquant" else "regulariser")
        for l in pilote:
            if l["etat"] == "a_faire":
                etats.setdefault(l["bail"]["id"], set()).add("preparer")
            elif l["etat"] in ("attente", "retard"):
                etats.setdefault(l["bail"]["id"], set()).add("attente")
        table = table_indices()

        def reindexation(sit) -> dict | None:
            """La réindexation à montrer : celle de la période choisie ; sans période, une révision échue dont l'indice
            manque, sinon la prochaine."""
            b = sit.bail
            if not (b.get("calcule") and b.get("date_effet")):
                return reindexation_importee(sit)
            dec = referentiel.decisions_du_bail(cx, b["id"])
            _, revs = referentiel.reviser(b, table, {n: d["decision"] for n, d in dec.items()}, jour())
            if debut or fin:
                l = next((x for x in revs if (debut is None or x.echeance.date_revision >= debut)
                          and (fin is None or x.echeance.date_revision <= fin)), None)
            else:
                l = next((x for x in revs if x.statut == calcul.STATUT_ATTENDU), None) or next(
                    (x for x in revs if x.echeance.date_revision > jour()), None)
            if l is None:
                return None
            d = dec.get(l.echeance.numero, {})
            suivant = rp._d(sit.suivant.get("debut")) if sit.suivant else None
            return {"date": l.echeance.date_revision, "jours": (l.echeance.date_revision - jour()).days, "numero": l.echeance.numero,
                    "indice": f"{b['indice']} {l.echeance.trimestre_reference.replace('-', ' ')}", "publie": l.indice_reference is not None,
                    "gel": est_gel(l.decision), "avant": l.loyer_precedent, "apres": l.loyer_retenu, "variation": l.variation_pct,
                    "courrier_le": d.get("courrier_le"), "courrier": l.loyer_precedent is not None and l.statut != calcul.STATUT_A_VENIR,
                    "cle": l.echeance.numero, "decision": l.decision, "valide": validation(b, l.echeance.date_revision, l.echeance.numero),
                    "abonnement_pret": suivant is not None and suivant >= l.echeance.date_revision}

        def reindexation_importee(sit) -> dict | None:
            """Bail aux valeurs importées, sans paramètres de calcul : on s'en tient aux dates et au loyer importés."""
            b = sit.bail
            candidates = [(rp._d(b.get("date_derniere_revision")), True), (rp._d(b.get("date_prochaine_revision")), False)]
            if debut or fin:
                choix = next(((d, passee) for d, passee in candidates if d and (debut is None or d >= debut) and (fin is None or d <= fin)), None)
            else:
                choix = (candidates[1] if candidates[1][0] else None)
            if choix is None:
                return None
            d, passee = choix
            publie = passee and not (b.get("statut_revision") or "").startswith("⚠") or (not passee and b.get("loyer_prochain_annuel") is not None)
            return {"date": d, "jours": (d - jour()).days, "numero": None, "indice": b.get("indice") or "", "publie": publie,
                    "gel": (b.get("statut_revision") or "").startswith("❄") and passee,
                    "avant": None, "apres": b.get("loyer_attendu_annuel") if passee else b.get("loyer_prochain_annuel"),
                    "variation": None, "courrier_le": None, "courrier": False,
                    "cle": -d.toordinal(), "decision": DECISIONS[0], "valide": validation(b, d),
                    "abonnement_pret": sit.suivant is not None}

        societes = []
        for a in an:
            dsr = a["dossier"]
            lignes = []
            for sit in a["situations"]:
                b = sit.bail
                if filtre and filtre not in etats.get(b["id"], set()):
                    continue
                if mot and not any(mot in str(x or "").lower() for x in (dsr["nom"], dsr["code"], b["code"], b.get("locataire"), b.get("local"))):
                    continue
                r = reindexation(sit)
                if indice == "fixe":                     # les baux à loyer fixe : ils n'ont pas de réindexation à montrer
                    if b.get("indice") != SANS_INDEXATION or debut or fin:
                        continue
                elif (debut or fin or indice) and r is None:
                    continue
                elif indice and (r["publie"] or r["gel"]) != (indice == "publie"):
                    continue
                # dans une liste, l'état dit si la facturation suit le bail ; le dépôt de garantie se lit sur la fiche du bail
                autres = [e for e in sit.ecarts if e.type not in SUIVI_LOCATAIRE]
                lignes.append({"sit": sit, "etats": etats.get(b["id"], set()), "r": r, "n": rp.ECHEANCES_PAR_AN.get(b.get("periodicite"), 12),
                               "ecarts": [e for e in autres if e.gravite != "info"],
                               "gravite": next((g for g in rp.GRAVITES if any(e.gravite == g for e in autres)), "ok")})
            if debut or fin:
                lignes.sort(key=lambda x: x["r"]["date"])
            orphelins = [e for e in a["ecarts"] if e.type == "ORPHELIN"]
            if lignes or not (filtre or mot or periode or indice) or (orphelins and filtre == "regulariser" and not (mot or periode or indice)):
                societes.append({"a": a, "lignes": lignes, "orphelins": [e for e in a["ecarts"] if e.type == "ORPHELIN"]
                                 if filtre in ("", "regulariser") and not (periode or indice) else [],
                                 "compte": {f: sum(1 for x in a["situations"] if f in etats.get(x.bail["id"], set())) for f in FILTRES_BAUX}})
        compte = {f: sum(1 for v in etats.values() if f in v) for f in FILTRES_BAUX}
        compte["orphelins"] = sum(1 for a in an for e in a["ecarts"] if e.type == "ORPHELIN")
        clients = {a["dossier"]["code"]: {c["id"]: c for c in depot.clients_du_dossier(cx, a["dossier"]["code"])} for a in an}
        for x in societes:
            for l in x["lignes"]:
                l["client"] = clients[x["a"]["dossier"]["code"]].get(l["sit"].bail.get("customer_id"))
        return societes, compte

    @app.get("/baux", response_class=HTMLResponse)
    def page_baux(request: Request, filtre: str = "", q: str = "", periode: str = "", du: str = "", au: str = "", indice: str = "",
                  horizon: int = 90):
        """Tous les baux, regroupés par société. Les tuiles filtrent par situation ; la date de
        réindexation, la disponibilité de l'indice et la recherche (société, bail, locataire, local) se combinent."""
        horizon = min(max(horizon, 30), 730)
        filtre = filtre if filtre in FILTRES_BAUX else ""
        periode = periode if periode in PERIODES else ""
        indice = indice if indice in INDICES_DISPO else ""
        debut, fin = bornes(periode, du, au)
        societes, compte = composer(analyses(), filtre, q.strip().lower(), debut, fin, indice, periode, horizon)
        params = {k: v for k, v in (("filtre", filtre), ("q", q), ("periode", periode), ("indice", indice),
                                    ("du", du if periode == "perso" else ""), ("au", au if periode == "perso" else "")) if v}

        def lien(**changes) -> str:
            p = {**params, **changes}
            q = urllib.parse.urlencode({k: v for k, v in p.items() if v})
            return "/baux" + ("?" + q if q else "")

        return gabarits.TemplateResponse(request, "baux.html", contexte(
            request, page="baux", societes=societes, filtre=filtre, q=q, horizon=horizon, compte=compte, FILTRES=FILTRES_BAUX,
            PERIODES=PERIODES, INDICES_DISPO=INDICES_DISPO, periode=periode, du=du, au=au, indice=indice, debut=debut, fin=fin,
            lien=lien, params=params, ouvert=bool(params), nb_baux=sum(len(x["lignes"]) for x in societes)))

    @app.get("/dossiers/{code}", response_class=HTMLResponse)
    def dossier(request: Request, code: str, message: str = ""):
        """Fiche d'une société, onglet « Baux » : le même tableau que l'accueil, pour cette société seule."""
        an = analyses(code, archives=societe_archivee(code))
        if not an:
            raise HTTPException(404, "Dossier inconnu")
        societes, _ = composer(an)
        return gabarits.TemplateResponse(request, "dossier.html", contexte(
            request, page="baux", d=an[0]["dossier"], a=an[0], x=societes[0], onglet="baux", debut=None, fin=None, message=message,
            depots=garantie.synthese([s.bail for s in an[0]["situations"]
                                      if not (s.bail.get("date_sortie") and str(s.bail["date_sortie"])[:10] <= jour().isoformat())])))

    # ------------------------------------------------ clients Pennylane d'une société
    def page_clients(request: Request, code: str, erreur: str = "", message: str = "", statut: int = 200):
        d = dossier_ou_404(code)
        clients = depot.clients_du_dossier(cx, code)
        par_id = {c["id"]: c for c in clients}
        libres = [c for c in clients if not c["baux"]]
        baux = [dict(r) for r in cx.execute("SELECT id, code, locataire, local, customer_id FROM baux WHERE dossier=? AND archive IS NULL ORDER BY code", (code,))]
        for b in baux:
            b["suggestion"] = None if b["customer_id"] is not None else depot.suggerer_client(b["locataire"], libres)
            b["inconnu"] = b["customer_id"] is not None and b["customer_id"] not in par_id
        for c in libres:
            actifs = [a for a in c["abonnements"] if a["statut"] in rp.STATUTS_ACTIFS]
            c["actifs"] = actifs
            c["abonnement_modele"] = actifs[-1]["id"] if actifs else None
        return gabarits.TemplateResponse(request, "clients.html", contexte(
            request, page="baux", d=d, onglet="clients", clients=clients, baux=baux, libres=libres, erreur=erreur, message=message,
            fictif=est_fictif(code), a_jeton=bool(jetons.source(d["variable_jeton"])),
            nommes=sum(1 for c in clients if c["nomme"])), status_code=statut)

    @app.get("/dossiers/{code}/clients", response_class=HTMLResponse)
    def dossier_clients(request: Request, code: str):
        return page_clients(request, code)

    @app.post("/dossiers/{code}/clients", response_class=HTMLResponse)
    async def dossier_clients_rattacher(request: Request, code: str):
        """Rattache en une fois les baux de la société à leur client Pennylane, choisi par son nom."""
        dossier_ou_404(code)
        champs = await formulaire(request)
        connus = {c["id"]: c for c in depot.clients_du_dossier(cx, code)}
        changes = 0
        for b in [dict(r) for r in cx.execute("SELECT id, code, customer_id FROM baux WHERE dossier=? AND archive IS NULL", (code,))]:
            cle = f"bail_{b['id']}"
            if cle not in champs:
                continue
            v = champs[cle].strip()
            if v and (not v.isdigit() or (int(v) not in connus and int(v) != b["customer_id"])):
                return page_clients(request, code, f"Bail {b['code']} : client inconnu de cette société.", statut=400)
            nouveau = int(v) if v else None
            if nouveau == b["customer_id"]:
                continue
            nom = lambda i: "—" if i is None else connus[i]["libelle"] if i in connus else f"n° {i}"
            cx.execute("UPDATE baux SET customer_id=? WHERE id=?", (nouveau, b["id"]))
            referentiel.tracer(cx, "Bail modifié", f"Client Pennylane : {nom(b['customer_id'])} → {nom(nouveau)}", code, b["id"])
            changes += 1
        cx.commit()
        return page_clients(request, code, message=f"{changes} bail/baux rattaché(s) ou modifié(s)." if changes else "Aucun changement.")

    # ------------------------------------------------------------------ dossiers
    def page_dossier_form(request: Request, d: dict, erreurs: list[str], creation: bool, statut: int = 200, message: str = ""):
        societe = None if creation else dossier_ou_404(d["code"])           # l'en-tête à onglets montre la société enregistrée
        return gabarits.TemplateResponse(request, "dossier_form.html", contexte(
            request, page="reglages" if creation else "baux", d=d, erreurs=erreurs, creation=creation, societe=societe,
            obstacles=[] if creation else obstacles_suppression_societe(d["code"]), message=message),
            status_code=statut)

    def valider_dossier(champs: dict[str, str], creation: bool) -> tuple[dict, list[str]]:
        t = lambda nom: (champs.get(nom) or "").strip()
        d = {c: t(c) for c in ("code", "nom", "siren", "forme", "adresse", "signataire", "qualite_signataire",
                               "ville_signature", "variable_jeton")}
        d["code"], d["variable_jeton"] = d["code"].upper(), d["variable_jeton"].upper()
        d["siren"] = d["siren"].replace(" ", "")
        erreurs = []
        if creation and not re.fullmatch(r"[A-Z0-9_]{2,12}", d["code"]):
            erreurs.append("Code du dossier : 2 à 12 lettres majuscules, chiffres ou soulignés.")
        if not d["nom"]:
            erreurs.append("Raison sociale : champ obligatoire.")
        if d["siren"] and not re.fullmatch(r"\d{9}", d["siren"]):
            erreurs.append("SIREN : 9 chiffres.")
        if d["variable_jeton"] and not RE_VARIABLE_JETON.fullmatch(d["variable_jeton"]):
            erreurs.append("Jeton Pennylane : saisir le NOM de la variable d'environnement, de la forme "
                           "PENNYLANE_TOKEN_CODE. Le jeton lui-même ne se saisit jamais dans la console.")
            d["variable_jeton"] = ""                      # ne jamais réafficher ce qui pourrait être un jeton
        elif d["variable_jeton"].endswith("_ECRITURE"):
            erreurs.append("Jeton Pennylane : un nom finissant par _ECRITURE est réservé au jeton d'écriture.")
        elif d["variable_jeton"] and cx.execute("SELECT 1 FROM dossiers WHERE variable_jeton=? AND code<>?",
                                                (d["variable_jeton"], d["code"])).fetchone():
            erreurs.append("Jeton Pennylane : ce nom est déjà celui d'une autre société. Chaque société a son propre jeton.")
        if creation and d["code"] and cx.execute("SELECT 1 FROM dossiers WHERE code=?", (d["code"],)).fetchone():
            erreurs.append(f"Code du dossier : {d['code']} existe déjà.")
        return d, erreurs

    @app.get("/nouveau-dossier", response_class=HTMLResponse)
    def dossier_nouveau(request: Request):
        return page_dossier_form(request, {"qualite_signataire": "Gérant"}, [], True)

    @app.post("/dossiers")
    async def dossier_creer(request: Request):
        champs = await formulaire(request)
        if request.state.utilisateur["role"] != "administrateur":
            champs = {**champs, "variable_jeton": ""}    # le nom du jeton désigne le dossier Pennylane : réservé à l'administrateur
        d, erreurs = valider_dossier(champs, True)
        if erreurs:
            return page_dossier_form(request, d, erreurs, True, 400)
        cx.execute("""INSERT INTO dossiers (code, nom, siren, variable_jeton, source_referentiel, forme, adresse, signataire,
                      qualite_signataire, ville_signature) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (d["code"], d["nom"], d["siren"], d["variable_jeton"], "console", d["forme"], d["adresse"],
                    d["signataire"], d["qualite_signataire"] or "Gérant", d["ville_signature"]))
        referentiel.tracer(cx, "Dossier créé", d["nom"], d["code"])
        cx.commit()
        return RedirectResponse(f"/dossiers/{d['code']}", status_code=303)

    @app.get("/dossiers/{code}/modifier", response_class=HTMLResponse)
    def dossier_modifier(request: Request, code: str, message: str = "", erreur: str = ""):
        d = cx.execute("SELECT * FROM dossiers WHERE code=?", (code,)).fetchone()
        if d is None:
            raise HTTPException(404, "Dossier inconnu")
        return page_dossier_form(request, dict(d), [erreur] if erreur else [], False, message=message)

    @app.post("/dossiers/{code}")
    async def dossier_enregistrer(request: Request, code: str):
        avant = cx.execute("SELECT * FROM dossiers WHERE code=?", (code,)).fetchone()
        if avant is None:
            raise HTTPException(404, "Dossier inconnu")
        champs = {**await formulaire(request), "code": code}
        if request.state.utilisateur["role"] != "administrateur":
            champs["variable_jeton"] = avant["variable_jeton"] or ""     # réservé à l'administrateur : valeur en place conservée
        d, erreurs = valider_dossier(champs, False)
        if erreurs:
            return page_dossier_form(request, {**d, "code": code}, erreurs, False, 400)
        colonnes = ("nom", "siren", "forme", "adresse", "signataire", "qualite_signataire", "ville_signature", "variable_jeton")
        changes = [c for c in colonnes if (avant[c] or "") != d[c]]
        cx.execute(f"UPDATE dossiers SET {', '.join(f'{c}=?' for c in colonnes)} WHERE code=?", [*(d[c] for c in colonnes), code])
        if "variable_jeton" in changes:                  # autre jeton, donc peut-être autre société : à rattacher de nouveau
            cx.execute("UPDATE dossiers SET societe_pennylane=NULL WHERE code=?", (code,))
            verifications.clear()
            referentiel.tracer(cx, "Nom du jeton Pennylane modifié", f"« {avant['variable_jeton'] or ''} » → « {d['variable_jeton']} »", code)
        if changes:
            referentiel.tracer(cx, "Dossier modifié", "Champs : " + ", ".join(changes), code)
        cx.commit()
        return RedirectResponse(f"/dossiers/{code}", status_code=303)

    def retour_societe(code: str, **kw) -> RedirectResponse:
        return RedirectResponse(f"/dossiers/{code}/modifier?{urllib.parse.urlencode(kw)}", status_code=303)

    def retirer_jetons(d: dict) -> list[str]:
        """Retire du coffre les jetons de lecture et d'écriture d'une société. Retourne ceux qu'il a fallu laisser."""
        restants = []
        for variable in (d.get("variable_jeton") or "", ecriture.variable_jeton_ecriture(d.get("variable_jeton") or "")):
            if not variable:
                continue
            if jetons.source(variable) == "coffre":
                try:
                    jetons.retirer(variable)
                except Exception:
                    pass
            if jetons.source(variable):                  # variable d'environnement, ou coffre inaccessible : à retirer à la main
                restants.append(variable)
        verifications.clear()
        return restants

    @app.post("/dossiers/{code}/archiver")
    async def dossier_archiver(request: Request, code: str):
        """Sort la société du suivi sans rien effacer : plus de lecture de Pennylane, plus de réindexation, plus de
        création, et ses jetons quittent le coffre. Ses baux, l'historique et le journal restent. Réversible."""
        d = dossier_ou_404(code)
        motif = (await formulaire(request)).get("motif", "").strip()[:300]
        if d.get("archive"):
            return retour_societe(code, erreur="Cette société est déjà archivée.")
        if not motif:
            return retour_societe(code, erreur="Archivage refusé : indiquer le motif (client parti, société créée par erreur…).")
        restants = retirer_jetons(d)
        cx.execute("UPDATE dossiers SET archive=?, archive_motif=? WHERE code=?",
                   (f"{datetime.now().isoformat(timespec='seconds')} · {request.state.utilisateur['identifiant']}", motif, code))
        referentiel.tracer(cx, "Société archivée", f"{d['nom']} · motif : {motif} · jetons retirés du coffre"
                           + (f", sauf {', '.join(restants)}" if restants else ""), code)
        cx.commit()
        return retour_societe(code, message="Société archivée : elle n'est plus suivie et ses jetons ont quitté le coffre. Rien n'a été effacé."
                              + (f" À retirer à la main, hors du coffre : {', '.join(restants)}." if restants else ""))

    @app.post("/dossiers/{code}/desarchiver")
    async def dossier_desarchiver(request: Request, code: str):
        d = dossier_ou_404(code)
        if not d.get("archive"):
            return retour_societe(code, erreur="Cette société n'est pas archivée.")
        cx.execute("UPDATE dossiers SET archive=NULL, archive_motif='' WHERE code=?", (code,))
        referentiel.tracer(cx, "Société désarchivée", d["nom"], code)
        cx.commit()
        return retour_societe(code, message="Société désarchivée : elle est de nouveau suivie. Ses jetons Pennylane sont à redéposer.")

    def obstacles_suppression_societe(code: str) -> list[str]:
        """Ce qui interdit de supprimer une société : un bail restant, même archivé, ou une trace d'elle dans Pennylane."""
        motifs = []
        baux = cx.execute("SELECT COUNT(*) AS n FROM baux WHERE dossier=?", (code,)).fetchone()["n"]
        if baux:
            motifs.append(f"il lui reste {baux} bail/baux, archivés compris : les supprimer d'abord, un par un")
        reels = cx.execute("SELECT COUNT(*) AS n FROM envois WHERE dossier=? AND mode<>'simulation'", (code,)).fetchone()["n"]
        if reels:
            motifs.append(f"{reels} envoi(s) vers Pennylane figure(nt) au journal pour cette société : ce qui a été créé là-bas existe toujours")
        return motifs

    @app.post("/dossiers/{code}/supprimer")
    async def dossier_supprimer(request: Request, code: str):
        """Efface une société créée par erreur, ou vidée de ses baux. Réservé à un administrateur, pour une société déjà
        archivée, sans bail et sans trace dans Pennylane ; la base est sauvegardée juste avant."""
        d = dossier_ou_404(code)
        champs = await formulaire(request)
        if not d.get("archive"):
            return retour_societe(code, erreur="Suppression refusée : archiver d'abord la société.")
        if champs.get("confirmation", "").strip().upper() != code.upper():
            return retour_societe(code, erreur=f"Suppression refusée : saisir le code de la société, {code}, pour confirmer.")
        motifs = obstacles_suppression_societe(code)
        if motifs:
            return retour_societe(code, erreur="Suppression refusée : " + " ; ".join(motifs) + ". La société reste archivée.")
        sauvegarde = db.sauvegarder(cx, Path(chemin_db).parent / "sauvegardes").name if str(chemin_db) != ":memory:" else ""
        restants = retirer_jetons(d)
        for table in ("factures", "abonnements", "clients_pennylane", "synchros"):      # ce qui avait été lu dans Pennylane
            cx.execute(f"DELETE FROM {table} WHERE dossier=?", (code,))
        cx.execute("DELETE FROM dossiers WHERE code=?", (code,))
        referentiel.tracer(cx, "Société supprimée", f"{d['nom']} · SIREN {d.get('siren') or '—'} · archivée pour : {d.get('archive_motif') or ''}"
                           + (f" · sauvegarde {sauvegarde}" if sauvegarde else "") + (f" · jetons restés hors du coffre : {', '.join(restants)}" if restants else ""), code)
        cx.commit()
        return RedirectResponse("/reglages?" + urllib.parse.urlencode(
            {"message": f"Société {d['nom']} supprimée." + (f" Base sauvegardée avant : {sauvegarde}." if sauvegarde else "")
                        + (f" À retirer à la main : {', '.join(restants)}." if restants else "")}), status_code=303)

    def page_pennylane(request: Request, d: dict, bilan: dict | None = None, erreur: str = "", message: str = "", statut: int = 200,
                       bilan_ecriture: dict | None = None):
        return gabarits.TemplateResponse(request, "pennylane.html", contexte(
            request, page="baux", d=d, onglet="pennylane", b=bilan, erreur=erreur, message=message,
            source=jetons.source(d["variable_jeton"]), coffre=jetons.disponible(), nom_coffre=jetons.nom_du_coffre(),
            source_ecriture=jetons.source(ecriture.variable_jeton_ecriture(d["variable_jeton"])) if d["variable_jeton"] else "",
            bilan_ecriture=bilan_ecriture, sans_appel=sans_appel(d["code"]),
            brut=json.dumps(bilan["identite"], ensure_ascii=False, indent=2) if bilan and bilan["identite"] is not None else None),
            status_code=statut)

    def dossier_reel_ou_409(code: str) -> dict:
        d = dossier_ou_404(code)
        if d["source_referentiel"] == FICTIF:
            raise HTTPException(409, "Dossier fictif : aucune connexion à Pennylane.")
        return d

    def tester(code: str, d: dict) -> dict:
        """Lecture seule : vérifie le jeton du dossier et montre à quelle société Pennylane il donne accès."""
        from .pennylane_api import ClientReel
        bilan = ClientReel({code: d["variable_jeton"]}).tester_connexion(code)
        issue = ("jeton absent" if not bilan["jeton_present"] else
                 f"identité HTTP {bilan['me']['code']}, abonnements HTTP {bilan['abonnements']['code']}"
                 + (", environnement de test reconnu" if bilan["sandbox"] else ""))
        referentiel.tracer(cx, "Connexion Pennylane testée", issue, code)
        cx.commit()
        return bilan

    @app.get("/dossiers/{code}/pennylane", response_class=HTMLResponse)
    def dossier_pennylane(request: Request, code: str):
        return page_pennylane(request, dossier_reel_ou_409(code))

    @app.post("/dossiers/{code}/connexion-pennylane", response_class=HTMLResponse)
    def dossier_tester_connexion(request: Request, code: str):
        d = dossier_reel_ou_409(code)
        return page_pennylane(request, d, tester(code, d))

    @app.post("/dossiers/{code}/clients-pennylane", response_class=HTMLResponse)
    def dossier_clients_pennylane(request: Request, code: str):
        """Lecture seule : relit la liste des clients du dossier dans Pennylane, sans refaire toute la collecte."""
        from .pennylane_api import ClientReel
        d = dossier_reel_ou_409(code)
        motif = depot.enregistrer_clients(cx, ClientReel({code: d["variable_jeton"]}), code)
        cx.commit()
        if motif:
            return page_clients(request, code, f"Liste des clients illisible : {motif}. Vérifier que le jeton de lecture porte le droit "
                                               "de lecture des clients (customers).", statut=502)
        return page_clients(request, code, message="Liste des clients relue dans Pennylane.")

    @app.post("/dossiers/{code}/jeton", response_class=HTMLResponse)
    async def dossier_jeton(request: Request, code: str):
        """Dépose un jeton (lecture, ou écriture) dans le coffre du système, ou l'en retire. Il n'entre pas dans la base."""
        from .pennylane_api import ClientReel
        d = dossier_reel_ou_409(code)
        champs = await formulaire(request)
        ecrire = champs.get("type") == "ecriture"
        variable = d["variable_jeton"] or f"PENNYLANE_TOKEN_{code}"
        cible = ecriture.variable_jeton_ecriture(variable) if ecrire else variable
        nature = "jeton d'écriture" if ecrire else "jeton de lecture"
        if champs.get("action") == "retirer":
            retire = jetons.retirer(cible)
            if retire:
                verifications.clear()
                referentiel.tracer(cx, "Jeton Pennylane retiré", f"{nature} · {cible}", code)
                cx.commit()
            return page_pennylane(request, d, message=f"{nature.capitalize()} retiré du coffre." if retire else "Aucun jeton à retirer dans le coffre.")
        jeton = (champs.get("jeton") or "").strip()
        if ecrire:
            if not jetons.source(variable):
                return page_pennylane(request, d, erreur="Déposer d'abord le jeton de lecture : le jeton d'écriture lui est comparé.", statut=400)
            if champs.get("autorise") != "oui":
                return page_pennylane(request, d, erreur="Cocher l'autorisation donnée à la console pour ce dossier.", statut=400)
            if jeton and jeton == jetons.lire(variable):
                return page_pennylane(request, d, erreur="Ce jeton est celui de lecture : le jeton d'écriture doit en être distinct.", statut=400)
        try:
            jetons.enregistrer(cible, jeton)
        except (ValueError, jetons.CoffreIndisponible) as exc:
            return page_pennylane(request, d, erreur=str(exc), statut=400)
        if not d["variable_jeton"]:
            cx.execute("UPDATE dossiers SET variable_jeton=? WHERE code=?", (variable, code))
            d = {**d, "variable_jeton": variable}
        verifications.clear()
        if ecrire:                                       # le jeton d'écriture doit ouvrir la même société que celui de lecture
            lecture = tester(code, d)
            ecrit = ClientReel({code: cible}).tester_connexion(code)
            sl, se = lecture.get("societe") or {}, ecrit.get("societe") or {}
            droits = set(se.get("droits") or [])
            motif = ("Pennylane n'a pas reconnu ce jeton (route /me)" if (ecrit.get("me") or {}).get("code") != 200 else
                     "identité du jeton de lecture illisible : tester la connexion" if not sl.get("societe_id") else
                     f"ce jeton ouvre la société « {se.get('societe')} », le jeton de lecture « {sl.get('societe')} »"
                     if se.get("societe_id") != sl.get("societe_id") else
                     "ce jeton ne porte ni le droit d'écriture des abonnements ni celui des factures clients"
                     if not droits & {"billing_subscriptions:all", "customer_invoices:all"} else None)
            if motif:
                jetons.retirer(cible)
                referentiel.tracer(cx, "Jeton d'écriture refusé", motif, code)
                cx.commit()
                return page_pennylane(request, d, lecture, erreur=f"Jeton d'écriture refusé et retiré du coffre : {motif}.", statut=400,
                                      bilan_ecriture=ecrit)
            cx.execute("UPDATE dossiers SET societe_pennylane=? WHERE code=?", (se["societe_id"], code))
            referentiel.tracer(cx, "Jeton Pennylane enregistré", f"{nature} · {cible} · société n° {se['societe_id']} · droits : "
                               + ", ".join(sorted(droits)), code)
            cx.commit()
            return page_pennylane(request, d, lecture, bilan_ecriture=ecrit,
                                  message="Jeton d'écriture enregistré : il ouvre la même société que le jeton de lecture.")
        referentiel.tracer(cx, "Jeton Pennylane enregistré", f"{nature} · {variable} · {jetons.nom_du_coffre()}", code)
        cx.commit()
        return page_pennylane(request, d, tester(code, d), message="Jeton enregistré. Résultat du test de connexion ci-dessous.")

    @app.post("/dossiers/{code}/mode-finalisation", response_class=HTMLResponse)
    async def dossier_mode_finalisation(request: Request, code: str):
        """Mode de finalisation des factures des abonnements que la console créera pour cette société. Réservé à un
        administrateur. Hors brouillon, les factures partent sans relecture : le choix se confirme par une case."""
        d = dossier_reel_ou_409(code)
        champs = await formulaire(request)
        mode = champs.get("mode", "")
        if mode not in ecriture.MODES_FINALISATION:
            return page_pennylane(request, d, erreur="Mode de finalisation inconnu : rien n'a été modifié.", statut=400)
        if mode != ecriture.MODE_IMPOSE and champs.get("confirme") != "oui":
            return page_pennylane(request, d, erreur="Mode non modifié : cocher la case qui confirme que les factures partiront "
                                                     "sans relecture.", statut=400)
        avant = ecriture.mode_du_dossier(d)
        if mode != avant:
            cx.execute("UPDATE dossiers SET mode_finalisation=? WHERE code=?", (mode, code))
            referentiel.tracer(cx, "Mode de finalisation modifié", f"« {ecriture.MODES_FINALISATION[avant].lower()} » → "
                                                                   f"« {ecriture.MODES_FINALISATION[mode].lower()} »", code)
            cx.commit()
        return page_pennylane(request, dossier_ou_404(code), message="Mode de finalisation des abonnements créés : "
                              + ecriture.MODES_FINALISATION[mode].lower() + ".")

    @app.post("/dossiers/{code}/sandbox", response_class=HTMLResponse)
    async def dossier_sandbox(request: Request, code: str):
        """Déclare (ou retire) le dossier comme environnement de test Pennylane. La déclaration exige que Pennylane le
        confirme à l'instant : société immatriculée « sandbox-… » ou nommée « Sandbox… »."""
        d = dossier_reel_ou_409(code)
        champs = await formulaire(request)
        if champs.get("action") == "retirer":
            cx.execute("UPDATE dossiers SET sandbox_confirme=NULL WHERE code=?", (code,))
            referentiel.tracer(cx, "Environnement de test Pennylane retiré", "", code)
            cx.commit()
            return page_pennylane(request, dossier_ou_404(code), message="Déclaration retirée : depuis une base de test, les créations de ce dossier sont de nouveau simulées.")
        bilan = tester(code, d)
        if not bilan.get("sandbox"):
            return page_pennylane(request, d, bilan, erreur="Pennylane ne confirme pas un environnement de test pour ce jeton : déclaration refusée.", statut=400)
        cx.execute("UPDATE dossiers SET sandbox_confirme=? WHERE code=?", (datetime.now().isoformat(timespec="seconds"), code))
        societe = bilan["societe"]
        referentiel.tracer(cx, "Environnement de test Pennylane déclaré", f"société n° {societe['societe_id']} · {societe['immatriculation']}", code)
        cx.commit()
        return page_pennylane(request, dossier_ou_404(code), bilan, message="Dossier déclaré environnement de test Pennylane.")

    # ---------------------------------------------------------------------- baux
    def ligne_bail(bail_id: int) -> dict:
        ligne = cx.execute("SELECT * FROM baux WHERE id=?", (bail_id,)).fetchone()
        if ligne is None:
            raise HTTPException(404, "Bail inconnu")
        return dict(ligne)

    def bail_actif(bail_id: int) -> dict:
        """Le bail, pour le modifier ou préparer une création. Un bail archivé se consulte, il ne se travaille plus."""
        b = ligne_bail(bail_id)
        if b.get("archive"):
            raise HTTPException(409, "Bail archivé : le désarchiver avant de le modifier ou de préparer une création.")
        if societe_archivee(b["dossier"]):
            raise HTTPException(409, "Société archivée : la désarchiver avant de modifier ses baux ou de préparer une création.")
        return b

    def revisions(b: dict) -> tuple:
        """(bail du moteur, lignes de révision, décisions par numéro) d'un bail calculé par la console."""
        dec = referentiel.decisions_du_bail(cx, b["id"])
        bail_m, lignes = referentiel.reviser(b, table_indices(), {n: d["decision"] for n, d in dec.items()}, jour())
        return bail_m, lignes, dec

    def cle_revision(b: dict, d: date) -> int | None:
        """Repère de la révision du `d` dans la table des décisions : son numéro pour un bail calculé par la console ;
        pour un bail aux valeurs importées, que la console ne numérote pas, un repère négatif tiré de la date."""
        if b.get("calcule") and b.get("date_effet"):
            l = next((x for x in revisions(b)[1] if x.echeance.date_revision == d), None)
            return l.echeance.numero if l else None
        return -d.toordinal()

    def validation(b: dict, d: date | None, cle: int | None = None) -> dict | None:
        """Validation de la révision du `d` par le bailleur : {decision, commentaire, valide_le, valide_par, repute},
        ou None si elle reste à valider. Une révision antérieure à la mise en service de la validation est réputée validée."""
        if d is None:
            return None
        cle = cle_revision(b, d) if cle is None else cle
        r = cx.execute("SELECT * FROM decisions WHERE bail_id=? AND numero=? AND valide_le IS NOT NULL", (b["id"], cle)).fetchone() if cle is not None else None
        if r:
            return {**dict(r), "repute": False}
        if d < VALIDATION_DEPUIS:
            return {"decision": None, "commentaire": "", "valide_le": None, "valide_par": "", "repute": True}
        return None

    def controle_validation(b: dict, d: date | None) -> list:
        """Contrôle bloquant ajouté aux créations qui répercutent une révision : elle doit être validée par le bailleur."""
        if d is None or cle_revision(b, d) is None:
            return []
        v = validation(b, d)
        if v and v["repute"]:
            return []
        return [ecriture.Controle(CONTROLE_VALIDATION, v is not None,
                                  f"{v['decision']}, validée le {_date_fr(v['valide_le'])}, saisie par {v['valide_par'] or 'inconnu'}." if v else
                                  f"La révision du {_date_fr(d)} n'est pas encore validée par le bailleur : la valider d'abord, "
                                  "depuis « À faire » ou l'onglet « Révisions » de la société.")]

    def controles_convenu(b: dict, prop: dict) -> list:
        """Loyer convenu : une période qui commence à la date du point, ou après, attend que ce point soit fait."""
        c = b.get("convenu")
        if not c:
            return []
        fait = prop["debut"] < c["revue"]
        sortie = [ecriture.Controle(CONTROLE_POINT, fait, f"Prochain point le {_date_fr(c['revue'])}." if fait else
                                    f"La période commence le {_date_fr(prop['debut'])}, et le point sur le loyer convenu est prévu pour le "
                                    f"{_date_fr(c['revue'])} : le faire d'abord, depuis « À faire » ou la fiche du bail.")]
        mention = prop["corps"]["customer_invoice_data"].get("special_mention") or ""
        if re.search(r"r[ée]-?indexation|r[ée]vision|index[ée]", mention, re.I):
            sortie.append(ecriture.Controle("Mention de la facture à relire", False, "La mention reprise de l'abonnement existant parle "
                                            "d'indexation, alors que le loyer est convenu hors indexation. À corriger sur le brouillon dans "
                                            "Pennylane si elle ne convient plus.", bloquant=False))
        return sortie

    def page_bail_form(request: Request, dossier: dict, b: dict, erreurs: list[str], bail_id: int | None, statut: int = 200,
                       avertissement: str | None = None):
        clients = depot.clients_du_dossier(cx, dossier["code"])
        return gabarits.TemplateResponse(request, "bail_form.html", contexte(
            request, page="baux", dossier=dossier, b=b, erreurs=erreurs, bail_id=bail_id, avertissement=avertissement,
            clients=clients, noms_clients={c["id"]: c["nom"] for c in clients},
            abonnements=[dict(r) for r in cx.execute("SELECT * FROM abonnements WHERE dossier=? ORDER BY customer_id, debut DESC", (dossier["code"],))],
            choix={"type_bail": TYPES_BAIL, "periodicite": tuple(PERIODICITES_FACTURATION), "indice": INDICES_BAIL,
                   "methode": METHODES, "depot_reajustement": garantie.REAJUSTEMENTS}), status_code=statut)

    def dossier_ou_404(code: str) -> dict:
        d = cx.execute("SELECT * FROM dossiers WHERE code=?", (code,)).fetchone()
        if d is None:
            raise HTTPException(404, "Dossier inconnu")
        return dict(d)

    @app.get("/dossiers/{code}/baux/nouveau", response_class=HTMLResponse)
    def bail_nouveau(request: Request, code: str, customer_id: int | None = None, abonnement: int | None = None):
        d = dossier_ou_404(code)
        pris = {r["code"] for r in cx.execute("SELECT code FROM baux WHERE dossier=?", (code,))}
        suivant = next(f"B{i:02d}" for i in range(1, 1000) if f"B{i:02d}" not in pris)
        depart = {"code": suivant, "tva_pct": 20, "duree_ans": 9, "periodicite_revision_ans": 1, "periodicite": "Mensuelle",
                  "indice": "ILC", "methode": "Chaînée", "type_bail": "Commercial", "customer_id": customer_id}
        note = None
        if customer_id is not None:                      # bail créé à partir d'un client Pennylane : son nom est repris
            c = next((x for x in depot.clients_du_dossier(cx, code) if x["id"] == customer_id), None)
            if c and c["nomme"]:
                depart["locataire"] = c["nom"]
        abo = cx.execute("SELECT * FROM abonnements WHERE dossier=? AND id=?", (code, abonnement)).fetchone() if abonnement else None
        if abo is not None:                              # bail créé à partir d'un abonnement lu dans Pennylane
            abo = dict(abo)
            try:
                abo["parametres"] = json.loads(abo.get("parametres") or "{}")
            except ValueError:
                abo["parametres"] = {}
            par_an = rp.occurrences_par_an(abo)
            depart["periodicite"] = {12: "Mensuelle", 4: "Trimestrielle", 2: "Semestrielle", 1: "Annuelle"}.get(round(par_an), "Mensuelle")
            depart["customer_id"] = customer_id or abo["customer_id"]
            depart["subscription_id"] = abo["id"]        # le bail est rattaché à cet abonnement, sans rien deviner
            v = rp.ventiler(abo)
            entete = (f"Bail créé à partir de l'abonnement Pennylane n° {abo['id']}, « {abo['label']} » : "
                      f"{_eur(abo['montant_ht'], 2)} HT par occurrence, soit {_eur(abo['montant_ht'] * par_an, 2)} par an.")
            if v is None:
                note = (entete + " Ses lignes n'ont pas été lues (cliquer sur « Actualiser ») : le loyer et les charges ne sont pas ventilés. "
                        "Le client et la périodicité sont repris ; le loyer initial, la date d'effet et l'indice restent à saisir d'après le bail.")
            else:
                depart["loyer_initial_annuel"] = round(v["loyer"] * par_an, 2)
                depart["charges_annuelles"] = round(v["charges"] * par_an, 2)
                if v["tva_pct"] is not None:
                    depart["tva_pct"] = v["tva_pct"]
                detail = " ; ".join(f"« {lib} » {_eur(m, 2)} → {role}" for lib, m, role in v["detail"])
                note = (entete + f" Lignes reprises : {detail}. Loyer annuel {_eur(v['loyer'] * par_an, 2)}, provision sur charges "
                        f"{_eur(v['charges'] * par_an, 2)}."
                        + (" Les autres lignes ne sont pas reprises sur le bail : elles restent sur l'abonnement." if v["autres"] else "")
                        + " Le loyer pré-rempli est celui facturé aujourd'hui : si le bail a déjà été révisé, saisir le loyer d'origine "
                        "ou renseigner la reprise. La date d'effet et l'indice restent à saisir d'après le bail.")
        return page_bail_form(request, d, depart, [], None, avertissement=note)

    @app.post("/dossiers/{code}/baux")
    async def bail_creer(request: Request, code: str):
        d = dossier_ou_404(code)
        champs = await formulaire(request)
        valeurs, erreurs = referentiel.valider(champs)
        if valeurs["code"] and cx.execute("SELECT 1 FROM baux WHERE dossier=? AND code=?", (code, valeurs["code"])).fetchone():
            erreurs.append(f"Code du bail : {valeurs['code']} existe déjà dans ce dossier.")
        if erreurs:
            return page_bail_form(request, d, champs, erreurs, None, 400)
        return RedirectResponse(f"/baux/{referentiel.enregistrer_bail(cx, code, valeurs)}", status_code=303)

    @app.get("/baux/{bail_id}/modifier", response_class=HTMLResponse)
    def bail_modifier(request: Request, bail_id: int):
        b = bail_actif(bail_id)
        return page_bail_form(request, dossier_ou_404(b["dossier"]), b, [], bail_id,
                              avertissement=referentiel.controler_indice_de_depart(b, table_indices()) if b["calcule"] else None)

    @app.post("/baux/{bail_id}")
    async def bail_enregistrer(request: Request, bail_id: int):
        b = bail_actif(bail_id)
        champs = await formulaire(request)
        valeurs, erreurs = referentiel.valider(champs)
        if valeurs["code"] and cx.execute("SELECT 1 FROM baux WHERE dossier=? AND code=? AND id<>?",
                                          (b["dossier"], valeurs["code"], bail_id)).fetchone():
            erreurs.append(f"Code du bail : {valeurs['code']} existe déjà dans ce dossier.")
        if not erreurs and b["calcule"] and referentiel.calendrier_modifie(b, valeurs) and referentiel.gels_enregistres(cx, bail_id):
            erreurs.append("Des révisions gelées sont enregistrées sur ce bail, et cette modification changerait les dates ou la "
                           "numérotation des révisions. Remettre d'abord ces révisions sur « Appliquer », modifier, puis ressaisir les gels.")
        if erreurs:
            return page_bail_form(request, dossier_ou_404(b["dossier"]), champs, erreurs, bail_id, 400)
        if referentiel.calendrier_modifie(b, valeurs):   # une validation suit sa date, pas son numéro
            referentiel.renumeroter_decisions(cx, b, {**b, **valeurs, "calcule": 1}, table_indices(), jour())
        referentiel.enregistrer_bail(cx, b["dossier"], valeurs, bail_id)
        return RedirectResponse(f"/baux/{bail_id}", status_code=303)

    def cycle_du_bail(a: dict, s, r: dict | None, client: dict | None) -> list[dict]:
        """Le cycle de vie du bail, étape par étape : client, indice, courrier, abonnement suivant, rappel, dépôt.
        Chaque étape dit où elle en est et mène à la page où elle se traite."""
        b = s.bail
        etape = lambda nom, pastille, libelle, texte, lien=None, bouton="": {"nom": nom, "pastille": pastille, "libelle": libelle,
                                                                             "texte": texte, "lien": lien, "bouton": bouton}
        cycle = [etape("Client Pennylane", "ok", "Rattaché", (client or {}).get("nom") or f"n° {b['customer_id']}")
                 if b.get("customer_id") is not None else
                 etape("Client Pennylane", "bloquant", "À rattacher", "Sans client, la console ne lit pas la facturation de ce bail.",
                       f"/dossiers/{b['dossier']}/clients", "Rattacher le client")]
        c = b.get("convenu")
        if c:
            du = convenu.point_a_faire(b, jour())
            cycle.append(etape("Loyer convenu", "a_traiter" if du else "info", "Point à faire" if du else "Hors indexation",
                               f"{c['motif_lisible']} : {_eur(c['loyer'], 2)} par an depuis le {_date_fr(c['depuis'])}. "
                               f"Prochain point le {_date_fr(c['revue'])}.", "#convenu", "Faire le point" if du else "Voir"))
        elif r is None:
            cycle.append(etape("Réindexation", "neutre", "Aucune", "Loyer fixe, sans indexation." if b.get("indice") == SANS_INDEXATION
                               else "Aucune réindexation prévue."))
        else:
            quand = f"Réindexation du {_date_fr(r['date'])}, {r['indice']}"
            if r["gel"]:
                cycle.append(etape("Réindexation", "info", "Gel décidé", f"{quand} : loyer maintenu."))
            elif r["publie"]:
                variation = f" ({r['variation'] * 100:+.2f} %)".replace(".", ",") if r.get("variation") is not None else ""
                cycle.append(etape("Réindexation", "ok", "Indice publié", f"{quand} : loyer annuel porté à {_eur(r['apres'], 2)}{variation}."
                                   if r.get("apres") is not None else f"{quand}."))
            else:
                cycle.append(etape("Réindexation", "bloquant" if r["jours"] < 0 else "neutre", "En retard" if r["jours"] < 0 else "Indice attendu",
                                   f"{quand} : indice pas encore publié." + (" La date est passée : l'ancien loyer reste facturé, un rappel "
                                                                              "sera dû." if r["jours"] < 0 else ""),
                                   "/?action=attente", "Voir les indices attendus"))
            v, a_valider = r.get("valide"), False
            if not (r["publie"] or r["gel"]):
                cycle.append(etape("Validation du bailleur", "neutre", "Après l'indice", "Le bailleur valide une fois le loyer révisé connu."))
            elif v and v.get("valide_le"):
                cycle.append(etape("Validation du bailleur", "ok", "Validée", f"{v['decision']}, le {_date_fr(v['valide_le'])}, saisie par "
                                   f"{v['valide_par'] or 'auteur inconnu'}." + (f" {v['commentaire']}" if v.get("commentaire") else "")))
            elif v:
                cycle.append(etape("Validation du bailleur", "neutre", "Réputée validée", "Révision antérieure à la mise en service de la validation."))
            else:
                a_valider = True
                cycle.append(etape("Validation du bailleur", "a_traiter", "En attente", "Appliquer la réindexation, ou la geler avec ou sans rattrapage.",
                                   f"/dossiers/{b['dossier']}/revisions?action=valider", "Valider"))
            if r.get("courrier_le"):
                cycle.append(etape("Courrier au locataire", "ok", "Envoyé", f"Le {_date_fr(r['courrier_le'])}."))
            elif r["numero"] is None:
                cycle.append(etape("Courrier au locataire", "neutre", "Hors console",
                                   "Bail aux valeurs importées : la console n'édite pas son courrier."))
            elif not (r["publie"] or r["gel"]):
                cycle.append(etape("Courrier au locataire", "neutre", "Après l'indice", "Le courrier s'édite dès la publication de l'indice."))
            elif a_valider:
                cycle.append(etape("Courrier au locataire", "neutre", "Après validation", "Le courrier part une fois la révision validée par le bailleur."))
            else:
                cycle.append(etape("Courrier au locataire", "a_traiter", "À envoyer",
                                   "Éditer le courrier, l'envoyer, puis dater son envoi sur la page des courriers.",
                                   f"/dossiers/{b['dossier']}/revisions?action=courrier", "Courrier"))
        cands = [c for c in candidats([{**a, "situations": [s]}])]
        st = statut_abonnement(s, r, next((c for c in cands if c["nature"] == "abonnement"), None))
        libelles = {"pret": ("a_traiter", "Prêt à créer"), "bloque": ("bloquant", "Bloqué"), "client": ("bloquant", "Client à rattacher"),
                    "a_valider": ("neutre", "Après validation"), "point": ("neutre", "Après le point"),
                    "borner": ("a_traiter", "À borner"), "cree": ("ok", "Créé"), "attente": ("neutre", "Après l'indice"),
                    "plus_tard": ("neutre", "Pas encore proposé"), "a_jour": ("ok", "À jour")}
        texte = st["texte"]
        if st["etat"] == "bloque":
            texte += " · " + "; ".join(k.detail or k.libelle for k in st["cand"]["bloquants"])
        cycle.append(etape("Abonnement suivant", *libelles[st["etat"]], texte, st["lien"] if st["etat"] != "client" else None, st["bouton"]))
        rappel = next((c for c in cands if c["nature"] == "facture"), None)
        if rappel:
            cycle.append(etape("Rappel de loyer", "a_traiter" if rappel["pret"] else "neutre" if rappel["a_valider"] else "bloquant",
                               "À facturer" if rappel["pret"] else "Après validation" if rappel["a_valider"] else "Bloqué",
                               f"{_eur(rappel['montant'], 2)} HT, {rappel['periode']}.", f"/baux/{b['id']}/rappel",
                               "Ouvrir la facture de rappel"))
        elif s.rappel_facture is not None:
            cycle.append(etape("Rappel de loyer", "ok", "Facturé", f"Facture du {_date_fr(s.rappel_facture.get('date'))}, "
                                                                   f"{_eur(s.rappel_facture.get('montant_ht'), 2)} HT."))
        dg = garantie.situation(b)
        if dg is None:
            cycle.append(etape("Dépôt de garantie", "neutre", "Non renseigné", "Nombre de mois, réajustement, montant détenu.",
                               f"/baux/{b['id']}/modifier#depot", "Le saisir"))
        elif dg["ecart"]:
            cycle.append(etape("Dépôt de garantie", "a_traiter", "Complément à appeler" if dg["ecart"] > 0 else "À restituer",
                               f"{_eur(abs(dg['ecart']), 2)} : {_eur(dg['du'], 2)} dû au loyer en vigueur, {_eur(dg['detenu'], 2)} détenu.",
                               "#depot", "Constater"))
        elif dg["detenu"] is None and dg["regle"] != "non":
            cycle.append(etape("Dépôt de garantie", "info", "Détenu inconnu", "Montant détenu non renseigné.", "#depot", "Le constater"))
        else:
            cycle.append(etape("Dépôt de garantie", "ok", "À jour", (f"{_eur(dg['detenu'], 2)} détenu." if dg["detenu"] is not None else
                                                                   f"{_eur(dg['du'], 2)} dû.") + (f" Porté à {_eur(dg['prochain']['du'], 2)} "
                                                                   f"à la révision du {_date_fr(dg['prochain']['date'])}." if dg["prochain"] else "")))
        return cycle

    @app.get("/baux/{bail_id}", response_class=HTMLResponse)
    def bail(request: Request, bail_id: int, message: str = "", erreur: str = ""):
        b = ligne_bail(bail_id)
        gele = bool(b.get("archive")) or societe_archivee(b["dossier"])       # bail ou société archivés : consultation seule
        an = analyses(b["dossier"], archives=gele)
        a = an[0]
        s = next(x for x in a["situations"] if x.bail["id"] == bail_id)
        ligne = next(l for l in composer(an)[0][0]["lignes"] if l["sit"].bail["id"] == bail_id)
        r = ligne["r"]
        cycle = [] if gele else cycle_du_bail(a, s, r, ligne["client"])
        if gele:                                         # consultation seule : rien à faire, rien à proposer
            s.proposition = None
        corps = json.dumps(s.proposition["corps"], ensure_ascii=False, indent=2) if s.proposition else None
        lignes, dec, alerte_indice = [], {}, None
        if b["calcule"]:
            _, lignes, dec = revisions(b)
            alerte_indice = None if s.bail.get("convenu") else referentiel.controler_indice_de_depart(b, table_indices())
        return gabarits.TemplateResponse(request, "bail.html", contexte(
            request, page="baux", a=a, sit=s, corps=corps, lignes=lignes, dec=dec, DECISIONS=DECISIONS,
            alerte_indice=alerte_indice, message=message, erreur=erreur, mention=rp.mention_speciale(s.bail, jour()),
            convenu=carte_convenu(b, s, lignes) if not gele else None, convenus_passes=convenu.historique(cx, bail_id),
            cycle=cycle, client=ligne["client"], r=r, VALIDATION_DEPUIS=VALIDATION_DEPUIS, depot=garantie.situation(s.bail), REAJUSTEMENTS=garantie.REAJUSTEMENTS,
            obstacles=obstacles_suppression(b),
            pieces=pieces.du_bail(cx, bail_id), NATURES=referentiel.NATURES_PIECE,
            historique=[dict(r) for r in cx.execute(
                "SELECT * FROM historique WHERE bail_id=? ORDER BY id DESC LIMIT 15", (bail_id,))],
            n=rp.ECHEANCES_PAR_AN.get(s.bail.get("periodicite"), 12)))

    def carte_convenu(b: dict, s, lignes: list) -> dict:
        """Ce que propose la carte « Loyer convenu » : le montant à retenir, et de quoi revenir au bail."""
        c, n = s.bail.get("convenu"), None
        facture = convenu.ventilation(s.courant or s.suivant or s.dernier_termine, s.bail)
        base = {k: (c or {}).get(k) for k in ("loyer", "charges", "autres", "periodicite")} if c else facture
        if base:
            n = rp.ECHEANCES_PAR_AN[base["periodicite"]]
        applicable = [l for l in lignes if l.echeance.date_revision <= jour()]
        derniere = applicable[-1] if applicable else None
        suivante = rp.echeance_suivante(s.courant) if s.courant else None
        brut_date = str(b.get("reprise_date") or b.get("date_effet") or "")[:10]
        return {"c": c, "facture": facture, "base": base, "n": n, "point": convenu.point_a_faire(s.bail, jour()),
                "revue": convenu.revue_suivante(jour(), rp._d(c["revue"]) if c else None),
                "depuis_nouveau": max(suivante or rp.ajouter_mois(date(jour().year, jour().month, 1), 1), jour()),
                "indexable": b.get("indice") != SANS_INDEXATION,
                "reprise_date": derniere.echeance.date_revision.isoformat() if derniere else brut_date,
                "reprise_trimestre": derniere.echeance.trimestre_reference if derniere else (b.get("reprise_trimestre") or b.get("trimestre_base") or "")}

    def nombre(champs: dict, nom: str) -> float | None:
        """Montant saisi à la française ; None s'il est vide, ValueError s'il est illisible."""
        texte = re.sub(r"[\s\u00a0\u202f€]", "", champs.get(nom) or "").replace(",", ".")
        if not texte:
            return None
        if not re.fullmatch(r"\d+(\.\d+)?", texte):
            raise ValueError("montant illisible")
        return float(texte)

    @app.post("/baux/{bail_id}/convenu")
    async def convenu_retenir(request: Request, bail_id: int):
        """Loyer convenu : retenir ce qui est facturé, reconduire au point annuel, ou fixer un nouveau montant.
        Rien ne part vers Pennylane, et les paramètres du bail ne sont pas touchés."""
        b = bail_actif(bail_id)
        champs = await formulaire(request)
        retour = champs.get("retour", "")
        retour = retour if retour.startswith("/") and not retour.startswith("//") and "\\" not in retour else f"/baux/{bail_id}"
        revenir = lambda **kw: RedirectResponse(retour + ("&" if "?" in retour else "?") + urllib.parse.urlencode(kw), status_code=303)
        s = next(x for x in analyses(b["dossier"])[0]["situations"] if x.bail["id"] == bail_id)
        c, acte = s.bail.get("convenu"), champs.get("acte", "")
        erreurs: list[str] = []
        revue = referentiel._date(champs.get("revue", ""), "date_effet", erreurs) or convenu.revue_suivante(jour(), rp._d(c["revue"]) if c else None).isoformat()
        depuis = jour().isoformat()
        try:
            if acte in ("reconduire", "nouveau") and not c:
                raise ValueError("ce bail n'a pas de loyer convenu")
            if acte == "retenir":
                f = convenu.ventilation(s.courant or s.suivant or s.dernier_termine, s.bail)
                if f is None:
                    raise ValueError("aucun abonnement lu dans Pennylane pour ce bail : rien à retenir")
                if champs.get("total") and abs(nombre(champs, "total") - f["total"]) > 0.01:
                    raise ValueError("l'abonnement a changé depuis l'affichage : relire le montant")
                v, nom = f, "Loyer convenu retenu"
            elif acte == "reconduire":
                v, nom = c["a_venir"] or c, "Loyer convenu reconduit"
                if c["a_venir"]:                         # un nouveau montant est déjà prévu : on ne l'avance pas
                    depuis = c["a_venir"]["depuis"]
            elif acte == "nouveau":
                n = rp.ECHEANCES_PAR_AN[c["periodicite"]]
                loyer, charges = nombre(champs, "loyer"), nombre(champs, "charges")
                if not loyer:
                    raise ValueError("nouveau loyer par échéance à saisir")
                v = {**c, "loyer": round(loyer * n, 2), "charges": round(charges * n, 2) if charges is not None else c["charges"]}
                nom, depuis = "Nouveau loyer convenu", referentiel._date(champs.get("depuis", ""), "date_effet", erreurs) or depuis
            else:
                raise ValueError("action inconnue")
            if erreurs:
                raise ValueError("date illisible")
            convenu.retenir(cx, b, loyer=v["loyer"], charges=v["charges"], autres=v["autres"], periodicite=v["periodicite"],
                            motif=champs.get("motif") or (c or {}).get("motif", ""), depuis=depuis, revue=revue, jour=jour(),
                            commentaire=champs.get("commentaire", "").strip()[:300], acte=nom)
        except ValueError as exc:
            cx.rollback()
            return revenir(erreur=f"Loyer convenu refusé : {exc}.")
        cx.commit()
        return revenir(message=f"{b['code']} {b.get('locataire') or ''} : {nom.lower()}, {_eur(v['loyer'], 2)} par an"
                               + (f" à compter du {_date_fr(depuis)}" if depuis > jour().isoformat() else "") + f". Prochain point le {_date_fr(revue)}.")

    @app.post("/baux/{bail_id}/convenu/fin")
    async def convenu_terminer(request: Request, bail_id: int):
        """Retour au loyer du bail. Par défaut, le bail repart du loyer convenu, à une date et un indice donnés : sans
        ce point de reprise, la console réclamerait l'écart sur toutes les années passées."""
        b = bail_actif(bail_id)
        etat = convenu.du_bail(cx, bail_id, jour())
        if not etat:
            return retour_bail(bail_id, erreur="Ce bail n'a pas de loyer convenu.")
        champs = await formulaire(request)
        if champs.get("base") == "bail":
            convenu.terminer(cx, b, jour(), "loyer du bail repris tel que la console le calcule")
            cx.commit()
            return retour_bail(bail_id, message="Retour au bail : le loyer calculé redevient la référence.")
        repris = {k: "" if v is None else str(v) for k, v in b.items()}
        repris.update(reprise_date=champs.get("reprise_date", ""), reprise_loyer_annuel=champs.get("reprise_loyer_annuel", ""),
                      reprise_trimestre=champs.get("reprise_trimestre", ""), charges_annuelles=str(etat["actif"]["charges"]),
                      periodicite=etat["actif"]["periodicite"])
        valeurs, erreurs = referentiel.valider(repris)
        if valeurs.get("indice") == SANS_INDEXATION:
            erreurs.insert(0, "Le bail est enregistré sans indexation : saisir d'abord son indice, par « Modifier le bail »")
        if not valeurs.get("reprise_date"):
            erreurs.insert(0, "Indiquer la date, le loyer et le trimestre d'indice d'où le bail repart")
        elif valeurs["reprise_date"] > jour().isoformat():
            erreurs.insert(0, "La date de reprise ne peut pas être à venir")
        if erreurs:
            return retour_bail(bail_id, erreur="Retour au bail refusé. " + " ".join(x.rstrip(".") + "." for x in erreurs))
        referentiel.renumeroter_decisions(cx, b, {**b, **valeurs, "calcule": 1}, table_indices(), jour())
        referentiel.enregistrer_bail(cx, b["dossier"], valeurs, bail_id, valider=False)
        convenu.terminer(cx, b, jour(), f"repris au {_date_fr(valeurs['reprise_date'])}, loyer annuel {_eur(valeurs['reprise_loyer_annuel'], 2)}, "
                                        f"indice {valeurs['reprise_trimestre']}")
        cx.commit()
        return retour_bail(bail_id, message=f"Retour au bail : il repart du loyer de {_eur(valeurs['reprise_loyer_annuel'], 2)} au {_date_fr(valeurs['reprise_date'])}.")

    # ------------------------------------------------ suivre un abonnement qui n'a pas de bail
    def page_sans_bail(request: Request, code: str, abonnement: int, champs: dict | None = None, erreurs: list[str] | None = None, statut: int = 200):
        d = dossier_ou_404(code)
        x = depot.charger(cx, d["code"], jour(), chemin_indices)
        orphelins = rp.rattacher(x[0]["baux"], x[0]["abonnements"], x[0]["liens"].get("abonnements"))[1] if x else []
        abo = next((a for a in orphelins if a["id"] == abonnement), None)
        f = convenu.ventilation(abo)
        if abo is None or f is None:
            raise HTTPException(404, "Abonnement introuvable, ou déjà rattaché à un bail.")
        nom = next((c["nom"] for c in depot.clients_du_dossier(cx, d["code"]) if c["id"] == abo["customer_id"] and c["nomme"]), "")
        tva = (rp.ventiler(abo) or {}).get("tva_pct")
        champs = champs or {"tva_pct": f"{tva:g}" if tva is not None else None, "locataire": nom, "local": abo.get("label") or "", "date_effet": str(abo.get("debut") or "")[:10],
                            "revue": convenu.revue_suivante(jour()).isoformat()}
        return abo, f, gabarits.TemplateResponse(request, "sans_bail.html", contexte(
            request, page="societes", d=d, onglet="baux", abo=abo, f=f, n=rp.ECHEANCES_PAR_AN[f["periodicite"]], champs=champs,
            TAUX=[f"{x:g}" for x in sorted(rp.CODES_TVA)], erreurs=erreurs or []), status_code=statut)

    @app.get("/dossiers/{code}/sans-bail/{abonnement}", response_class=HTMLResponse)
    def sans_bail(request: Request, code: str, abonnement: int):
        return page_sans_bail(request, code, abonnement)[2]

    @app.post("/dossiers/{code}/sans-bail/{abonnement}")
    async def sans_bail_suivre(request: Request, code: str, abonnement: int):
        """Crée la fiche d'une location sans bail écrit, à partir de l'abonnement qui la facture, avec son loyer convenu."""
        champs = await formulaire(request)
        abo, f, _ = page_sans_bail(request, code, abonnement)
        pris = {r["code"] for r in cx.execute("SELECT code FROM baux WHERE dossier=?", (code,))}
        valeurs, erreurs = referentiel.valider({
            "code": next(f"B{i:02d}" for i in range(1, 1000) if f"B{i:02d}" not in pris), "locataire": champs.get("locataire", ""),
            "local": champs.get("local", ""), "date_effet": champs.get("date_effet", ""), "loyer_initial_annuel": str(f["loyer"]),
            "charges_annuelles": str(f["charges"]), "tva_pct": champs.get("tva_pct", ""),
            "periodicite": f["periodicite"], "indice": SANS_INDEXATION, "type_bail": "Autre", "customer_id": str(abo["customer_id"] or ""),
            "subscription_id": str(abo["id"])})
        if not champs.get("tva_pct"):                    # jamais de taux supposé
            erreurs.append("TVA : choisir le taux appliqué à cette location.")
        revue = referentiel._date(champs.get("revue", ""), "date_effet", erreurs) or convenu.revue_suivante(jour()).isoformat()
        bail_id = None
        if not erreurs:
            try:
                bail_id = referentiel.enregistrer_bail(cx, code, valeurs, valider=False)
                convenu.retenir(cx, ligne_bail(bail_id), loyer=f["loyer"], charges=f["charges"], autres=f["autres"], periodicite=f["periodicite"],
                                motif="sans_bail", depuis=jour().isoformat(), revue=revue, jour=jour(),
                                commentaire=champs.get("commentaire", "").strip()[:300])
            except ValueError as exc:
                cx.rollback()
                erreurs.append(f"{str(exc)[0].upper()}{str(exc)[1:]}.")
        if erreurs:
            return page_sans_bail(request, code, abonnement, champs, erreurs, 400)[2]
        cx.commit()
        return retour_bail(bail_id, message=f"Location suivie sans bail écrit, sur le loyer facturé de {_eur(f['loyer'], 2)} par an. Prochain point le {_date_fr(revue)}.")

    def retour_bail(bail_id: int, **kw) -> RedirectResponse:
        return RedirectResponse(f"/baux/{bail_id}?{urllib.parse.urlencode(kw)}", status_code=303)

    # ------------------------------------------------ archiver, désarchiver, supprimer un bail
    @app.post("/baux/{bail_id}/archiver")
    async def bail_archiver(request: Request, bail_id: int):
        """Sort le bail du suivi sans rien effacer : fiche, révisions, pièces, historique et journal restent, et le lien
        avec ce qui a été créé dans Pennylane aussi. Réversible."""
        b = ligne_bail(bail_id)
        motif = (await formulaire(request)).get("motif", "").strip()[:300]
        if b.get("archive"):
            return retour_bail(bail_id, erreur="Ce bail est déjà archivé.")
        if not motif:
            return retour_bail(bail_id, erreur="Archivage refusé : indiquer le motif (locataire parti, doublon, erreur de saisie…).")
        cx.execute("UPDATE baux SET archive=?, archive_motif=? WHERE id=?",
                   (f"{datetime.now().isoformat(timespec='seconds')} · {request.state.utilisateur['identifiant']}", motif, bail_id))
        referentiel.tracer(cx, "Bail archivé", f"{b['code']} · {b['locataire']} · motif : {motif}", b["dossier"], bail_id)
        cx.commit()
        return retour_bail(bail_id, message="Bail archivé : il n'est plus suivi ni proposé à la création. Rien n'a été effacé.")

    @app.post("/baux/{bail_id}/desarchiver")
    async def bail_desarchiver(request: Request, bail_id: int):
        b = ligne_bail(bail_id)
        if not b.get("archive"):
            return retour_bail(bail_id, erreur="Ce bail n'est pas archivé.")
        cx.execute("UPDATE baux SET archive=NULL, archive_motif='' WHERE id=?", (bail_id,))
        referentiel.tracer(cx, "Bail désarchivé", f"{b['code']} · {b['locataire']}", b["dossier"], bail_id)
        cx.commit()
        return retour_bail(bail_id, message="Bail désarchivé : il est de nouveau suivi.")

    def obstacles_suppression(b: dict) -> list[str]:
        """Ce qui interdit de supprimer un bail : toute trace de lui dans Pennylane. On archive alors, on ne supprime pas."""
        motifs = []
        reels = cx.execute("SELECT COUNT(*) AS n FROM envois WHERE bail_id=? AND mode<>'simulation'", (b["id"],)).fetchone()["n"]
        if reels:
            motifs.append(f"{reels} envoi(s) vers Pennylane figure(nt) au journal pour ce bail : ce qui a été créé là-bas existe toujours")
        rappels = cx.execute(
            "SELECT COUNT(*) AS n FROM factures WHERE dossier=? AND substr(reference, 1, ?)=? AND id NOT IN "
            "(SELECT facture_id FROM envois WHERE mode='simulation' AND facture_id IS NOT NULL)",
            (b["dossier"], len(f"console-{b['dossier']}-{b['code']}-"), f"console-{b['dossier']}-{b['code']}-")).fetchone()["n"]
        if rappels:
            motifs.append(f"{rappels} facture(s) de Pennylane porte(nt) la référence de ce bail")
        return motifs

    @app.post("/baux/{bail_id}/supprimer")
    async def bail_supprimer(request: Request, bail_id: int):
        """Efface un bail créé par erreur. Réservé à un administrateur, pour un bail déjà archivé et sans aucune trace
        dans Pennylane ; la base est sauvegardée juste avant. L'historique et le journal ne sont jamais purgés."""
        b = ligne_bail(bail_id)
        champs = await formulaire(request)
        if not b.get("archive"):
            return retour_bail(bail_id, erreur="Suppression refusée : archiver d'abord le bail.")
        if champs.get("confirmation", "").strip().upper() != b["code"].upper():
            return retour_bail(bail_id, erreur=f"Suppression refusée : saisir le code du bail, {b['code']}, pour confirmer.")
        motifs = obstacles_suppression(b)
        if motifs:
            return retour_bail(bail_id, erreur="Suppression refusée : " + " ; ".join(motifs) + ". Le bail reste archivé.")
        sauvegarde = db.sauvegarder(cx, Path(chemin_db).parent / "sauvegardes").name if str(chemin_db) != ":memory:" else ""
        empreintes = {r["sha256"] for r in cx.execute("SELECT sha256 FROM pieces WHERE bail_id=?", (bail_id,))}
        cx.execute("DELETE FROM pieces WHERE bail_id=?", (bail_id,))
        cx.execute("DELETE FROM decisions WHERE bail_id=?", (bail_id,))
        cx.execute("DELETE FROM baux WHERE id=?", (bail_id,))
        referentiel.tracer(cx, "Bail supprimé", f"{b['code']} · {b['locataire']} · {b['local']} · loyer initial {b['loyer_initial_annuel']} · "
                                               f"archivé pour : {b.get('archive_motif') or ''} · {len(empreintes)} pièce(s) retirée(s)"
                                               + (f" · sauvegarde {sauvegarde}" if sauvegarde else ""), b["dossier"], bail_id)
        cx.commit()
        for sha in empreintes:                           # le fichier ne part que si aucun autre bail ne le porte
            if not cx.execute("SELECT 1 FROM pieces WHERE sha256=?", (sha,)).fetchone():
                pieces.chemin_fichier(stockage, sha).unlink(missing_ok=True)
        return RedirectResponse(f"/dossiers/{b['dossier']}?" + urllib.parse.urlencode(
            {"message": f"Bail {b['code']} supprimé." + (f" Base sauvegardée avant : {sauvegarde}." if sauvegarde else "")}), status_code=303)

    @app.post("/baux/{bail_id}/revisions/{numero}")
    async def revision_decider(request: Request, bail_id: int, numero: int):
        b = bail_actif(bail_id)
        champs = await formulaire(request)
        erreurs: list[str] = []
        courrier_le = referentiel._date(champs.get("courrier_le", ""), "date_effet", erreurs)
        avant = referentiel.decisions_du_bail(cx, bail_id).get(numero, {})
        if "decision" not in champs:                     # seule la date d'envoi du courrier est posée : décision et validation restent
            if not b["calcule"] or erreurs:
                return retour_bail(bail_id, erreur="Date du courrier illisible.")
            referentiel.enregistrer_decision(cx, b, numero, avant.get("decision") or DECISIONS[0], avant.get("commentaire") or "", courrier_le)
            return retour_bail(bail_id, message=f"Révision n° {numero} : date du courrier enregistrée.")
        if convenu.du_bail(cx, bail_id, jour()):
            return retour_bail(bail_id, erreur="Loyer convenu : les révisions du bail sont suspendues. Revenir au bail pour en décider.")
        decision = champs["decision"]
        if not b["calcule"] or decision not in DECISIONS or erreurs:
            return retour_bail(bail_id, erreur="Décision refusée : valeur ou date illisible.")
        # matérialiser la décision, c'est la valider : à la date du jour, par l'utilisateur connecté
        referentiel.enregistrer_decision(cx, b, numero, decision, champs.get("commentaire", "").strip(), courrier_le, jour().isoformat())
        return retour_bail(bail_id, message=f"Révision n° {numero} : décision enregistrée.")

    @app.post("/baux/{bail_id}/validation")
    async def revision_valider(request: Request, bail_id: int):
        """Validation du bailleur sur une révision : appliquer la réindexation, ou la geler, avec ou sans rattrapage.
        Date de validation et commentaire obligatoires ; l'utilisateur connecté est enregistré. Rien ne part vers Pennylane."""
        b = bail_actif(bail_id)
        champs = await formulaire(request)
        retour = champs.get("retour", "")
        retour = retour if retour.startswith("/") and not retour.startswith("//") and "\\" not in retour else f"/baux/{bail_id}"
        revenir = lambda **kw: RedirectResponse(retour + ("&" if "?" in retour else "?") + urllib.parse.urlencode(kw), status_code=303)
        if convenu.du_bail(cx, bail_id, jour()):
            return revenir(erreur="Loyer convenu : les révisions du bail sont suspendues. Revenir au bail pour en décider.")
        erreurs: list[str] = []
        d = referentiel._date(champs.get("date_revision", ""), "date_effet", erreurs)
        valide_le = referentiel._date(champs.get("valide_le", ""), "date_effet", erreurs)
        decision, commentaire = champs.get("decision", DECISIONS[0]), champs.get("commentaire", "").strip()
        if erreurs or not d or not valide_le or decision not in DECISIONS:
            return revenir(erreur="Validation refusée : décision ou date illisible.")
        if valide_le > jour().isoformat():
            return revenir(erreur="Validation refusée : la date de validation ne peut pas être dans le futur.")
        if not commentaire:
            return revenir(erreur="Validation refusée : le commentaire est obligatoire (par qui, par quel canal le bailleur a validé).")
        calcule = bool(b.get("calcule") and b.get("date_effet"))
        if not calcule and decision != DECISIONS[0]:
            return revenir(erreur="Ce bail porte des valeurs importées, que la console ne recalcule pas : un gel s'y saisit après avoir "
                                  "complété les paramètres du bail.")
        cle = cle_revision(b, rp._d(d))
        if cle is None:
            return revenir(erreur=f"Aucune révision au {_date_fr(d)} pour ce bail.")
        avant = referentiel.decisions_du_bail(cx, bail_id).get(cle, {})
        referentiel.enregistrer_decision(cx, b, cle, decision, commentaire, avant.get("courrier_le"), valide_le)
        return revenir(message=f"{b['code']} {b.get('locataire') or ''} : révision du {_date_fr(d)} validée ({decision.lower()}).")

    @app.post("/baux/{bail_id}/depot")
    async def depot_constater(request: Request, bail_id: int):
        """Constate un mouvement du dépôt de garantie : complément reçu du locataire, ou somme restituée. Le montant
        détenu du bail en est mis à jour, et le mouvement porté à l'historique. Rien n'est écrit dans Pennylane."""
        b = bail_actif(bail_id)
        champs = await formulaire(request)
        erreurs: list[str] = []
        somme = referentiel._nombre(champs.get("montant", ""), "depot_detenu", erreurs)
        le = referentiel._date(champs.get("date", ""), "depot_detenu_date", erreurs)
        sens = champs.get("sens", "")
        if erreurs or not somme or not le or sens not in ("versement", "restitution"):
            return retour_bail(bail_id, erreur="Mouvement du dépôt refusé : montant, date et nature obligatoires.")
        if le > jour().isoformat():
            return retour_bail(bail_id, erreur="Mouvement du dépôt refusé : date future.")
        avant = float(b.get("depot_detenu") or 0)
        apres = round(avant + somme if sens == "versement" else avant - somme, 2)
        if apres < 0:
            return retour_bail(bail_id, erreur=f"Mouvement du dépôt refusé : la restitution dépasse le montant détenu ({avant:.2f} €).")
        commentaire = champs.get("commentaire", "").strip()[:200]
        cx.execute("UPDATE baux SET depot_detenu=?, depot_detenu_date=? WHERE id=?", (apres, le, bail_id))
        euros = lambda x: f"{x:,.2f} €".replace(",", " ").replace(".", ",")
        referentiel.tracer(cx, "Dépôt de garantie", f"{'versement reçu' if sens == 'versement' else 'somme restituée'} le "
                           f"{_date_fr(le)} : {euros(somme)} ; détenu {euros(avant)} → {euros(apres)}"
                           + (f" ; {commentaire}" if commentaire else ""), b["dossier"], bail_id)
        cx.commit()
        return retour_bail(bail_id, message=f"Dépôt de garantie : {euros(apres)} détenu au {_date_fr(le)}.")

    def pdf_courrier(b: dict, numero: int) -> tuple[str, bytes, object]:
        """(nom du fichier, contenu, ligne de révision) du courrier d'une révision. Lève HTTPException s'il n'y a rien à notifier."""
        from indexation_loyer import courriers
        from indexation_loyer.workbook import Societe
        if not b["calcule"]:
            raise HTTPException(409, "Bail non calculé par la console : compléter ses paramètres.")
        if convenu.du_bail(cx, b["id"], jour()):
            raise HTTPException(409, "Loyer convenu, hors indexation : aucun courrier de révision.")
        _, lignes, _ = revisions(b)
        bail_m = referentiel.vers_bail(b, affichage=True)        # le courrier cite la vraie date d'effet du bail
        l = next((x for x in lignes if x.echeance.numero == numero), None)
        if l is None:
            raise HTTPException(404, "Révision inconnue")
        if l.loyer_precedent is None or l.statut == calcul.STATUT_A_VENIR:
            raise HTTPException(409, "Rien à notifier : ni indice publié ni décision pour cette révision.")
        d = dossier_ou_404(b["dossier"])
        societe = Societe(nom=d["nom"], siren=d["siren"] or "", forme=d["forme"] or "", adresse=d["adresse"] or "",
                          signataire=d["signataire"] or "", qualite_signataire=d["qualite_signataire"] or "Gérant",
                          ville_signature=d["ville_signature"] or "", demo=d["source_referentiel"] == FICTIF)
        with tempfile.TemporaryDirectory() as tmp:
            depot_l = None if est_gel(l.decision) else garantie.pour_revision(b, l.loyer_precedent, l.loyer_retenu, l.echeance.date_revision)
            contenu = courriers.generer_un(societe, bail_m, l, Path(tmp) / "courrier.pdf", aujourdhui=jour(), depot=depot_l).read_bytes()
        nature = "gel" if est_gel(l.decision) else "attente" if l.loyer_retenu is None else "revision"
        sans_accent = unicodedata.normalize("NFKD", b["locataire"]).encode("ascii", "ignore").decode("ascii")
        locataire = re.sub(r"[^A-Za-z0-9]+", "_", sans_accent).strip("_")[:30] or "locataire"
        return f"{b['dossier']}_{b['code']}_{locataire}_{l.echeance.date_revision:%Y-%m-%d}_{nature}.pdf", contenu, l

    @app.get("/baux/{bail_id}/revisions/{numero}/courrier.pdf")
    def revision_courrier(bail_id: int, numero: int):
        b = ligne_bail(bail_id)
        nom, contenu, l = pdf_courrier(b, numero)
        referentiel.tracer(cx, "Courrier généré", f"révision n° {numero} du {l.echeance.date_revision:%d/%m/%Y}", b["dossier"], bail_id)
        cx.commit()
        return Response(contenu, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{nom}"'})

    # --------------------------------------------------------- courriers en lot
    def courriers_a_editer(horizon: int, dossier: str = "") -> list[dict]:
        """Révisions « à préparer » dont le courrier n'est pas encore daté comme envoyé."""
        return [l for l in pilotage(analyses(dossier or None), horizon)
                if l["etat"] == "a_faire" and not l["courrier_le"] and l["numero"] is not None and l["valide"]]

    @app.get("/courriers/lot.zip")
    def courriers_lot_zip(horizon: int = 90, dossier: str = ""):
        lignes = courriers_a_editer(min(max(horizon, 30), 730), dossier)
        if not lignes:
            raise HTTPException(404, "Aucun courrier à éditer.")
        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as archive:
            for l in lignes:
                nom, contenu, _ = pdf_courrier(ligne_bail(l["bail"]["id"]), l["numero"])
                archive.writestr(nom, contenu)
        referentiel.tracer(cx, "Courriers édités en lot", f"{len(lignes)} courrier(s)" + (f" · dossier {dossier}" if dossier else ""), dossier)
        cx.commit()
        return Response(tampon.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="courriers_reindexation_{jour():%Y-%m-%d}.zip"'})

    @app.post("/courriers")
    async def courriers_dater(request: Request):
        """Date comme envoyés les courriers cochés : la décision et le commentaire de chaque révision sont conservés."""
        form = await request.form()
        erreurs: list[str] = []
        envoye_le = referentiel._date(str(form.get("envoye_le") or ""), "date_effet", erreurs)
        retour = "/courriers?" + urllib.parse.urlencode({"horizon": form.get("horizon") or 90, "dossier": form.get("dossier") or ""})
        voulu = str(form.get("retour") or "")
        if voulu.startswith("/") and not voulu.startswith("//") and "\\" not in voulu:
            retour = voulu + ("" if "?" in voulu else "?")
        if erreurs or not envoye_le:
            return RedirectResponse(retour + "&" + urllib.parse.urlencode({"message": "Date d'envoi illisible : rien n'a été modifié."}), status_code=303)
        n = 0
        for cle in form.getlist("revision"):
            try:
                bail_id, numero = (int(x) for x in str(cle).split(":"))
            except ValueError:
                continue
            b = cx.execute("SELECT * FROM baux WHERE id=?", (bail_id,)).fetchone()
            if b is None or not b["calcule"] or b["archive"] or societe_archivee(b["dossier"]):
                continue
            d = referentiel.decisions_du_bail(cx, bail_id).get(numero, {})
            referentiel.enregistrer_decision(cx, dict(b), numero, d.get("decision") or DECISIONS[0], d.get("commentaire") or "", envoye_le)
            n += 1
        return RedirectResponse(retour + "&" + urllib.parse.urlencode({"message": f"{n} courrier(s) daté(s) comme envoyé(s)."}), status_code=303)

    # ------------------------------------------- situation des loyers, pour le bailleur
    def baux_en_cours(code: str) -> list[dict]:
        """Baux d'une société, avec leurs révisions calculées, sans les locataires sortis."""
        baux = []
        for b in depot.charger(cx, code, jour(), chemin_indices)[0]["baux"]:
            if b.get("date_sortie") and str(b["date_sortie"])[:10] <= jour().isoformat():
                continue                                 # locataire sorti
            baux.append({"bail": b, "revisions": revisions(b)[1] if b.get("calcule") and b.get("date_effet") else []})
        return baux

    def codes_societes(dossier: str = "") -> list[str]:
        """La société choisie, ou toutes les sociétés suivies (ni archivées ni fictives quand une réelle existe)."""
        if dossier:
            return [dossier_ou_404(dossier)["code"]]
        reelles = not est_simule()
        return [r["code"] for r in cx.execute("SELECT code, source_referentiel FROM dossiers WHERE archive IS NULL ORDER BY nom")
                if not (reelles and r["source_referentiel"] == FICTIF)]

    @app.get("/dossiers/{code}/situation-loyers.pdf")
    def situation_loyers(code: str):
        """À date, pour le gérant : loyers réindexés sur douze mois, réindexations à venir avec ou sans indice publié."""
        d = dossier_ou_404(code)
        baux = baux_en_cours(code)
        if not baux:
            raise HTTPException(404, "Aucun bail dans ce dossier.")
        groupes = editions.lignes_situation(baux, jour())
        contenu = editions.situation_loyers(d, groupes, jour(), fictif=d["source_referentiel"] == FICTIF)
        referentiel.tracer(cx, "Situation des loyers éditée", f"{len(baux)} bail/baux", code)
        cx.commit()
        return Response(contenu, media_type="application/pdf", headers={
            "Content-Disposition": f'inline; filename="{code}_situation_loyers_{jour():%Y-%m-%d}.pdf"'})

    # ---------------------------------------------------- état annuel des révisions
    def baux_de_l_annee(code: str, annee: int) -> list[dict]:
        """Baux calculés d'une société en vigueur pendant l'année, avec leurs révisions et décisions."""
        table, baux = table_indices(), []
        for b in map(dict, cx.execute("SELECT * FROM baux WHERE dossier=? AND calcule=1 AND date_effet IS NOT NULL AND archive IS NULL ORDER BY code", (code,)).fetchall()):
            if (b.get("date_sortie") and str(b["date_sortie"])[:4] < str(annee)) or str(b["reprise_date"] or b["date_effet"])[:4] > str(annee):
                continue                                 # sorti avant l'année, ou pas encore en vigueur
            dec = referentiel.decisions_du_bail(cx, b["id"])
            _, revs = referentiel.reviser(b, table, {n: x["decision"] for n, x in dec.items()}, max(jour(), date(annee, 12, 31)))
            etat = convenu.du_bail(cx, b["id"], date(annee, 12, 31))
            if etat:                                     # loyer convenu en fin d'année : les révisions du bail ne sont pas appliquées
                b.update(referentiel.deriver(b, table, {n: x["decision"] for n, x in dec.items()}, jour()))
                b, revs = convenu.appliquer(b, etat), []
            baux.append({"bail": b, "revisions": revs, "decisions": dec})
        return baux

    def annee_valide(annee: int | None) -> int:
        annee = annee or jour().year
        if not 2000 <= annee <= jour().year + 1:
            raise HTTPException(400, "Année hors limites.")
        return annee

    @app.get("/dossiers/{code}/etat-revisions.pdf")
    def etat_revisions(code: str, annee: int | None = None):
        d = dossier_ou_404(code)
        annee = annee_valide(annee)
        baux = baux_de_l_annee(code, annee)
        if not baux:
            raise HTTPException(404, "Aucun bail calculé par la console pour cette année.")
        contenu = editions.etat_annuel(d, baux, annee, jour(), fictif=d["source_referentiel"] == FICTIF)
        referentiel.tracer(cx, "État annuel des révisions édité", f"année {annee} · {len(baux)} bail/baux", code)
        cx.commit()
        return Response(contenu, media_type="application/pdf", headers={
            "Content-Disposition": f'inline; filename="{code}_revisions_{annee}.pdf"'})

    @app.post("/baux/{bail_id}/pieces")
    async def piece_deposer(request: Request, bail_id: int):
        b = bail_actif(bail_id)
        form = await request.form()
        fichier = form.get("fichier")
        if fichier is None or isinstance(fichier, str) or not fichier.filename:
            return retour_bail(bail_id, erreur="Aucun fichier choisi.")
        contenu = await fichier.read(pieces.TAILLE_MAX + 1)
        try:
            pieces.deposer(cx, stockage, b, fichier.filename, contenu, str(form.get("nature") or "Bail"))
        except pieces.PieceRefusee as exc:
            return retour_bail(bail_id, erreur=str(exc))
        return retour_bail(bail_id, message=f"Pièce jointe : {Path(fichier.filename).name}.")

    @app.get("/pieces/{piece_id}")
    def piece_telecharger(piece_id: int):
        p = cx.execute("SELECT * FROM pieces WHERE id=?", (piece_id,)).fetchone()
        chemin = pieces.chemin_fichier(stockage, p["sha256"]) if p else None
        if p is None or not chemin.exists():
            raise HTTPException(404, "Pièce introuvable")
        nom = urllib.parse.quote(p["nom"])
        return Response(chemin.read_bytes(), media_type=p["type_mime"], headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{nom}", "X-Content-Type-Options": "nosniff"})

    # -------------------------------------------------------------- import en lot
    def page_import(request: Request, erreur: str = "", statut: int = 200, imp: dict | None = None, analyse: dict | None = None):
        recents = [dict(r) for r in cx.execute("SELECT id, horodatage, auteur, nom_fichier, etat FROM imports ORDER BY id DESC LIMIT 8")]
        return gabarits.TemplateResponse(request, "import.html", contexte(
            request, page="import", erreur=erreur, imp=imp, analyse=analyse, recents=recents,
            COLONNES=import_tableur.COLONNES), status_code=statut)

    @app.get("/import", response_class=HTMLResponse)
    def import_accueil(request: Request):
        return page_import(request)

    @app.get("/import/modele.xlsx")
    def import_modele():
        return Response(import_tableur.modele_xlsx(), headers={"Content-Disposition": 'attachment; filename="modele_import_baux.xlsx"'},
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.post("/import")
    async def import_deposer(request: Request):
        fichier = (await request.form()).get("fichier")
        if fichier is None or isinstance(fichier, str) or not fichier.filename:
            return page_import(request, "Aucun fichier choisi.", 400)
        contenu = await fichier.read(import_tableur.TAILLE_MAX + 1)
        nom = Path(fichier.filename).name
        try:
            lignes = import_tableur.lire(nom, contenu)
        except import_tableur.ImportRefuse as exc:
            return page_import(request, str(exc), 400)
        cur = cx.execute("INSERT INTO imports (horodatage, auteur, nom_fichier, empreinte, lignes) VALUES (?,?,?,?,?)",
                         (datetime.now().isoformat(timespec="seconds"), referentiel.utilisateur(), nom,
                          hashlib.sha256(contenu).hexdigest(), json.dumps(lignes, ensure_ascii=False)))
        cx.commit()
        return RedirectResponse(f"/import/{cur.lastrowid}", status_code=303)

    def import_ou_404(import_id: int) -> tuple[dict, dict]:
        imp = cx.execute("SELECT * FROM imports WHERE id=?", (import_id,)).fetchone()
        if imp is None:
            raise HTTPException(404, "Import inconnu")
        return dict(imp), import_tableur.analyser(cx, json.loads(imp["lignes"]), table_indices(), jour())

    @app.get("/import/{import_id}", response_class=HTMLResponse)
    def import_apercu(request: Request, import_id: int):
        imp, analyse = import_ou_404(import_id)
        return page_import(request, imp=imp, analyse=analyse)

    @app.post("/import/{import_id}")
    async def import_confirmer(request: Request, import_id: int):
        imp, analyse = import_ou_404(import_id)
        champs = await formulaire(request)
        if imp["etat"] != "analysé":
            return page_import(request, "Ce fichier a déjà été importé.", 409, imp, analyse)
        if champs.get("empreinte") != imp["empreinte"] or champs.get("nb") != str(analyse["nb_creer"]):
            return page_import(request, "La situation a changé depuis l'aperçu : le relire avant de confirmer.", 409, imp, analyse)
        try:
            import_tableur.executer(cx, analyse, imp["nom_fichier"])
        except import_tableur.ImportRefuse as exc:
            return page_import(request, str(exc), 409, imp, analyse)
        cx.execute("UPDATE imports SET etat='importé' WHERE id=?", (import_id,))
        cx.commit()
        return RedirectResponse(f"/import/{import_id}", status_code=303)

    # ------------------------------------------------------------------- indices
    @app.get("/indices", response_class=HTMLResponse)
    def page_indices(request: Request):
        obs = referentiel.lire_indices(chemin_indices)
        series = []
        for code in INDICES:
            valeurs = sorted((o for o in obs if o.serie == code), key=lambda o: o.periode)
            if valeurs:
                series.append({"code": code, "dernieres": valeurs[-5:][::-1], "releve": max(o.date_extraction for o in valeurs)})
        table, suivi, convenus = calcul.table_indices(obs), [], convenu.en_vigueur(cx, jour())
        noms = {r["code"]: r["nom"] for r in cx.execute("SELECT code, nom FROM dossiers")}
        for b in map(dict, cx.execute("SELECT * FROM baux WHERE calcule=1 AND date_effet IS NOT NULL AND archive IS NULL AND dossier IN "
                                       "(SELECT code FROM dossiers WHERE archive IS NULL) ORDER BY dossier, code").fetchall()):
            if b["id"] in convenus:
                continue                                 # loyer convenu : ce bail n'attend aucun indice
            dec = {n: d["decision"] for n, d in referentiel.decisions_du_bail(cx, b["id"]).items()}
            _, lignes = referentiel.reviser(b, table, dec, jour())
            echues_sans_indice = [l for l in lignes if l.statut == calcul.STATUT_ATTENDU]
            prochaine = next((l for l in lignes if l.echeance.date_revision > jour()), None)
            for l in [*echues_sans_indice[-1:], *([prochaine] if prochaine else [])]:
                suivi.append({"bail": b, "nom": noms.get(b["dossier"], b["dossier"]), "l": l,
                              "jours": (l.echeance.date_revision - jour()).days})
        suivi.sort(key=lambda x: x["l"].echeance.date_revision)
        return gabarits.TemplateResponse(request, "indices.html", contexte(request, page="indices", series=series, suivi=suivi))

    def collecter(code: str | None = None) -> list[dict]:
        from .pennylane_api import ClientReel
        variables = {r["code"]: r["variable_jeton"] for r in cx.execute(
            "SELECT code, variable_jeton FROM dossiers WHERE source_referentiel<>? AND archive IS NULL", (FICTIF,))}   # ni le fictif, ni une société archivée
        if code and code not in variables:
            return [{"dossier": code, "ok": False, "message": "dossier fictif : aucune collecte"}]
        # « Actualiser » ne lit que les dossiers raccordés : un dossier sans jeton n'est pas un échec
        codes = [code] if code else sorted(c for c, v in variables.items() if jetons.source(v))
        if not codes:
            return []
        return depot.synchroniser(cx, ClientReel(variables), codes, source="pennylane")

    def preparer(bail_id: int, choix: dict | None = None):
        """(analyse du dossier, situation du bail, proposition au mode de finalisation de la société, contrôles).
        `choix` : conditions et moyen de paiement choisis sur la page de création, à défaut ceux de l'abonnement existant."""
        a = analyses(bail_actif(bail_id)["dossier"])[0]
        return preparer_situation(a, next(x for x in a["situations"] if x.bail["id"] == bail_id), choix)

    def preparer_situation(a: dict, sit, choix: dict | None = None):
        prop = rp.proposer_abonnement(sit.bail, sit.courant, jour(), None, sit.courant or sit.dernier_termine, choix)
        modele = sit.courant or sit.dernier_termine or {}
        prop["mode"] = ecriture.mode_du_dossier(a["dossier"])
        prop["destinataires"] = (modele.get("parametres") or {}).get("destinataires") or []
        client = cx.execute("SELECT courriel FROM clients_pennylane WHERE dossier=? AND id=?",
                            (a["dossier"]["code"], sit.bail.get("customer_id"))).fetchone()
        prop["courriel_client"] = (client["courriel"] or "") if client else ""
        prop["corps"] = ecriture.imposer_mode(prop["corps"], a["dossier"], prop["destinataires"])
        controles = ecriture.controler(sit, prop, a["dossier"], ecriture.journal(cx, a["dossier"]["code"]), jour(),
                                      sans_appel(a["dossier"]["code"]))
        # la révision dont cet abonnement facture le loyer : celle de la période proposée, sinon la dernière appliquée
        revision = rp._d(prop.get("date_revision")) or rp._d(sit.bail.get("date_derniere_revision"))
        controles += controle_validation(sit.bail, revision) + controles_convenu(sit.bail, prop)
        return a, sit, prop, controles

    def preparer_rappel(bail_id: int, interroger: bool = True):
        """(analyse du dossier, situation du bail, proposition de facture, contrôles, simulation ?).

        `interroger` : demander à Pennylane si une facture porte déjà la référence du rappel. La liste des créations
        en lot s'en passe à l'affichage (elle s'en tient aux factures déjà collectées) ; la création, jamais."""
        a = analyses(bail_actif(bail_id)["dossier"])[0]
        return preparer_rappel_situation(a, next(x for x in a["situations"] if x.bail["id"] == bail_id), interroger)

    def preparer_rappel_situation(a: dict, sit, interroger: bool = True):
        from .pennylane_api import ClientReel
        code = a["dossier"]["code"]
        simule = sans_appel(code)
        prop = rp.proposer_facture_rappel(sit.bail, sit.courant, jour()) if sit.rappel else None
        existe = None
        if prop and not simule and interroger:           # lecture : cette référence est-elle déjà dans Pennylane ?
            try:
                existe = ClientReel({code: a["dossier"]["variable_jeton"]}).facture_existe(code, prop["reference"])
            except RuntimeError:
                existe = None
        elif prop and not simule:
            existe = sit.rappel_facture is not None
        controles = ecriture.controler_rappel(sit, prop, a["dossier"], ecriture.journal(cx, code), simule, existe)
        if prop:
            controles += controle_validation(sit.bail, rp._d(prop.get("date_revision")))
        return a, sit, prop, controles, simule

    def executer(bail_id: int, nature: str, empreinte: str, confirmation: str | None = None, relire: bool = True,
                 lot: str = "", choix: dict | None = None) -> dict:
        """Crée UN abonnement ou UNE facture de rappel, après tous les contrôles. Seul chemin vers l'écriture,
        emprunté par la création unitaire comme par chaque ligne d'un lot.

        Retourne {envoi, etat, erreur, statut}. `envoi` vaut None si rien n'a été tenté : l'erreur dit pourquoi."""
        refus = lambda erreur, statut: {"envoi": None, "etat": "", "erreur": erreur, "statut": statut}
        bail_vise = ligne_bail(bail_id)
        if bail_vise.get("archive") or societe_archivee(bail_vise["dossier"]):     # même par un formulaire ancien
            return refus("Bail ou société archivés : aucune création. Désarchiver d'abord.", 409)
        code_dossier = bail_vise["dossier"]
        if relire and not sans_appel(code_dossier):      # relecture de Pennylane juste avant d'écrire
            if not all(x["ok"] for x in collecter(code_dossier)):
                return refus("Relecture de Pennylane impossible : aucun envoi sans état à jour.", 409)
        if nature == "facture":
            a, sit, prop, controles, simule = preparer_rappel(bail_id)
        else:
            a, sit, prop, controles = preparer(bail_id, choix)
            simule = sans_appel(code_dossier)
        if prop is None or empreinte != ecriture.empreinte(prop["corps"]):
            return refus("La situation a changé depuis l'affichage : relire la proposition avant de confirmer.", 409)
        if confirmation is not None and confirmation.strip().upper() != sit.bail["code"].upper():
            return refus(f"Confirmation incorrecte : saisir le code du bail, {sit.bail['code']}.", 400)
        if not ecriture.envoi_possible(controles):
            echec = next(c for c in controles if c.bloquant and not c.ok)
            return refus(f"Envoi refusé, contrôle en échec : {echec.libelle}.", 409)
        corps = prop["corps"]
        if not simule:
            motif = verifier_ecriture(code_dossier, a["dossier"])
            if motif:
                return refus(f"Envoi refusé : {motif}.", 409)
        envoi_id = ecriture.ouvrir_envoi(cx, sit.bail, prop, corps, "simulation" if simule else "pennylane", nature=nature, lot=lot)
        if simule and nature == "facture":
            ttc = round(prop["montant_ht"] * (1 + (sit.bail.get("tva_pct") or 0) / 100), 2)
            cx.execute("""INSERT INTO factures (id, dossier, customer_id, subscription_id, numero, libelle, date, echeance,
                          montant_ht, montant_ttc, restant_du, statut, reference) VALUES (?,?,?,NULL,'',?,?,?,?,?,?,'draft',?)""",
                       (900000 + envoi_id, sit.bail["dossier"], corps["customer_id"], corps["pdf_invoice_subject"], corps["date"],
                        corps["deadline"], prop["montant_ht"], ttc, ttc, prop["reference"]))
            ecriture.clore_envoi(cx, envoi_id, "créé", 201, None, "draft", "Envoi simulé : aucun appel à Pennylane.",
                                 facture_id=900000 + envoi_id, verification="Simulation : rien à relire.")
            return {"envoi": envoi_id, "etat": "créé", "erreur": "", "statut": 201}
        if simule:
            donnees, regle = corps["customer_invoice_data"], corps["recurring_rule"]
            montant = sum(float(l["raw_currency_unit_price"]) * float(l.get("quantity", 1)) for l in donnees["invoice_lines"])
            cx.execute("""INSERT INTO abonnements (id, dossier, customer_id, label, statut, mode, debut, fin, prochaine_occurrence,
                          type_regle, intervalle, montant_ht, parametres) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (800000 + envoi_id, sit.bail["dossier"], corps["customer_id"], corps["label"], "not_started",
                        corps["mode"]["type"], prop["debut"], prop["derniere_occurrence"], prop["debut"],
                        regle["type"], regle.get("interval", 1), round(montant, 2),
                        json.dumps(ecriture.parametres_du_corps(corps), ensure_ascii=False)))
            ecriture.clore_envoi(cx, envoi_id, "créé", 201, 800000 + envoi_id, "not_started", "Envoi simulé : aucun appel à Pennylane.",
                                 verification="Simulation : rien à relire.")
            return {"envoi": envoi_id, "etat": "créé", "erreur": "", "statut": 201}
        try:
            etat, http, reponse, brut = (ecriture.creer_facture_dans_pennylane if nature == "facture"
                                         else ecriture.creer_dans_pennylane)(a["dossier"], corps)
        except PermissionError as exc:
            ecriture.clore_envoi(cx, envoi_id, "refusé", None, None, "", str(exc))
            return {"envoi": envoi_id, "etat": "refusé", "erreur": str(exc), "statut": 403}
        identifiant = (reponse or {}).get("id")
        ecriture.clore_envoi(cx, envoi_id, etat, http, None if nature == "facture" else identifiant, (reponse or {}).get("status", ""), brut,
                             facture_id=identifiant if nature == "facture" else None,
                             verification=ecriture.verifier_reponse(nature, corps, reponse) if etat == "créé" else "")
        if etat == "créé" and relire:
            collecter(sit.bail["dossier"])
        return {"envoi": envoi_id, "etat": etat, "erreur": "", "statut": http or 0}

    def envois_bloquants(sit, prop: dict | None, simule: bool) -> list[dict]:
        """Envois du journal qui interdisent cette création, avec ce que la dernière lecture de Pennylane dit de ce
        qu'ils avaient créé : de quoi lever le blocage ici même, sans chercher l'envoi dans le journal."""
        if not prop:
            return []
        cle = ecriture.cle_idempotence(sit.bail["dossier"], sit.bail["code"], prop["debut"])
        sortie = []
        for e in ecriture.journal(cx, sit.bail["dossier"]):
            if (e["cle"] != cle or e.get("bail_id") not in (None, sit.bail["id"]) or e.get("acquitte")
                    or e["etat"] not in ("créé", "en cours", "incertain") or (e.get("mode") == "simulation" and not simule)):
                continue
            objet = None
            if e["etat"] == "créé" and e.get("mode") != "simulation":
                table, ident = ("factures", e.get("facture_id")) if e.get("nature") == "facture" else ("abonnements", e.get("subscription_id"))
                objet = cx.execute(f"SELECT statut FROM {table} WHERE dossier=? AND id=?", (e["dossier"], ident)).fetchone()
            sortie.append({**e, "disparu": objet_disparu(e) if e["etat"] == "créé" else None,
                           "statut_lu": objet["statut"] if objet else None})
        return sortie

    def page_creation(request: Request, bail_id: int, erreur: str = "", statut: int = 200, choix: dict | None = None):
        a, sit, prop, controles = preparer(bail_id, choix)
        return gabarits.TemplateResponse(request, "creation.html", contexte(
            request, page="baux", a=a, sit=sit, prop=prop, controles=controles, erreur=erreur,
            bloquants=envois_bloquants(sit, prop, sans_appel(a["dossier"]["code"])),
            possible=ecriture.envoi_possible(controles), empreinte=ecriture.empreinte(prop["corps"]),
            sans_appel=sans_appel(a["dossier"]["code"]), choix=choix or {},
            corps=json.dumps(prop["corps"], ensure_ascii=False, indent=2)), status_code=statut)

    def lire_choix(champs) -> dict:
        return rp.choix_paiement(champs.get("conditions"), champs.get("paiement"))

    @app.get("/baux/{bail_id}/abonnement", response_class=HTMLResponse)
    def creation(request: Request, bail_id: int):
        return page_creation(request, bail_id, choix=lire_choix(request.query_params))

    @app.post("/baux/{bail_id}/abonnement")
    async def creer(request: Request, bail_id: int):
        champs = await formulaire(request)
        choix = lire_choix(champs)
        r = executer(bail_id, "abonnement", champs.get("empreinte", ""), champs.get("confirmation", ""), choix=choix)
        if r["envoi"] is None or r["statut"] == 403:
            return page_creation(request, bail_id, r["erreur"], r["statut"], choix)
        return RedirectResponse(f"/envois/{r['envoi']}", status_code=303)

    # ------------------------------------------------ facture de rappel, en brouillon
    def page_rappel(request: Request, bail_id: int, erreur: str = "", statut: int = 200):
        a, sit, prop, controles, simule = preparer_rappel(bail_id)
        return gabarits.TemplateResponse(request, "rappel.html", contexte(
            request, page="baux", a=a, sit=sit, prop=prop, controles=controles, erreur=erreur, sans_appel=simule,
            bloquants=envois_bloquants(sit, prop, simule),
            possible=prop is not None and ecriture.envoi_possible(controles),
            empreinte=ecriture.empreinte(prop["corps"]) if prop else "",
            corps=json.dumps(prop["corps"], ensure_ascii=False, indent=2) if prop else ""), status_code=statut)

    @app.get("/baux/{bail_id}/rappel", response_class=HTMLResponse)
    def rappel(request: Request, bail_id: int):
        return page_rappel(request, bail_id)

    @app.post("/baux/{bail_id}/rappel")
    async def rappel_creer(request: Request, bail_id: int):
        champs = await formulaire(request)
        r = executer(bail_id, "facture", champs.get("empreinte", ""), champs.get("confirmation", ""))
        if r["envoi"] is None or r["statut"] == 403:
            return page_rappel(request, bail_id, r["erreur"], r["statut"])
        return RedirectResponse(f"/envois/{r['envoi']}", status_code=303)

    # ------------------------------------------------ créations en lot
    def candidats(an: list[dict] | None = None) -> list[dict]:
        """Tout ce que la console propose de créer, tous dossiers confondus : abonnements de la période suivante
        et factures de rappel. Chaque ligne porte ses contrôles ; seules les lignes sans contrôle bloquant sont cochables."""
        lignes = []
        for a in (analyses() if an is None else an):
            code = a["dossier"]["code"]
            for sit in a["situations"]:
                propositions = []
                if sit.proposition and sit.suivant is None:      # période suivante pas encore créée
                    _, _, prop, controles = preparer_situation(a, sit)
                    lignes_f = prop["corps"]["customer_invoice_data"]["invoice_lines"]
                    propositions.append(("abonnement", prop, controles, round(sum(
                        float(l["raw_currency_unit_price"]) * float(l.get("quantity", 1)) for l in lignes_f), 2),
                        f"du {_date_fr(prop['debut'])}" + (f" au {_date_fr(prop['derniere_occurrence'])}, {prop['occurrences']} occurrence(s)"
                                                           if prop["occurrences"] else ", sans terme")))
                if sit.rappel and sit.rappel["echeances"] and sit.rappel_facture is None:
                    _, _, prop, controles, _ = preparer_rappel_situation(a, sit, interroger=False)
                    if prop:
                        propositions.append(("facture", prop, controles, prop["montant_ht"],
                                             f"révision du {_date_fr(prop['date_revision'])}, {prop['echeances']} échéance(s)"))
                for nature, prop, controles, montant, periode in propositions:
                    bloquants = [c for c in controles if c.bloquant and not c.ok]
                    lignes.append({"a_valider": bool(bloquants) and all(c.libelle == CONTROLE_VALIDATION for c in bloquants),
                                   "point": bool(bloquants) and all(c.libelle == CONTROLE_POINT for c in bloquants),
                                   "cle": f"{sit.bail['id']}:{nature}:{ecriture.empreinte(prop['corps'])}", "nature": nature,
                                   "dossier": a["dossier"], "bail": sit.bail, "montant": montant, "periode": periode,
                                   "pret": not bloquants, "bloquants": bloquants, "simule": sans_appel(code),
                                   "revision": prop.get("date_revision"), "debut": prop.get("debut"),
                                   "mode": prop.get("mode") if nature == "abonnement" else ecriture.MODE_IMPOSE,
                                   "avertissements": [c for c in controles if not c.bloquant and not c.ok]})
        return lignes

    # ------------------------------------------- réindexations : la chaîne, étape par étape
    ETAPES = {"indice": "Indice attendu", "valider": "À valider par le bailleur", "courrier": "Courriers à envoyer",
              "creer": "À créer dans Pennylane", "faite": "Terminées"}

    def action_de(l: dict) -> dict:
        """La seule action proposée sur une réindexation, dans l'ordre du parcours : rattacher le client, attendre
        l'indice, valider, envoyer le courrier, créer l'abonnement, facturer le rappel, lever un blocage."""
        b, r, ab, ra = l["bail"], l["r"], l["ab"], l["ra"]
        aller = lambda type_, libelle, lien, texte="": {"type": type_, "libelle": libelle, "lien": lien, "texte": texte}
        if b.get("customer_id") is None:
            return aller("client", "Rattacher le client", f"/dossiers/{b['dossier']}/clients", "Bail sans client Pennylane")
        if l["point"]:
            return aller("point", "Faire le point", None)
        if l["indice"] in ("attendu", "retard"):
            return aller("attente", "", None, f"Attendre l'indice {r['indice'].replace('-', ' ')}"
                         + (" : date passée, un rappel sera dû" if l["indice"] == "retard" else ""))
        if l["validation"] == "a_valider":
            return aller("valider", "Valider", None)
        if l["courrier"] == "a_envoyer":
            return aller("courrier", "Courrier", None)
        if ab and ab["pret"]:
            return aller("creer", "Créer l'abonnement au nouveau loyer" if r else "Créer l'abonnement", f"/baux/{b['id']}/abonnement")
        if ra and ra["pret"]:
            return aller("creer", "Facturer le rappel", f"/baux/{b['id']}/rappel")
        if l["abonnement"] == "borner":
            return aller("bloque", "Voir le bail", f"/baux/{b['id']}", "Abonnement en cours à borner dans Pennylane, puis actualiser")
        if ab or ra:
            return aller("bloque", "Voir le blocage", f"/baux/{b['id']}/{'abonnement' if ab else 'rappel'}", "Création bloquée")
        if l["abonnement"] == "plus_tard":
            return aller("plus_tard", "Préparer dès maintenant", f"/baux/{b['id']}/abonnement", "Abonnement suivant pas encore proposé")
        return aller("terminee", "", None, "Terminée" if l["abonnement"] in ("cree", "sans") else "")

    def chaine(horizon: int = 90, dossier: str = "", an: list[dict] | None = None) -> list[dict]:
        """Une ligne par réindexation, toutes sociétés : où elle en est, de l'indice à l'abonnement Pennylane.

        Réunit ce que la console sait déjà : les révisions à piloter (en retard d'indice, ou à venir dans l'horizon)
        et tout ce qu'elle propose de créer (abonnement de la période suivante, facture de rappel), quelle qu'en
        soit la date. Une création qui ne répercute aucune révision a sa ligne, sans date de révision."""
        an = analyses(dossier or None) if an is None else an
        sits = {x.bail["id"]: (a, x) for a in an for x in a["situations"]}
        lignes: dict[tuple, dict] = {}

        def revision_du(sit, d: date) -> dict:
            """Ce que la console sait de la révision du `d` : détail du calcul si le bail est calculé, valeurs importées sinon."""
            b = sit.bail
            r = {"date": d, "numero": None, "indice": b.get("indice") or "", "publie": True, "gel": False,
                 "avant": b.get("loyer_precedent_annuel"), "apres": b.get("loyer_attendu_annuel"), "variation": None, "courrier_le": None,
                 "cle": cle_revision(b, d), "decision": DECISIONS[0], "valide": validation(b, d)}
            if b.get("calcule") and b.get("date_effet"):
                _, revs, dec = revisions(b)
                l = next((x for x in revs if x.echeance.date_revision == d), None)
                if l is not None:
                    r.update(numero=l.echeance.numero, indice=f"{b['indice']} {l.echeance.trimestre_reference}",
                             publie=l.indice_reference is not None, gel=est_gel(l.decision), avant=l.loyer_precedent,
                             apres=l.loyer_retenu, variation=l.variation_pct, decision=l.decision,
                             courrier_le=dec.get(l.echeance.numero, {}).get("courrier_le"))
            return r

        def poser(bail_id: int, r: dict | None, pilote: dict | None = None) -> dict:
            a, sit = sits[bail_id]
            d = r["date"] if r else None
            jours = (d - jour()).days if d else None
            indice = "sans" if r is None else "gel" if r["gel"] else "publie" if r["publie"] else "retard" if jours < 0 else "attendu"
            en_attente = indice in ("attendu", "retard")
            valide = r.get("valide") if r else None
            validation_ = "sans" if r is None else "attente" if en_attente else "validee" if valide else "a_valider"
            if r is None or r["numero"] is None:
                courrier = "sans"
            elif r["courrier_le"]:
                courrier = "envoye"
            elif en_attente:
                courrier = "attente"
            elif validation_ == "a_valider":
                courrier = "apres_validation"            # après validation seulement
            else:                                        # même liste que le ZIP : les révisions à préparer, pas le passé
                courrier = "a_envoyer" if pilote and pilote["etat"] == "a_faire" else "non_date"
            if pilote is None:
                abonnement = "sans"
            elif pilote["abonnement_pret"]:
                abonnement = "cree"
            elif en_attente:
                abonnement = "attente"
            elif r["gel"]:
                abonnement = "sans"
            else:
                abonnement = "borner" if any(e.type == "NON_BORNE" for e in sit.ecarts) else "plus_tard"
            l = {"bail": sit.bail, "dossier": a["dossier"], "sit": sit, "date": d, "jours": jours, "r": r, "indice": indice,
                 "validation": validation_, "valide": valide, "courrier": courrier, "abonnement": abonnement, "ab": None, "rappel": "sans", "ra": None}
            lignes[(bail_id, d)] = l
            return l

        for p in pilotage(an, horizon):
            poser(p["bail"]["id"], p, p)
        for c in candidats(an):
            bail_id = c["bail"]["id"]
            sit = sits[bail_id][1]
            d = rp._d(c["revision"])
            if d is None and sit.rappel:                 # révision échue non répercutée : même ligne que son rappel
                d = rp._d(sit.bail.get("date_derniere_revision"))
            l = lignes.get((bail_id, d)) or poser(bail_id, revision_du(sit, d) if d else None)
            etat = "pret" if c["pret"] else "a_valider" if c["a_valider"] else "point" if c["point"] else "bloque"
            if c["nature"] == "facture":
                l["rappel"], l["ra"] = etat, c
            elif l["indice"] in ("attendu", "retard"):
                l["abonnement"] = "attente"              # rien à créer tant que le loyer révisé n'est pas connu
            else:
                l["abonnement"], l["ab"] = etat, c
        for bail_id, (_, sit) in sits.items():           # loyers convenus : le point annuel, même sans rien à créer
            sorti = rp._d(sit.bail.get("date_sortie"))
            if convenu.point_a_faire(sit.bail, jour()) and (bail_id, None) not in lignes and not (sorti and sorti <= jour()):
                poser(bail_id, None)
        for l in lignes.values():
            sit = l["sit"]
            l["point"] = convenu.point_a_faire(sit.bail, jour())
            if l["point"]:                               # de quoi remplir le formulaire du point, sur place
                suivante = rp.echeance_suivante(sit.courant) if sit.courant else None
                l.update(n=rp.ECHEANCES_PAR_AN[sit.bail["convenu"]["periodicite"]], revue=convenu.revue_suivante(jour(), l["point"]),
                         depuis=max(suivante or rp.ajouter_mois(date(jour().year, jour().month, 1), 1), jour()))
            if l["rappel"] == "sans" and sit.rappel_facture is not None and l["date"] == rp._d(sit.bail.get("date_derniere_revision")):
                l["rappel"] = "facture"
            if l["validation"] == "validee" and "a_valider" in (l["abonnement"], l["rappel"]):
                l["validation"] = "a_valider"            # création en attente d'une révision qui reste à valider
            l["etapes"] = {e for e, vrai in (("indice", l["indice"] in ("attendu", "retard")), ("valider", l["validation"] == "a_valider"),
                                             ("courrier", l["courrier"] == "a_envoyer"),
                                             ("creer", l["abonnement"] in ("pret", "bloque", "borner") or l["rappel"] in ("pret", "bloque"))) if vrai}
            if not l["etapes"] and l["abonnement"] in ("cree", "sans"):
                l["etapes"] = {"faite"}
            l["creations"] = [c for c in (l["ab"], l["ra"]) if c]
            l["action"] = action_de(l)
            # révision déjà échue et chiffrée, qui reste à répercuter dans Pennylane : à part des réindexations à venir
            l["passee"] = l["date"] is not None and l["jours"] < 0 and l["indice"] not in ("attendu", "retard")
        return sorted(lignes.values(), key=lambda l: (l["date"] or l["point"] or (rp._d(l["creations"][0]["debut"][-10:]) if l["creations"] else None) or jour(),
                                                      l["dossier"]["nom"], l["bail"]["code"]))

    def noms_societes() -> dict[str, str]:
        return {r["code"]: r["nom"] for r in cx.execute("SELECT code, nom FROM dossiers WHERE archive IS NULL ORDER BY nom")}

    def ecarts_a_corriger(ecarts) -> list:
        """Écarts entre le bail et Pennylane : ni les informations, ni les dépôts de garantie, qui relèvent du suivi du locataire."""
        return [e for e in ecarts if e.gravite != "info" and e.type not in SUIVI_LOCATAIRE]

    ACTIONS = {"point": "Points annuels à faire", "valider": "À valider", "courrier": "Courriers à envoyer", "creer": "À créer dans Pennylane", "bloque": "Bloquées",
               "attente": "Indice attendu", "terminee": "Terminées"}

    def filtrer_actions(lignes: list[dict], action: str) -> list[dict]:
        return [l for l in lignes if not action or l["action"]["type"] == action or (action == "bloque" and l["action"]["type"] == "client")]

    def compter_actions(lignes: list[dict]) -> dict:
        return {a: len(filtrer_actions(lignes, a)) for a in ACTIONS}

    # ------------------------------------------------------------ à faire : la vue cabinet
    @app.get("/", response_class=HTMLResponse)
    def accueil(request: Request, action: str = "", horizon: int = 90, message: str = "", erreur: str = "", etape: str = ""):
        """Toutes les réindexations à venir, toutes sociétés, triées par date d'effet : une ligne, une action.
        Les écarts avec Pennylane y remontent par leur compteur."""
        if etape:                                        # anciens liens vers les étapes de la page des réindexations
            return reindexations(etape=etape, horizon=horizon)
        horizon = min(max(horizon, 30), 730)
        action = action if action in ACTIONS else ""
        an = analyses()
        toutes = chaine(horizon, "", an)
        a_corriger = ecarts_a_corriger([e for a in an for e in a["ecarts"]])
        params = {k: v for k, v in (("action", action), ("horizon", horizon if horizon != 90 else "")) if v}
        lien = lambda **ch: "/" + (lambda q: "?" + urllib.parse.urlencode(q) if q else "")({k: v for k, v in {**params, **ch}.items() if v})
        return gabarits.TemplateResponse(request, "accueil.html", contexte(
            request, page="accueil", message=message, erreur=erreur, lignes=filtrer_actions(toutes, action), nb_total=len(toutes),
            compte=compter_actions(toutes), action=action, ACTIONS=ACTIONS, horizon=horizon, lien=lien, DECISIONS=DECISIONS,
            retour=lien(), nb_bloquants=sum(1 for e in a_corriger if e.gravite == "bloquant"),
            nb_a_traiter=sum(1 for e in a_corriger if e.gravite == "a_traiter"),
            nb_societes_ko=sum(1 for a in an if ecarts_a_corriger(a["ecarts"])), nb_societes=len(an),
            nb_prets=sum(1 for l in toutes for c in l["creations"] if c["pret"])))

    @app.get("/reindexations")
    def reindexations(etape: str = "", dossier: str = "", horizon: int = 90, message: str = ""):
        """Ancienne page du calendrier : il est maintenant dans « À faire » et dans l'onglet « Révisions » de chaque société."""
        if etape == "courrier":
            cible, q = "/courriers", {"dossier": dossier}
        elif etape == "creer":
            cible, q = (f"/dossiers/{dossier}/abonnements" if dossier else "/abonnements"), {}
        elif dossier:
            cible, q = f"/dossiers/{dossier}/revisions", {}
        else:
            cible, q = "/", {"action": {"indice": "attente", "faite": "terminee", "valider": "valider"}.get(etape, "")}
        q = {k: v for k, v in {**q, "horizon": horizon if horizon != 90 else "", "message": message}.items() if v}
        return RedirectResponse(cible + ("?" + urllib.parse.urlencode(q) if q else ""), status_code=303)

    # ------------------------------------------------------------ sociétés : la liste, puis la fiche à onglets
    @app.get("/societes", response_class=HTMLResponse)
    def page_societes(request: Request):
        """Une carte par société : ce qui l'attend, et l'accès direct à ses révisions, abonnements, journal et états."""
        an = analyses()
        par_code: dict[str, list] = {}
        for l in chaine(90, "", an):
            par_code.setdefault(l["dossier"]["code"], []).append(l)
        cartes = []
        for a in an:
            lignes = par_code.get(a["dossier"]["code"], [])
            ec = ecarts_a_corriger(a["ecarts"])
            a_venir = [l["date"] for l in lignes if l["date"] and l["date"] >= jour()]
            cartes.append({"d": a["dossier"], "nb_baux": a["nb_baux"], "compte": compter_actions(lignes),
                           "prochaine": min(a_venir) if a_venir else None,
                           "bloquants": sum(1 for e in ec if e.gravite == "bloquant"), "a_traiter": sum(1 for e in ec if e.gravite == "a_traiter"),
                           "collecte": collectes().get(a["dossier"]["code"])})
        return gabarits.TemplateResponse(request, "societes.html", contexte(request, page="societes", cartes=cartes))

    def societe_ou_404(code: str) -> tuple[dict, list[dict]]:
        """(société, son analyse) pour un onglet de la fiche. Une société archivée se consulte."""
        an = analyses(code, archives=societe_archivee(code))
        if not an:
            raise HTTPException(404, "Dossier inconnu")
        return an[0]["dossier"], an

    @app.get("/dossiers/{code}/revisions", response_class=HTMLResponse)
    def societe_revisions(request: Request, code: str, action: str = "", horizon: int = 365, message: str = "", erreur: str = ""):
        """Onglet « Révisions » : les réindexations de la société, de l'indice à l'abonnement, et l'action de chacune."""
        d, an = societe_ou_404(code)
        horizon = min(max(horizon, 30), 730)
        action = action if action in ACTIONS else ""
        toutes = [] if d.get("archive") else chaine(horizon, d["code"], an)
        params = {k: v for k, v in (("action", action), ("horizon", horizon if horizon != 365 else "")) if v}
        base = f"/dossiers/{d['code']}/revisions"
        lien = lambda **ch: base + (lambda q: "?" + urllib.parse.urlencode(q) if q else "")({k: v for k, v in {**params, **ch}.items() if v})
        return gabarits.TemplateResponse(request, "societe_revisions.html", contexte(
            request, page="societes", d=d, onglet="revisions", lignes=filtrer_actions(toutes, action), nb_total=len(toutes),
            compte=compter_actions(toutes), action=action, ACTIONS=ACTIONS, horizon=horizon, lien=lien, retour=lien(),
            DECISIONS=DECISIONS, message=message, erreur=erreur,
            nb_courriers=sum(1 for l in toutes if l["courrier"] == "a_envoyer")))

    def suivi_des_revisions(an: list[dict]) -> list[dict]:
        """Journal de suivi d'une société, une ligne par révision : ancien loyer, indice, nouveau loyer, date d'effet,
        validation du bailleur, courrier, création dans Pennylane. Ce n'est pas un journal comptable."""
        lignes = []
        for a in an:
            envois = [e for e in ecriture.journal(cx, a["dossier"]["code"]) if e["etat"] == "créé"]
            for sit in a["situations"]:
                b = sit.bail
                du_bail = [e for e in envois if e.get("bail_id") == b["id"]]
                revs = [{"date": rp._d(h["depuis"]), "indice": "loyer convenu", "valeur": None, "avant": None, "apres": h["loyer"],
                         "decision": convenu.MOTIFS.get(h["motif"], h["motif"]), "courrier_le": None,
                         "valide": {"decision": convenu.MOTIFS.get(h["motif"], h["motif"]), "valide_le": (h["horodatage"] or "")[:10],
                                    "valide_par": h["auteur"], "commentaire": h["commentaire"]}} for h in convenu.historique(cx, b["id"])]
                suspendu = bool(b.get("convenu"))        # révisions du bail suspendues : seules restent celles qui ont été décidées
                brut = ligne_bail(b["id"]) if suspendu else b
                if brut.get("calcule") and brut.get("date_effet"):
                    _, calculees, dec = revisions(brut)
                    for l in calculees:
                        d_ = l.echeance.date_revision
                        x = dec.get(l.echeance.numero, {})
                        if suspendu and not x:
                            continue
                        if d_ > jour() and l.loyer_retenu is None and not x:
                            continue                     # à venir, indice non publié, rien de décidé : pas encore un fait
                        revs.append({"date": d_, "indice": f"{brut['indice']} {l.echeance.trimestre_reference}".replace("-", " "),
                                     "valeur": l.indice_reference, "avant": l.loyer_precedent,
                                     "apres": l.loyer_precedent if est_gel(l.decision) else l.loyer_retenu,
                                     "decision": l.decision, "courrier_le": x.get("courrier_le"),
                                     "valide": validation(b, d_, l.echeance.numero)})
                else:
                    derniere, prochaine = rp._d(b.get("date_derniere_revision")), rp._d(b.get("date_prochaine_revision"))
                    if derniere:
                        revs.append({"date": derniere, "indice": b.get("indice") or "", "valeur": None, "avant": b.get("loyer_precedent_annuel"),
                                     "apres": b.get("loyer_attendu_annuel"), "decision": DECISIONS[0], "courrier_le": None,
                                     "valide": validation(b, derniere)})
                    if prochaine and b.get("loyer_prochain_annuel") is not None:
                        revs.append({"date": prochaine, "indice": b.get("indice") or "", "valeur": None, "avant": b.get("loyer_attendu_annuel"),
                                     "apres": b.get("loyer_prochain_annuel"), "decision": DECISIONS[0], "courrier_le": None,
                                     "valide": validation(b, prochaine)})
                revs.sort(key=lambda r: r["date"])
                for i, r in enumerate(revs):
                    suivante = revs[i + 1]["date"] if i + 1 < len(revs) else date.max
                    r["bail"], r["dossier"] = b, a["dossier"]
                    r["envois"] = [e for e in du_bail if (
                        e["cle"].endswith(f"rappel-{r['date'].isoformat()}") if e.get("nature") == "facture"
                        else r["date"] <= (rp._d(e["cle"][-10:]) or date.min) < suivante)]
                lignes += revs
        return sorted(lignes, key=lambda r: (r["date"], r["bail"]["code"]), reverse=True)

    @app.get("/dossiers/{code}/journal", response_class=HTMLResponse)
    def societe_journal(request: Request, code: str):
        """Onglet « Journal » : le suivi des révisions, puis ce qui a été envoyé à Pennylane et les dernières actions."""
        d, an = societe_ou_404(code)
        envois = ecriture.journal(cx, d["code"])
        return gabarits.TemplateResponse(request, "societe_journal.html", contexte(
            request, page="societes", d=d, onglet="journal", suivi=suivi_des_revisions(an), envois=envois[:50], nb_envois=len(envois),
            VALIDATION_DEPUIS=VALIDATION_DEPUIS,
            historique=[dict(r) for r in cx.execute("SELECT * FROM historique WHERE dossier=? ORDER BY id DESC LIMIT 40", (d["code"],))]))

    @app.get("/dossiers/{code}/abonnements", response_class=HTMLResponse)
    def societe_abonnements(request: Request, code: str, message: str = ""):
        d, _ = societe_ou_404(code)
        return page_abonnements(request, d["code"], message=message, societe=d)

    @app.get("/dossiers/{code}/etats", response_class=HTMLResponse)
    def societe_etats(request: Request, code: str, debut: str = "", annee: int | None = None):
        d, _ = societe_ou_404(code)
        return page_etats(request, d["code"], debut, annee, societe=d)

    # ------------------------------------------------------------ courriers aux locataires, en lot
    @app.get("/courriers", response_class=HTMLResponse)
    def courriers(request: Request, horizon: int = 90, dossier: str = "", message: str = ""):
        """Les courriers de réindexation, toutes sociétés ou une seule : à envoyer (révisions validées), en attente, envoyés."""
        horizon = min(max(horizon, 30), 730)
        toutes = chaine(horizon, dossier)
        par = lambda *etats: [l for l in toutes if l["courrier"] in etats]
        envoyes = sorted(par("envoye"), key=lambda l: l["r"]["courrier_le"] or "", reverse=True)
        return gabarits.TemplateResponse(request, "courriers.html", contexte(
            request, page="accueil", horizon=horizon, dossier=dossier, message=message, noms=noms_societes(),
            a_envoyer=par("a_envoyer"), non_dates=par("non_date"), attente=par("attente", "apres_validation"), envoyes=envoyes))

    # ------------------------------------------------------------ abonnements à créer
    def statut_abonnement(sit, r: dict | None, cand: dict | None) -> dict:
        """Où en est l'abonnement de la période suivante d'un bail, et pourquoi : prêt, bloqué, pas encore créable, créé."""
        b = sit.bail
        base = {"bail": b, "sit": sit, "r": r, "cand": cand, "lien": None, "bouton": ""}
        if cand and cand["point"]:
            return {**base, "etat": "point", "date": rp._d(cand["debut"]) or jour(), "texte": cand["bloquants"][0].detail,
                    "lien": f"/baux/{b['id']}#convenu", "bouton": "Faire le point"}
        if cand and cand["a_valider"]:
            return {**base, "etat": "a_valider", "date": rp._d(cand["debut"]) or jour(),
                    "texte": f"Après la validation du bailleur : {cand['bloquants'][0].detail}",
                    "lien": f"/dossiers/{b['dossier']}/revisions?action=valider", "bouton": "Valider la révision"}
        if cand:
            return {**base, "etat": "pret" if cand["pret"] else "bloque", "texte": cand["periode"],
                    "lien": f"/baux/{b['id']}/abonnement", "bouton": "Ouvrir la création" if cand["pret"] else "Voir le détail"}
        if b.get("customer_id") is None:
            return {**base, "etat": "client", "texte": "Bail non rattaché à son client Pennylane : la console ne lit pas sa facturation "
                                                       "et ne peut pas lui créer d'abonnement.",
                    "lien": f"/dossiers/{b['dossier']}/clients", "bouton": "Rattacher le client"}
        borne = next((e for e in sit.ecarts if e.type == "NON_BORNE"), None)
        if borne:
            return {**base, "etat": "borner", "texte": f"{borne.detail} À faire dans Pennylane : {borne.action[0].lower() + borne.action[1:]}."}
        if sit.suivant:
            return {**base, "etat": "cree", "texte": f"Abonnement n° {sit.suivant['id']} à partir du {_date_fr(sit.suivant.get('debut'))}, "
                                                     f"{_eur(sit.suivant.get('montant_ht'), 2)} HT par occurrence."}
        courant = sit.courant
        fin = rp._d(courant.get("fin")) if courant else None
        if courant is None or fin is None:
            return {**base, "etat": "a_jour", "texte": f"Abonnement n° {courant['id']} en cours, sans terme : rien à renouveler."
                    if courant else "Aucun abonnement à créer."}
        suivante = rp.echeance_suivante(courant)
        if r and not r["publie"] and not r["gel"] and suivante and r["date"] <= suivante:
            return {**base, "etat": "attente", "date": suivante, "texte": f"Dès la publication de l'indice {r['indice']} : la période du {_date_fr(suivante)} "
                                                        f"porte la réindexation du {_date_fr(r['date'])}, dont le loyer n'est pas encore connu."}
        proposee = suivante - timedelta(days=rp.DELAI_RENOUVELLEMENT) if suivante else None
        return {**base, "etat": "plus_tard", "date": suivante, "texte": f"Abonnement n° {courant['id']} en cours jusqu'au {_date_fr(fin)}. "
                                                      f"La période suivante sera proposée à partir du {_date_fr(proposee)}, "
                                                      f"{rp.DELAI_RENOUVELLEMENT} jours avant son début ; elle peut être préparée dès maintenant.",
                "lien": f"/baux/{b['id']}/abonnement", "bouton": "Préparer dès maintenant"}

    def statuts_abonnements(an: list[dict], cands: list[dict] | None = None) -> list[dict]:
        cands = candidats(an) if cands is None else cands
        par_bail = {c["bail"]["id"]: c for c in cands if c["nature"] == "abonnement"}
        sortis = lambda b: b.get("date_sortie") and str(b["date_sortie"])[:10] <= jour().isoformat()
        sortie = []
        for x in composer(an)[0]:
            for l in x["lignes"]:
                b = l["sit"].bail
                if b.get("archive") or (sortis(b) and b["id"] not in par_bail):
                    continue
                sortie.append({**statut_abonnement(l["sit"], l["r"], par_bail.get(b["id"])), "dossier": x["a"]["dossier"]})
        return sortie

    def page_abonnements(request: Request, dossier: str = "", erreur: str = "", statut: int = 200,
                         resultats: list[dict] | None = None, lot: str = "", message: str = "", societe: dict | None = None):
        """Ce qu'il y a à créer dans Pennylane. Sans société : la création en lot, toutes sociétés. Avec `societe` : l'onglet
        « Abonnements » de sa fiche, qui montre aussi les abonnements lus dans Pennylane."""
        an = analyses(dossier or None)
        cands = candidats(an)
        statuts = statuts_abonnements(an, cands)
        prets = sorted([c for c in cands if c["pret"]], key=lambda c: (c["debut"] or c["revision"] or "", c["dossier"]["nom"], c["bail"]["code"]))
        bloques = [c for c in cands if not c["pret"] and not c["a_valider"] and not c["point"]]
        rappels_a_valider = [c for c in cands if c["a_valider"] and c["nature"] == "facture"]
        a_corriger = [s for s in statuts if s["etat"] in ("client", "borner")]
        plus_tard = sorted([s for s in statuts if s["etat"] in ("attente", "plus_tard", "a_valider", "point")],
                           key=lambda s: (s["etat"] not in ("a_valider", "point"), s["date"], s["dossier"]["nom"], s["bail"]["code"]))
        a_jour = [s for s in statuts if s["etat"] in ("cree", "a_jour")]
        codes = {a["dossier"]["code"] for a in an}
        derniers = [e for e in ecriture.journal(cx) if e["dossier"] in codes][:10]
        lus = []
        if societe:                                      # les abonnements de la société, tels que lus dans Pennylane
            x = depot.charger(cx, societe["code"], jour(), chemin_indices, bool(societe.get("archive")))[0]
            par_bail, orphelins = rp.rattacher(x["baux"], x["abonnements"], x["liens"].get("abonnements"))
            baux = {b["id"]: b for b in x["baux"]}
            clients = {c["id"]: c for c in depot.clients_du_dossier(cx, societe["code"])}
            ordre = {"in_progress": 0, "not_started": 1, "pending": 2, "draft": 3}
            lus = [{**r, "bail": baux.get(bail_id), "client": clients.get(r.get("customer_id"))}
                   for bail_id, abos in [*par_bail.items(), (None, orphelins)] for r in abos]
            lus.sort(key=lambda r: (ordre.get(r.get("statut"), 9), (r["bail"] or {}).get("code") or "~", r.get("debut") or ""))
        return gabarits.TemplateResponse(request, "abonnements.html", contexte(
            request, page="societes" if societe else "accueil", dossier=dossier, noms=noms_societes(), erreur=erreur, message=message,
            resultats=resultats, lot=lot, prets=prets, bloques=bloques, a_corriger=a_corriger, plus_tard=plus_tard, a_jour=a_jour,
            rappels_a_valider=rappels_a_valider, d=societe, onglet="abonnements", lus=lus, a=an[0] if societe and an else None,
            derniers=derniers, sans_relecture=sorted({c["mode"] for c in prets if c["mode"] != ecriture.MODE_IMPOSE})), status_code=statut)

    @app.get("/abonnements", response_class=HTMLResponse)
    def abonnements(request: Request, dossier: str = "", message: str = ""):
        """Création en lot, toutes sociétés. Les abonnements d'une société sont dans l'onglet « Abonnements » de sa fiche."""
        if dossier:
            return RedirectResponse(f"/dossiers/{dossier}/abonnements", status_code=303)
        return page_abonnements(request, message=message)

    @app.get("/creations")
    def creations():
        return RedirectResponse("/abonnements", status_code=303)

    @app.post("/creations")
    async def creations_lancer(request: Request):
        champs = urllib.parse.parse_qs((await request.body()).decode("utf-8"))
        choix = champs.get("choix", [])
        origine = (champs.get("dossier") or [""])[0]       # lot lancé depuis l'onglet « Abonnements » d'une société : on y revient
        societe = dossier_ou_404(origine) if origine else None

        page = lambda **kw: page_abonnements(request, societe["code"] if societe else "", societe=societe, **kw)

        if not choix:
            return page(erreur="Aucune création cochée.", statut=400)
        if (champs.get("confirmation") or [""])[0].strip() != str(len(choix)):
            return page(erreur=f"Confirmation incorrecte : {len(choix)} création(s) cochée(s), saisir ce nombre.", statut=400)
        demandes = []
        for c in choix:
            morceaux = c.split(":")
            if len(morceaux) != 3 or not morceaux[0].isdigit() or morceaux[1] not in ("abonnement", "facture"):
                return page(erreur="Demande illisible : recharger la page.", statut=400)
            demandes.append((int(morceaux[0]), morceaux[1], morceaux[2]))
        lot = datetime.now().strftime("%Y%m%d-%H%M%S")
        # une seule relecture de Pennylane par dossier réel, avant la première écriture du lot
        relus: dict[str, bool] = {}
        for bail_id, _, _ in demandes:
            code = ligne_bail(bail_id)["dossier"]
            if code not in relus and not sans_appel(code):
                relus[code] = all(x["ok"] for x in collecter(code))
        resultats, arret = [], ""
        for bail_id, nature, empreinte in demandes:
            b = ligne_bail(bail_id)
            ligne = {"bail": b, "nature": nature, "envoi": None, "etat": "non envoyé", "erreur": ""}
            resultats.append(ligne)
            if arret:
                ligne["erreur"] = arret
                continue
            if relus.get(b["dossier"]) is False:
                ligne["erreur"] = "Relecture de Pennylane impossible pour ce dossier : rien n'a été envoyé."
                continue
            r = executer(bail_id, nature, empreinte, relire=False, lot=lot)
            ligne.update(envoi=r["envoi"], etat=r["etat"] or "non envoyé", erreur=r["erreur"])
            if r["envoi"] is not None and r["etat"] != "créé":     # Pennylane n'a pas confirmé : on n'insiste pas
                arret = f"Lot arrêté : l'envoi n° {r['envoi']} n'a pas été confirmé par Pennylane. Rien d'autre n'a été envoyé."
        for code in relus:                               # l'état local reflète ce qui vient d'être créé
            collecter(code)
        referentiel.tracer(cx, "Créations en lot", f"lot {lot} : {sum(1 for x in resultats if x['etat'] == 'créé')} création(s) "
                                                   f"sur {len(resultats)} demandée(s)")
        cx.commit()
        return page(erreur=arret, resultats=resultats, lot=lot)

    # ------------------------------------------------------------ contrôle Pennylane
    @app.get("/controle", response_class=HTMLResponse)
    def controle(request: Request, dossier: str = "", type: str = "", tout: int = 0):
        """Tout est-il cohérent entre les baux et Pennylane ? Un statut par société, puis les écarts regroupés par nature."""
        an = analyses(dossier or None)
        societes = []
        for a in an:
            ec = ecarts_a_corriger(a["ecarts"])
            societes.append({"a": a, "bloquants": sum(1 for e in ec if e.gravite == "bloquant"),
                             "a_traiter": sum(1 for e in ec if e.gravite == "a_traiter"),
                             "collecte": collectes().get(a["dossier"]["code"]),
                             "raccorde": bool(jetons.source(a["dossier"].get("variable_jeton")))})
        ecarts = [e for a in an for e in a["ecarts"] if (tout or e.gravite != "info") and (not type or e.type == type)]
        ordre_g = {g: i for i, g in enumerate(rp.GRAVITES)}
        groupes: dict[str, list] = {}
        for e in sorted(ecarts, key=lambda e: (ordre_g[e.gravite], e.dossier, e.bail_code or "")):
            groupes.setdefault(e.type, []).append(e)
        rang = lambda t: (t in SUIVI_LOCATAIRE, min(ordre_g[e.gravite] for e in groupes[t]), -len(groupes[t]), TYPES.get(t, t))
        cles = sorted(groupes, key=rang)
        return gabarits.TemplateResponse(request, "controle.html", contexte(
            request, page="controle", societes=societes, dossier=dossier, type=type, tout=tout, noms=noms_societes(),
            concordance=[(t, groupes[t]) for t in cles if t not in SUIVI_LOCATAIRE],
            suivi=[(t, groupes[t]) for t in cles if t in SUIVI_LOCATAIRE],
            convenus=[(a["dossier"], s.bail) for a in an for s in a["situations"] if s.bail.get("convenu")],
            nb_info=sum(1 for a in an for e in a["ecarts"] if e.gravite == "info" and (not type or e.type == type)),
            attendu=round(sum(a["attendu_annuel"] for a in an), 2), facture=round(sum(a["facture_annuel"] for a in an), 2)))

    # ------------------------------------------------------------ états
    def lire_debut(debut: str) -> date:
        """Premier mois de la période des loyers à douze mois : « AAAA-MM », par défaut le mois prochain."""
        defaut = projection.ajouter_mois(date(jour().year, jour().month, 1), 1)
        try:
            d = date.fromisoformat(debut + "-01") if re.fullmatch(r"\d{4}-\d{2}", debut or "") else defaut
        except ValueError:
            d = defaut
        return d if abs((d - jour()).days) <= 3 * 366 else defaut

    def projections(dossier: str, premier: date) -> list[dict]:
        """[{code, nom, siren, lignes, total}] : la projection de chaque bail suivi, société par société."""
        codes = codes_societes(dossier)
        sortie = []
        for a in analyses(dossier or None):
            d = a["dossier"]
            if d["code"] not in codes:
                continue
            lignes = []
            for s in a["situations"]:
                b = s.bail
                revs = revisions(b)[1] if b.get("calcule") and b.get("date_effet") else []
                ecart = round(s.attendu_annuel - s.facture_annuel, 2) if b.get("customer_id") is not None else None
                p = projection.projeter(b, revs, jour(), premier, ecart)
                if p:
                    lignes.append(p)
            if lignes:
                sortie.append({"code": d["code"], "nom": d["nom"], "siren": d.get("siren"), "fictif": d.get("source_referentiel") == FICTIF,
                               "lignes": lignes, "total": projection.totaliser(lignes)})
        return sortie

    @app.get("/etats", response_class=HTMLResponse)
    def etats(request: Request, dossier: str = "", debut: str = "", annee: int | None = None):
        """États du portefeuille. Ceux d'une société sont dans l'onglet « États » de sa fiche."""
        if dossier:
            q = {k: v for k, v in (("debut", debut), ("annee", annee)) if v}
            return RedirectResponse(f"/dossiers/{dossier}/etats" + ("?" + urllib.parse.urlencode(q) if q else ""), status_code=303)
        return page_etats(request, "", debut, annee)

    def page_etats(request: Request, dossier: str, debut: str, annee: int | None, societe: dict | None = None):
        premier = lire_debut(debut)
        annee = annee_valide(annee)
        societes = projections(dossier, premier)
        return gabarits.TemplateResponse(request, "etats.html", contexte(
            request, page="societes", dossier=dossier, noms={c: n for c, n in noms_societes().items() if c in codes_societes()},
            d=societe, onglet="etats",
            societes=societes, ensemble=projection.totaliser([l for s in societes for l in s["lignes"]]),
            premier=premier, fin=projection.fenetre(premier)[1], mois=[projection.libelle_mois(m) for m in projection.mois_de(premier)],
            debut=f"{premier:%Y-%m}", annee=annee, annees=[jour().year + 1, jour().year, jour().year - 1, jour().year - 2],
            HYPOTHESE=projection.HYPOTHESE))

    def perimetre(dossier: str) -> str:
        return dossier_ou_404(dossier)["nom"] if dossier else "Portefeuille"

    def fichier(contenu: bytes, nom: str, xlsx: bool = False) -> Response:
        return Response(contenu, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if xlsx else "application/pdf",
                        headers={"Content-Disposition": f'{"attachment" if xlsx else "inline"}; filename="{nom}"'})

    @app.get("/etats/loyers-12-mois.{format}")
    def etat_loyers_12_mois(format: str, dossier: str = "", debut: str = ""):
        if format not in ("pdf", "xlsx"):
            raise HTTPException(404, "Format inconnu.")
        premier = lire_debut(debut)
        societes = projections(dossier, premier)
        if not societes:
            raise HTTPException(404, "Aucun bail suivi.")
        nom = f"{dossier or 'portefeuille'}_loyers_12_mois_{premier:%Y-%m}.{format}"
        contenu = (projection.xlsx(societes, premier, jour()) if format == "xlsx" else
                   projection.pdf(perimetre(dossier), societes, premier, jour(), fictif=all(s["fictif"] for s in societes)))
        referentiel.tracer(cx, "Loyers à douze mois édités", f"{format.upper()} · à partir de {premier:%m/%Y}", dossier or None)
        cx.commit()
        return fichier(contenu, nom, format == "xlsx")

    @app.get("/etats/situation-loyers.xlsx")
    def etat_situation_xlsx(dossier: str = ""):
        societes = []
        for code in codes_societes(dossier):
            baux = baux_en_cours(code)
            if baux:
                societes.append((dossier_ou_404(code), editions.lignes_situation(baux, jour())))
        if not societes:
            raise HTTPException(404, "Aucun bail suivi.")
        referentiel.tracer(cx, "Situation des loyers éditée", "Excel", dossier or None)
        cx.commit()
        return fichier(editions.situation_xlsx(societes, jour()), f"{dossier or 'portefeuille'}_situation_loyers_{jour():%Y-%m-%d}.xlsx", True)

    @app.get("/etats/etat-reindexations.xlsx")
    def etat_reindexations_xlsx(dossier: str = "", annee: int | None = None):
        annee = annee_valide(annee)
        societes = [(dossier_ou_404(code), baux) for code in codes_societes(dossier) if (baux := baux_de_l_annee(code, annee))]
        if not societes:
            raise HTTPException(404, "Aucun bail calculé par la console pour cette année.")
        referentiel.tracer(cx, "État annuel des révisions édité", f"Excel · année {annee}", dossier or None)
        cx.commit()
        return fichier(editions.etat_annuel_xlsx(societes, annee, jour()), f"{dossier or 'portefeuille'}_reindexations_{annee}.xlsx", True)

    @app.get("/reglages", response_class=HTMLResponse)
    def reglages(request: Request, message: str = ""):
        """Ce qui ne sert pas tous les jours : sociétés, import, indices, comptes."""
        societes = [dict(r) for r in cx.execute(
            "SELECT d.code, d.nom, d.variable_jeton, d.sandbox_confirme, d.source_referentiel, d.archive, d.archive_motif, (SELECT COUNT(*) FROM baux b WHERE b.dossier=d.code AND b.archive IS NULL) AS baux "
            "FROM dossiers d ORDER BY d.nom")]
        for d in societes:
            d["lecture"] = bool(jetons.source(d["variable_jeton"]))
            d["ecriture"] = ecriture.ecriture_activee(d)
        return gabarits.TemplateResponse(request, "reglages.html", contexte(
            request, page="reglages", societes=[d for d in societes if not d["archive"]], message=message,
            archivees=[d for d in societes if d["archive"]]))

    @app.get("/envois", response_class=HTMLResponse)
    def envois(request: Request, lot: str = ""):
        noms = {r["code"]: r["nom"] for r in cx.execute("SELECT code, nom FROM dossiers")}
        return gabarits.TemplateResponse(request, "envois.html", contexte(
            request, page="envois", envois=ecriture.journal(cx, lot=lot), noms=noms, lot=lot,
            baux_presents={r["id"] for r in cx.execute("SELECT id FROM baux")},
            objets={e["id"]: objet_disparu(e) for e in ecriture.journal(cx, lot=lot)
                    if e["etat"] == "créé" and e.get("mode") != "simulation" and not e.get("acquitte")}))

    @app.get("/envois/{envoi_id}", response_class=HTMLResponse)
    def envoi(request: Request, envoi_id: int):
        e = cx.execute("SELECT * FROM envois WHERE id=?", (envoi_id,)).fetchone()
        if e is None:
            raise HTTPException(404, "Envoi inconnu")
        nom = cx.execute("SELECT nom FROM dossiers WHERE code=?", (e["dossier"],)).fetchone()
        try:
            mode = (json.loads(e["corps"] or "{}").get("mode") or {}).get("type") if e["nature"] != "facture" else None
        except ValueError:
            mode = None
        return gabarits.TemplateResponse(request, "envoi.html", contexte(
            request, page="envois", e=dict(e), nom=nom["nom"] if nom else e["dossier"], mode=mode,
            bail_existe=cx.execute("SELECT 1 FROM baux WHERE id=?", (e["bail_id"],)).fetchone() is not None,
            disparu=objet_disparu(e) if e["etat"] == "créé" else None,
            objet=etat_objet(e) if e["etat"] == "créé" and e["mode"] != "simulation" else None))

    def objet_disparu(e) -> bool | None:
        """Ce qu'un envoi « créé » avait créé existe-t-il encore dans Pennylane, d'après la dernière lecture ?

        True : supprimé ou arrêté ; False : toujours là ; None : on ne sait pas, faute d'une lecture de Pennylane faite
        au moins cinq minutes après l'envoi (une création toute récente peut manquer à la liste)."""
        if e["mode"] == "simulation":
            return None
        d = cx.execute("SELECT derniere_synchro FROM dossiers WHERE code=?", (e["dossier"],)).fetchone()
        try:
            recul = datetime.fromisoformat(d["derniere_synchro"]) - datetime.fromisoformat(e["horodatage"])
        except (TypeError, ValueError):
            return None
        if recul < timedelta(minutes=5):
            return None
        if e["nature"] == "facture":
            f = cx.execute("SELECT statut FROM factures WHERE dossier=? AND id=?", (e["dossier"], e["facture_id"])).fetchone()
            return f is None or f["statut"] == "cancelled"
        a = cx.execute("SELECT statut FROM abonnements WHERE dossier=? AND id=?", (e["dossier"], e["subscription_id"])).fetchone()
        return a is None or a["statut"] not in rp.STATUTS_ACTIFS

    def etat_objet(e) -> dict:
        """Pour l'affichage : ce que la dernière lecture de Pennylane dit de l'objet créé par un envoi réel."""
        d = cx.execute("SELECT derniere_synchro FROM dossiers WHERE code=?", (e["dossier"],)).fetchone()
        table, ident = ("factures", e["facture_id"]) if e["nature"] == "facture" else ("abonnements", e["subscription_id"])
        objet = cx.execute(f"SELECT statut FROM {table} WHERE dossier=? AND id=?", (e["dossier"], ident)).fetchone()
        return {"disparu": objet_disparu(e), "statut": objet["statut"] if objet else None, "numero": ident,
                "lecture": d["derniere_synchro"] if d else None}

    @app.post("/envois/{envoi_id}/acquitter")
    async def envoi_acquitter(request: Request, envoi_id: int):
        """Lève le blocage qu'un envoi sans réponse fait peser sur son bail. Réservé à un administrateur, qui atteste
        avoir vérifié dans Pennylane que rien n'a été créé, ou que ce qui l'a été a été traité."""
        e = cx.execute("SELECT * FROM envois WHERE id=?", (envoi_id,)).fetchone()
        if e is None:
            raise HTTPException(404, "Envoi inconnu")
        champs = await formulaire(request)
        levable = e["etat"] in ("en cours", "incertain") or (e["etat"] == "créé" and objet_disparu(e) is True)
        if levable and not e["acquitte"] and champs.get("verifie") == "oui":
            cx.execute("UPDATE envois SET acquitte=? WHERE id=?",
                       (f"{datetime.now().isoformat(timespec='seconds')} · {request.state.utilisateur['identifiant']}", envoi_id))
            referentiel.tracer(cx, "Envoi incertain acquitté", f"envoi n° {envoi_id} · clé {e['cle']}", e["dossier"], e["bail_id"])
            cx.commit()
        retour = champs.get("retour", "")                 # levée depuis la page de création : on y revient
        if re.fullmatch(r"/baux/\d+/(abonnement|rappel)", retour):
            return RedirectResponse(retour, status_code=303)
        return RedirectResponse(f"/envois/{envoi_id}", status_code=303)

    def relever_insee() -> None:
        """Relève les indices INSEE et note l'issue dans la base. Un échec ne bloque rien : les indices connus restent."""
        if releve_insee is None:
            return
        quand = datetime.now().isoformat(timespec="seconds")
        dire = lambda o: f"{o.serie} {o.periode.replace('-', ' ')} : {o.valeur:g}".replace(".", ",")
        try:
            r = referentiel.relever_indices(releve_insee, chemin_indices)
            message = "; ".join([*(f"nouveau, {dire(o)}" for o in r["nouvelles"]), *(f"révisé par l'INSEE, {dire(o)}" for o in r["modifiees"])])
            if message:
                referentiel.tracer(cx, "Indices INSEE relevés", message[:900])
        except Exception as exc:                         # INSEE injoignable, réponse illisible : on le dit, sans rien casser
            message = f"ÉCHEC : {exc}"[:500]
        for cle, valeur in (("insee_releve", quand), ("insee_message", message)):
            cx.execute("INSERT INTO reglages (cle, valeur) VALUES (?, ?) ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur", (cle, valeur))
        cx.commit()

    @app.post("/actions/synchroniser")
    def synchroniser(request: Request):
        collecter()                                      # dossiers réels seulement ; le fictif n'est jamais relu
        relever_insee()
        retour = urllib.parse.urlsplit(request.headers.get("referer") or "").path     # on revient d'où l'on vient
        return RedirectResponse(retour if retour.startswith("/") and not retour.startswith("//") else "/", status_code=303)

    @app.get("/api/synthese")
    def api_synthese():
        an = analyses()
        return JSONResponse({"date": jour().isoformat(), **synthese(an),
                             "dossiers": [{"code": a["dossier"]["code"], "nom": a["dossier"]["nom"],
                                           "baux": a["nb_baux"], "attendu_annuel": a["attendu_annuel"],
                                           "facture_annuel": a["facture_annuel"], "ecarts": a["compte"]} for a in an]})

    @app.get("/api/ecarts")
    def api_ecarts(gravite: str = ""):
        return JSONResponse([e.dict() for a in analyses() for e in a["ecarts"] if not gravite or e.gravite == gravite])

    return app
