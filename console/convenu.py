"""Loyer convenu : le loyer de référence est celui réellement facturé, et non celui du bail.

Deux situations : aucun bail écrit, ou un bail qui ne correspond pas (ou plus) à ce qui est facturé. Le cabinet
retient alors un loyer, avec un motif et une date de point annuel. Les paramètres du bail ne sont jamais modifiés :
le loyer convenu les recouvre à la lecture (`appliquer`), et y mettre fin suffit à les retrouver.

Ce n'est pas une mise en sourdine : la facturation reste contrôlée, contre le loyer convenu. Seuls s'éteignent les
constats qui n'ont de sens que par rapport au bail (indexation, révision non répercutée, rappel, bornage).

Chaque retenue est une ligne de `loyers_convenus`, jamais modifiée sauf pour être close : l'historique reste lisible."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime

from indexation_loyer.baux import SANS_INDEXATION

from . import referentiel
from .rapprochement import ECHEANCES_PAR_AN, _d, ajouter_mois, occurrences_par_an

MOTIFS = {"sans_bail": "Pas de bail écrit", "bail_a_jour": "Bail à mettre à jour", "accord": "Accord différent avec le bailleur"}
DELAI_POINT = 45                                         # jours avant la date de revue où « Faire le point » apparaît
MOIS_REVUE = 12                                          # durée par défaut avant le point
MOIS_REVUE_MAX = 36
PERIODICITES = {12: "Mensuelle", 4: "Trimestrielle", 2: "Semestrielle", 1: "Annuelle"}


def ventilation(abonnement: dict | None, bail: dict | None = None) -> dict | None:
    """Ce que facture un abonnement, à l'année : {loyer, charges, autres, periodicite, total}.

    Le partage est celui que la recopie des lignes sait relire : une seule ligne de charges est la provision, la plus
    forte des autres est le loyer, et tout le reste (deuxième ligne de charges, taxe foncière…) va dans « autres »,
    qui sera recopié tel quel. Lignes non lues : la provision du bail, si elle tient dans le total."""
    if not abonnement or not abonnement.get("montant_ht"):
        return None
    par_an = occurrences_par_an(abonnement)
    total = round(abonnement["montant_ht"] * par_an, 2)
    lues = (abonnement.get("parametres") or {}).get("lignes")
    montant = lambda l: round(l["quantite"] * float(l["prix"]), 2)
    if lues:
        est_charge = [any(m in l["label"].lower() for m in ("charge", "provision")) for l in lues]
        charges = [montant(l) for l, c in zip(lues, est_charge) if c]
        reste = [montant(l) for l, c in zip(lues, est_charge) if not c]
        provision = round(charges[0] * par_an, 2) if len(charges) == 1 and reste else 0.0
        loyer = round(max(reste or charges) * par_an, 2)
    else:
        provision = float((bail or {}).get("charges_annuelles") or 0)
        provision = provision if provision < total else 0.0
        loyer = round(total - provision, 2)
    return {"loyer": loyer, "charges": provision, "autres": round(total - loyer - provision, 2), "total": total,
            "periodicite": PERIODICITES.get(round(par_an, 2)) or (bail or {}).get("periodicite") or "Mensuelle"}


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def historique(cx: sqlite3.Connection, bail_id: int) -> list[dict]:
    return [dict(r) for r in cx.execute("SELECT * FROM loyers_convenus WHERE bail_id=? ORDER BY id DESC", (bail_id,))]


def _etat(lignes: list[dict], jour: date) -> dict:
    """{actif, a_venir} parmi les retenues d'un bail non closes à la date `jour`."""
    ouvertes = [l for l in lignes if not l["clos_le"] or str(l["clos_le"])[:10] > jour.isoformat()]
    passees = [l for l in ouvertes if l["depuis"] <= jour.isoformat()]
    futures = [l for l in ouvertes if l["depuis"] > jour.isoformat()]
    return {"actif": max(passees, key=lambda l: (l["depuis"], l["id"]), default=None),
            "a_venir": max(futures, key=lambda l: l["id"], default=None)}


def en_vigueur(cx: sqlite3.Connection, jour: date) -> dict[int, dict]:
    """{bail_id: {actif, a_venir}} pour tous les baux qui ont un loyer convenu à la date `jour`."""
    par_bail: dict[int, list[dict]] = {}
    for r in cx.execute("SELECT * FROM loyers_convenus"):
        par_bail.setdefault(r["bail_id"], []).append(dict(r))
    etats = {b: _etat(l, jour) for b, l in par_bail.items()}
    return {b: e for b, e in etats.items() if e["actif"]}


def du_bail(cx: sqlite3.Connection, bail_id: int, jour: date) -> dict | None:
    etat = _etat(historique(cx, bail_id), jour)
    return etat if etat["actif"] else None


