"""Dépôt de garantie d'un bail : montant prévu, montant détenu, et ce que chaque révision du loyer y change.

Le bail fixe le dépôt en nombre de mois de loyer hors taxes et hors charges, et dit s'il suit les révisions :
- « non » : montant fixe, jamais réajusté ;
- « hausse » : porté à N mois du nouveau loyer quand le loyer augmente, jamais diminué ;
- « hausse_baisse » : toujours égal à N mois du loyer en vigueur, à la hausse comme à la baisse.

Le montant détenu est celui que le bailleur a réellement reçu, constaté à une date. La console ne crée rien dans
Pennylane pour le dépôt : elle calcule le complément à appeler ou la somme à restituer, et le dit.
Module sans dépendance à la base : des fonctions pures, testables seules.
"""
from __future__ import annotations

from datetime import date

REAJUSTEMENTS = {
    "non": "Montant fixe, jamais réajusté",
    "hausse": "Réajusté à la hausse seulement",
    "hausse_baisse": "Réajusté à chaque révision, à la hausse comme à la baisse",
}
# ce qu'on peut écrire dans un tableur, vers la règle : sans accent ni casse
SAISIES = {"non": "non", "fixe": "non", "montant fixe": "non", "jamais": "non",
           "hausse": "hausse", "hausse seulement": "hausse", "a la hausse": "hausse",
           "hausse et baisse": "hausse_baisse", "hausse_baisse": "hausse_baisse", "oui": "hausse_baisse", "toujours": "hausse_baisse"}
MOIS_MAX = 24                  # au-delà, une faute de frappe plus probable qu'une clause
TOLERANCE = 1.0                # écart d'arrondi en deçà duquel rien n'est à appeler ni à restituer
MOIS_PAR_TERME = {"Mensuelle": 1, "Trimestrielle": 3, "Semestrielle": 6, "Annuelle": 12}


def _d(v) -> date | None:
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def lire_reajustement(texte: str | None) -> str:
    """Règle de réajustement saisie (code, libellé ou mot d'un tableur) vers son code ; vide : « non ». Une saisie
    inconnue est rendue telle quelle, pour que la validation la signale."""
    import unicodedata
    brut = (texte or "").strip()
    if not brut or brut in REAJUSTEMENTS:
        return brut or "non"
    cle = unicodedata.normalize("NFKD", brut).encode("ascii", "ignore").decode("ascii").lower().strip()
    par_libelle = {unicodedata.normalize("NFKD", v).encode("ascii", "ignore").decode("ascii").lower(): k for k, v in REAJUSTEMENTS.items()}
    return SAISIES.get(cle) or par_libelle.get(cle) or brut


def montant(mois: float | None, loyer_annuel: float | None) -> float | None:
    """N mois d'un loyer annuel hors taxes et hors charges, au centime."""
    if mois is None or loyer_annuel is None:
        return None
    return round(float(mois) * float(loyer_annuel) / 12, 2)


def mois_lisible(mois: float | None) -> str:
    if mois is None:
        return "—"
    texte = f"{float(mois):g}".replace(".", ",")
    return f"{texte} mois"


def suit_les_revisions(bail: dict) -> bool:
    return (bail.get("depot_reajustement") or "non") != "non" and bail.get("depot_mois") is not None


def du_apres(bail: dict, loyer_annuel: float | None, deja: float | None) -> float | None:
    """Dépôt dû quand le loyer annuel devient `loyer_annuel`, `deja` étant le dépôt dû (ou détenu) juste avant."""
    if not suit_les_revisions(bail):
        return deja
    cible = montant(bail["depot_mois"], loyer_annuel)
    if cible is None:
        return deja
    if bail.get("depot_reajustement") == "hausse" and deja is not None:
        return max(cible, deja)
    return cible