def appliquer(bail: dict, etat: dict | None) -> dict:
    """Recouvre, sur la ligne lue, le loyer du bail par le loyer convenu. À la lecture seulement : la base garde le bail.

    `bail["convenu"]` porte tout ce que l'affichage doit dire, dont l'écart annuel avec le loyer du bail."""
    if not etat:
        return bail
    c, suite = etat["actif"], etat["a_venir"]
    sans_bail = c["motif"] == "sans_bail"
    theorique = None if sans_bail else bail.get("loyer_attendu_annuel")
    bail["convenu"] = {**c, "motif_lisible": MOTIFS.get(c["motif"], c["motif"]), "a_venir": suite,
                       "revue": (suite or c)["revue"], "loyer_bail": theorique, "indice_bail": bail.get("indice"),
                       "ecart_bail": round(theorique - c["loyer"], 2) if theorique is not None else None}
    bail.update(loyer_attendu_annuel=c["loyer"], charges_annuelles=c["charges"], autres_annuels=c["autres"],
                periodicite=c["periodicite"], indice=SANS_INDEXATION, periodicite_revision_ans=1,
                loyer_precedent_annuel=None, date_derniere_revision=None, date_prochaine_revision=None,
                loyer_prochain_annuel=None, date_revision_suivante=None, statut_revision="", trimestre_attendu=None,
                revisions_non_appliquees=0, suivi=None, depot_reajustement="non")
    return bail


def point_a_faire(bail: dict, jour: date) -> date | None:
    """Date du point annuel s'il est dû ou approche ; None sinon."""
    revue = _d((bail.get("convenu") or {}).get("revue"))
    return revue if revue and (revue - jour).days <= DELAI_POINT else None


def total(c: dict) -> float:
    return round(c["loyer"] + c["charges"] + c["autres"], 2)


def revue_suivante(jour: date, revue: date | None = None) -> date:
    """Prochain point : un an après celui qui vient d'être fait, jamais dans le passé."""
    return ajouter_mois(max(revue, jour) if revue else jour, MOIS_REVUE)


# ---------------------------------------------------------------------------
# Écritures : une retenue s'ajoute, la précédente se clôt ; rien ne s'efface
# ---------------------------------------------------------------------------
def retenir(cx: sqlite3.Connection, bail: dict, *, loyer: float, charges: float, autres: float, periodicite: str, motif: str,
            depuis: str, revue: str, jour: date, commentaire: str = "", acte: str = "Loyer convenu retenu") -> int:
    """`bail` : la ligne de la table. Lève ValueError, avec un motif lisible, plutôt que d'enregistrer une saisie douteuse."""
    if motif not in MOTIFS:
        raise ValueError("motif inconnu")
    if periodicite not in ECHEANCES_PAR_AN:
        raise ValueError("périodicité inconnue")
    if loyer <= 0 or charges < 0 or autres < 0:
        raise ValueError("le loyer doit être positif, les charges aussi")
    if not jour.isoformat() < revue <= ajouter_mois(jour, MOIS_REVUE_MAX).isoformat():
        raise ValueError(f"la date du prochain point doit être à venir, dans les {MOIS_REVUE_MAX} mois")
    existant = du_bail(cx, bail["id"], jour)
    if depuis > jour.isoformat() and not existant:
        raise ValueError("un premier loyer convenu prend effet au plus tard aujourd'hui")
    if depuis > jour.isoformat() and depuis > revue:
        raise ValueError("le nouveau loyer doit prendre effet avant le prochain point")
    a_clore = [l["id"] for l in historique(cx, bail["id"]) if not l["clos_le"]
               and (depuis <= jour.isoformat() or l["depuis"] > jour.isoformat())]      # un loyer à venir laisse courir l'actuel
    auteur, quand = referentiel.utilisateur(), datetime.now().isoformat(timespec="seconds")
    cx.executemany("UPDATE loyers_convenus SET clos_le=?, clos_par=? WHERE id=?", [(jour.isoformat(), auteur, i) for i in a_clore])
    cur = cx.execute("""INSERT INTO loyers_convenus (bail_id, loyer, charges, autres, periodicite, motif, commentaire, depuis, revue,
                        auteur, horodatage) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                     (bail["id"], round(loyer, 2), round(charges, 2), round(autres, 2), periodicite, motif, commentaire, depuis, revue, auteur, quand))
    euros = lambda x: f"{x:,.2f} €".replace(",", " ").replace(".", ",")
    referentiel.tracer(cx, acte, f"{MOTIFS[motif]} ; loyer annuel {euros(loyer)} HT, charges {euros(charges)}"
                       + (f", autres lignes {euros(autres)}" if autres else "")
                       + f" ; à compter du {referentiel._aff(depuis)} ; prochain point le {referentiel._aff(revue)}"
                       + (f" ; {commentaire}" if commentaire else ""), bail["dossier"], bail["id"])
    return cur.lastrowid


def terminer(cx: sqlite3.Connection, bail: dict, jour: date, detail: str) -> None:
    """Retour au bail : les retenues ouvertes sont closes, le loyer du bail redevient la référence."""
    cx.execute("UPDATE loyers_convenus SET clos_le=?, clos_par=? WHERE bail_id=? AND clos_le IS NULL",
               (jour.isoformat(), referentiel.utilisateur(), bail["id"]))
    referentiel.tracer(cx, "Retour au loyer du bail", detail, bail["dossier"], bail["id"])