def situation(bail: dict) -> dict | None:
    """Ce que la fiche du bail affiche du dépôt. None si le bail n'en dit rien.

    `du` : dépôt dû au loyer en vigueur ; `ecart` : dû moins détenu (positif : complément à appeler ; négatif :
    somme à restituer) ; `prochain` : ce que la prochaine révision, si son loyer est connu, y changera."""
    mois, detenu = bail.get("depot_mois"), bail.get("depot_detenu")
    if mois is None and detenu is None:
        return None
    regle = bail.get("depot_reajustement") or "non"
    initial = montant(mois, bail.get("loyer_initial_annuel"))
    en_vigueur = bail.get("loyer_attendu_annuel")
    if suit_les_revisions(bail):
        du = du_apres(bail, en_vigueur, detenu if detenu is not None else None)
    else:
        du = detenu if detenu is not None else initial
    ecart = round(du - detenu, 2) if du is not None and detenu is not None else None
    if ecart is not None and abs(ecart) < TOLERANCE:
        ecart = 0.0
    prochain = None
    if suit_les_revisions(bail) and bail.get("date_prochaine_revision") and bail.get("loyer_prochain_annuel") is not None:
        apres = du_apres(bail, bail["loyer_prochain_annuel"], du)
        if apres is not None and du is not None and abs(apres - du) >= TOLERANCE:
            prochain = {"date": str(bail["date_prochaine_revision"])[:10], "du": apres, "ecart": round(apres - du, 2)}
    pas = MOIS_PAR_TERME.get(bail.get("periodicite") or "Mensuelle", 1)
    return {"mois": mois, "regle": regle, "libelle_regle": REAJUSTEMENTS.get(regle, regle), "initial": initial,
            "du": du, "detenu": detenu, "detenu_le": bail.get("depot_detenu_date"), "ecart": ecart, "prochain": prochain,
            "deux_termes": mois is not None and (bail.get("type_bail") or "Commercial") == "Commercial" and float(mois) > 2 * pas,
            "pas": pas}


def pour_revision(bail: dict, loyer_avant: float | None, loyer_apres: float | None, date_revision: date) -> dict | None:
    """Ce que le courrier d'une révision dit du dépôt : None si le dépôt ne suit pas les révisions, ou ne change pas.

    Le dépôt d'avant est le montant détenu s'il a été constaté au plus tard à la date de la révision, à défaut N mois
    de l'ancien loyer. {"avant", "apres", "ecart" (positif : complément ; négatif : restitution), "mois"}."""
    if not suit_les_revisions(bail) or loyer_apres is None:
        return None
    constate = _d(bail.get("depot_detenu_date"))
    if bail.get("depot_detenu") is not None and (constate is None or constate <= date_revision):
        avant = float(bail["depot_detenu"])
    else:
        avant = montant(bail["depot_mois"], loyer_avant)
    if avant is None:
        return None
    apres = du_apres(bail, loyer_apres, avant)
    ecart = round(apres - avant, 2)
    if abs(ecart) < TOLERANCE:
        return None
    return {"avant": avant, "apres": apres, "ecart": ecart, "mois": bail["depot_mois"]}


def synthese(baux: list[dict]) -> dict:
    """Totaux d'une société, pour sa page : baux avec dépôt, montants détenus et dus, compléments et restitutions."""
    lignes = [(b, situation(b)) for b in baux]
    lignes = [(b, s) for b, s in lignes if s]
    return {"nb": len(lignes),
            "detenu": round(sum(s["detenu"] or 0 for _, s in lignes), 2),
            "du": round(sum(s["du"] or 0 for _, s in lignes), 2),
            "a_appeler": [(b, s["ecart"]) for b, s in lignes if (s["ecart"] or 0) > 0],
            "a_restituer": [(b, -s["ecart"]) for b, s in lignes if (s["ecart"] or 0) < 0],
            "inconnus": [b for b, s in lignes if s["detenu"] is None],
            "reajustes": sum(1 for _, s in lignes if s["regle"] != "non")}
