"""Rapprochement entre le loyer attendu (baux de la console) et la facturation Pennylane.

Fonctions pures sur des dictionnaires : aucune dépendance au web ni au réseau, donc testables.
Chaque écart porte une gravité : « bloquant » (de l'argent n'est pas facturé ou l'est à tort),
« a_traiter » (à régulariser), « info » (à connaître).
"""
from __future__ import annotations

import calendar
import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

from indexation_loyer.baux import SANS_INDEXATION

from . import garantie

ECHEANCES_PAR_AN = {"Mensuelle": 12, "Trimestrielle": 4, "Semestrielle": 2, "Annuelle": 1}
INTERVALLE_MOIS = {"Mensuelle": 1, "Trimestrielle": 3, "Semestrielle": 6, "Annuelle": 12}
UNITE = {"Mensuelle": "mois", "Trimestrielle": "trimestre", "Semestrielle": "semestre", "Annuelle": "an"}
ADJECTIF = {"Mensuelle": "mensuel", "Trimestrielle": "trimestriel", "Semestrielle": "semestriel", "Annuelle": "annuel"}
STATUTS_ACTIFS = ("in_progress", "not_started", "pending")
GRAVITES = ("bloquant", "a_traiter", "info")
LIBELLE_GRAVITE = {"bloquant": "Bloquant", "a_traiter": "À traiter", "info": "Information"}
TOLERANCE_ANNUELLE = 1.0          # euro : absorbe les arrondis d'échéance
DELAI_RENOUVELLEMENT = 45         # jours avant le terme d'un abonnement
DELAI_BROUILLON = 7               # jours au-delà desquels une facture en brouillon est signalée
# la liste des factures clients de Pennylane contient aussi ces documents, qui ne sont pas des factures dues
# taux de TVA admis sur un bail et code Pennylane correspondant (énumération vat_rate de l'API) ;
# 8,5 % : taux normal des départements d'outre-mer
CODES_TVA = {20.0: "FR_200", 10.0: "FR_100", 8.5: "FR_85", 5.5: "FR_55", 2.1: "FR_21", 0.0: "exempt"}
REVISIONS_DANS_LA_MENTION = 4     # au-delà, les révisions les plus anciennes sont résumées en une ligne
JOURS_PAIEMENT = {"upon_receipt": 0, "7_days": 7, "15_days": 15, "30_days": 30, "30_days_end_of_month": 30,
                  "45_days": 45, "45_days_end_of_month": 45, "60_days": 60}
LIBELLE_PAIEMENT = {"offline": "hors prélèvement", "gocardless_direct_debit": "prélèvement GoCardless",
                    "pro_account_sepa_core": "prélèvement SEPA du compte pro Pennylane"}
LIBELLE_CONDITIONS = {"upon_receipt": "à réception", "7_days": "7 jours", "15_days": "15 jours", "30_days": "30 jours",
                      "30_days_end_of_month": "30 jours fin de mois", "45_days": "45 jours",
                      "45_days_end_of_month": "45 jours fin de mois", "60_days": "60 jours"}
STATUTS_HORS_FACTURE = ("cancelled", "credit_note", "proforma", "shipping_order", "purchasing_order",
                        "estimate_pending", "estimate_accepted", "estimate_invoiced", "estimate_denied")


@dataclass
class Ecart:
    type: str
    gravite: str
    dossier: str
    titre: str
    detail: str = ""
    action: str = ""
    montant: float = 0.0            # enjeu en euros (annualisé pour un écart de loyer)
    bail_id: int | None = None
    bail_code: str = ""
    locataire: str = ""
    customer_id: int | None = None  # client Pennylane en cause, pour un abonnement sans bail
    abonnement_id: int | None = None

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class SituationBail:
    bail: dict
    courant: dict | None = None             # abonnement en cours
    suivant: dict | None = None             # abonnement déjà créé pour la période suivante
    dernier_termine: dict | None = None
    attendu_annuel: float = 0.0             # loyer + charges, HT
    facture_annuel: float = 0.0             # abonnement en cours, annualisé
    factures: list[dict] = field(default_factory=list)
    ecarts: list[Ecart] = field(default_factory=list)
    proposition: dict | None = None
    rappel: dict | None = None              # loyer dû et non facturé depuis la dernière révision
    rappel_facture: dict | None = None      # facture de rappel de cette révision déjà présente dans Pennylane

    @property
    def gravite(self) -> str:
        for g in GRAVITES:
            if any(e.gravite == g for e in self.ecarts):
                return g
        return "ok"


def _d(v) -> date | None:
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _fr(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


def _eur(x: float) -> str:
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",")


def occurrences_par_an(abo: dict) -> float:
    intervalle = max(int(abo.get("intervalle") or 1), 1)
    return (1 if abo.get("type_regle") == "yearly" else 52 if abo.get("type_regle") == "weekly" else 12) / intervalle


def ajouter_mois(d: date, n: int) -> date:
    m = d.month - 1 + n
    annee, mois = d.year + m // 12, m % 12 + 1
    jour = min(d.day, [31, 29 if annee % 4 == 0 and (annee % 100 != 0 or annee % 400 == 0) else 28,
                       31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mois - 1])
    return date(annee, mois, jour)


# ---------------------------------------------------------------------------
# Rattachement des abonnements aux baux
# ---------------------------------------------------------------------------
def rattacher(baux: list[dict], abonnements: list[dict], crees: dict | None = None) -> tuple[dict[int, list[dict]], list[dict]]:
    """Retourne ({id du bail: abonnements}, abonnements orphelins) pour UN dossier.

    Ordre : abonnement créé par la console pour ce bail (`crees`, tiré du journal des envois), identifiant
    d'abonnement inscrit sur le bail, puis client Pennylane ; si un même client porte plusieurs baux,
    l'abonnement va au bail dont le loyer par échéance est le plus proche."""
    par_bail: dict[int, list[dict]] = {b["id"]: [] for b in baux}
    restants = []
    explicites = {k: v for k, v in (crees or {}).items() if v in par_bail}
    explicites.update({b["subscription_id"]: b["id"] for b in baux if b.get("subscription_id")})
    for a in abonnements:
        if a["id"] in explicites:
            par_bail[explicites[a["id"]]].append(a)
        else:
            restants.append(a)
    par_client: dict[int, list[dict]] = {}
    for b in baux:
        if b.get("customer_id") is not None:
            par_client.setdefault(b["customer_id"], []).append(b)
    orphelins = []
    for a in restants:
        candidats = par_client.get(a.get("customer_id"), [])
        if not candidats:
            orphelins.append(a)
            continue
        cible = min(candidats, key=lambda b: abs(_attendu_echeance(b) - (a.get("montant_ht") or 0)))
        par_bail[cible["id"]].append(a)
    return par_bail, orphelins


def _attendu_annuel(b: dict) -> float:
    return round((b.get("loyer_attendu_annuel") or 0) + (b.get("charges_annuelles") or 0) + (b.get("autres_annuels") or 0), 2)


def _attendu_echeance(b: dict) -> float:
    return round(_attendu_annuel(b) / ECHEANCES_PAR_AN.get(b.get("periodicite"), 12), 2)


# ---------------------------------------------------------------------------
# Analyse d'un bail
# ---------------------------------------------------------------------------
def analyser_bail(bail: dict, abonnements: list[dict], factures: list[dict], aujourdhui: date,
                  reglages: dict | None = None) -> SituationBail:
    s = SituationBail(bail=bail, attendu_annuel=_attendu_annuel(bail), factures=factures)
    e = lambda type_, gravite, titre, **kw: s.ecarts.append(Ecart(
        type=type_, gravite=gravite, dossier=bail["dossier"], titre=titre, bail_id=bail["id"],
        bail_code=bail["code"], locataire=bail.get("locataire", ""), **kw))

    actifs = sorted((a for a in abonnements if a.get("statut") in STATUTS_ACTIFS), key=lambda a: a.get("debut") or "")
    en_cours = [a for a in actifs if (_d(a.get("debut")) or aujourdhui) <= aujourdhui]
    a_venir = [a for a in actifs if (_d(a.get("debut")) or aujourdhui) > aujourdhui]
    termines = sorted((a for a in abonnements if a.get("statut") in ("finished", "stopped")), key=lambda a: a.get("fin") or "")
    brouillons = [a for a in abonnements if a.get("statut") == "draft"]
    s.courant = en_cours[-1] if en_cours else None
    s.suivant = a_venir[0] if a_venir else None
    s.dernier_termine = termines[-1] if termines else None
    prochaine = _d(bail.get("date_prochaine_revision"))
    derniere = _d(bail.get("date_derniere_revision"))
    convenu = bail.get("convenu")                        # loyer retenu à la place de celui du bail (console/convenu.py)
    suite = (convenu or {}).get("a_venir")               # nouveau loyer convenu, à une date à venir : il se borne comme une révision
    total_suite = round(suite["loyer"] + suite["charges"] + suite["autres"], 2) if suite else None
    if suite and abs(total_suite - s.attendu_annuel) > TOLERANCE_ANNUELLE:
        prochaine = _d(suite["depuis"])
    evenement = "nouveau loyer" if suite else "réindexation"
    n = ECHEANCES_PAR_AN.get(bail.get("periodicite"), 12)

    sortie = _d(bail.get("date_sortie"))
    sorti = sortie is not None and sortie <= aujourdhui
    for a in actifs:                                     # abonnement rattaché au bail mais facturé à un autre client
        if bail.get("customer_id") is not None and a.get("customer_id") is not None and a["customer_id"] != bail["customer_id"]:
            e("CLIENT", "bloquant", f"Abonnement n° {a['id']} facturé à un autre client que celui du bail",
              detail=f"Client de l'abonnement : n° {a['customer_id']} ; client du bail : n° {bail['customer_id']}.",
              action="Vérifier le client du bail ou celui de l'abonnement",
              montant=round((a.get("montant_ht") or 0) * occurrences_par_an(a), 2))
    if sorti:
        for a in actifs:
            fin_a = _d(a.get("fin"))
            if fin_a is None or fin_a > sortie:
                e("APRES_SORTIE", "bloquant", f"Abonnement n° {a['id']} actif après la sortie du locataire le {_fr(sortie)}",
                  detail="Abonnement " + ("sans terme" if fin_a is None else f"jusqu'au {_fr(fin_a)}") + " : il facturerait un locataire parti.",
                  action="Arrêter l'abonnement dans Pennylane", montant=round((a.get("montant_ht") or 0) * occurrences_par_an(a), 2))

    if len(en_cours) > 1:
        e("DOUBLON", "bloquant", "Plusieurs abonnements en cours pour ce bail",
          detail="Abonnements " + ", ".join(f"n° {a['id']} ({_eur(a['montant_ht'])})" for a in en_cours),
          action="Arrêter l'abonnement en trop dans Pennylane",
          montant=sum(a["montant_ht"] * occurrences_par_an(a) for a in en_cours[:-1]))

    if s.courant is None and sorti:
        pass                                             # locataire parti : plus rien à facturer
    elif s.courant is None:
        if s.suivant is not None:
            e("DEMARRAGE", "info", f"Abonnement n° {s.suivant['id']} programmé au {_fr(_d(s.suivant.get('debut')))}")
        elif s.dernier_termine is not None:
            e("TERME_ECHU", "bloquant",
              f"Abonnement arrivé à terme le {_fr(_d(s.dernier_termine.get('fin')))}, aucun abonnement en cours",
              detail="Le loyer n'est plus facturé depuis cette date.",
              action="Créer l'abonnement de la nouvelle période au loyer révisé", montant=s.attendu_annuel)
        elif brouillons:
            e("ABONNEMENT_BROUILLON", "a_traiter", f"Abonnement n° {brouillons[0]['id']} resté en brouillon",
              action="Activer l'abonnement dans Pennylane", montant=s.attendu_annuel)
        else:
            e("SANS_ABONNEMENT", "bloquant", "Aucun abonnement Pennylane pour ce bail",
              action="Créer l'abonnement", montant=s.attendu_annuel)
    else:
        c = s.courant
        debut, fin = _d(c.get("debut")), _d(c.get("fin"))
        s.facture_annuel = round(c["montant_ht"] * occurrences_par_an(c), 2)
        ecart = round(s.attendu_annuel - s.facture_annuel, 2)
        if abs(occurrences_par_an(c) - n) > 0.01:
            e("PERIODICITE", "a_traiter", "Périodicité de l'abonnement différente de celle du bail",
              detail=f"Bail : {bail.get('periodicite', '').lower()} ; abonnement : {occurrences_par_an(c):g} échéance(s) par an.")
        if abs(ecart) > TOLERANCE_ANNUELLE:
            sens = "sous-facturation" if ecart > 0 else "sur-facturation"
            ancien = bail.get("loyer_precedent_annuel")     # l'abonnement facture-t-il encore le loyer d'avant révision ?
            a_l_ancien_loyer = ancien is not None and abs(
                ancien + (bail.get("charges_annuelles") or 0) - s.facture_annuel) <= TOLERANCE_ANNUELLE
            if derniere and debut and derniere > debut or (bail.get("revisions_non_appliquees") or 0) > 0 or (
                    derniere and a_l_ancien_loyer):
                s.rappel = calculer_rappel(bail, c, derniere, aujourdhui)
                if s.rappel:                             # le rappel de cette révision est-il déjà dans Pennylane ?
                    s.rappel_facture = next((f for f in factures if f.get("statut") != "cancelled"
                                             and f.get("reference") == reference_rappel(bail, derniere)), None)
                deja_rappele = s.rappel_facture is not None
                e("REVISION_NON_REPERCUTEE", "bloquant",
                  f"Révision du {_fr(derniere)} non répercutée dans l'abonnement",
                  detail=f"Attendu {_eur(_attendu_echeance(bail))} par échéance, facturé {_eur(c['montant_ht'])} : "
                         f"{sens} de {_eur(abs(ecart))} par an."
                         + (f" Rappel déjà créé : facture du {_fr(_d(s.rappel_facture.get('date')))}, "
                            + ("en brouillon, à valider dans Pennylane." if s.rappel_facture.get("statut") == "draft" else "validée.")
                            if deja_rappele else
                            f" Rappel à facturer : {_eur(s.rappel['montant'])} HT pour {s.rappel['echeances']} échéance(s)."
                            if s.rappel and s.rappel["echeances"] else ""),
                  action="Clore l'abonnement en cours et créer celui de la période au loyer révisé", montant=ecart)
            else:
                e("MONTANT", "a_traiter", "Montant de l'abonnement différent du loyer " + ("convenu" if convenu else "attendu"),
                  detail=f"Attendu {_eur(_attendu_echeance(bail))} par échéance, facturé {_eur(c['montant_ht'])} : "
                         f"{sens} de {_eur(abs(ecart))} par an.",
                  action=("Arrêter l'abonnement dans Pennylane puis actualiser, la console proposera celui au loyer convenu" if convenu else
                          "Vérifier les paramètres du bail ou corriger l'abonnement"), montant=ecart)
        deja = any(x.type == "REVISION_NON_REPERCUTEE" for x in s.ecarts)     # l'action couvre déjà le bornage
        if prochaine and (fin is None or fin >= prochaine) and not deja:
            dec = decalage(c, prochaine)
            if fin is None:
                e("NON_BORNE", "a_traiter", f"Abonnement sans terme : il dépassera la date de {evenement}",
                  detail=f"{evenement.capitalize()} le {_fr(prochaine)} ; l'abonnement n'a pas de terme : l'ancien loyer continuerait d'être "
                         "facturé après la révision."
                         + (f" Sa dernière échéance devrait être celle du {_fr(dec['derniere_avant'])}." if dec["derniere_avant"] else ""),
                  action="Borner l'abonnement dans Pennylane, ou le remplacer à la date anniversaire")
            else:
                e("NON_BORNE", "a_traiter", f"Abonnement qui dépasse la date de {evenement} de {dec['nombre']} échéance(s)",
                  detail=f"{evenement.capitalize()} le {_fr(prochaine)} ; l'abonnement court jusqu'au {_fr(fin)} : "
                         + (f"l'échéance du {_fr(dec['apres'][0])} serait facturée" if dec["nombre"] == 1 else
                            f"les échéances du {_fr(dec['apres'][0])} au {_fr(dec['apres'][-1])} seraient facturées")
                         + " à l'ancien loyer."
                         + (f" Sa dernière échéance devrait être celle du {_fr(dec['derniere_avant'])}." if dec["derniere_avant"] else ""),
                  action="Raccourcir l'abonnement dans Pennylane, puis actualiser")
        elif fin and s.suivant is None and (
                echeance_suivante(c) - aujourdhui <= timedelta(days=DELAI_RENOUVELLEMENT)
                # loyer révisé déjà connu, et la période suivante est bien celle de la révision : elle se prépare dès la
                # publication de l'indice, quelle que soit l'échéance
                or (bail.get("loyer_prochain_annuel") is not None and prochaine is not None and echeance_suivante(c) >= prochaine)):
            e("RENOUVELLEMENT", "a_traiter",
              f"Abonnement en cours jusqu'au {_fr(fin)} : préparer la période du {_fr(echeance_suivante(c))}",
              detail=("Loyer révisé connu : " + _eur(bail["loyer_prochain_annuel"]) + " par an."
                      if bail.get("loyer_prochain_annuel") is not None else
                      "Loyer convenu, sans réindexation." if convenu else
                      "Loyer fixe, sans réindexation." if bail.get("indice") == SANS_INDEXATION else
                      "Loyer révisé non encore connu : l'indice de la révision n'est pas publié."),
              action="Créer l'abonnement suivant" + ("" if convenu or bail.get("indice") == SANS_INDEXATION else " au loyer révisé"),
              montant=s.attendu_annuel)
        if s.suivant is not None:                       # enchaînement avec l'abonnement de la période suivante
            suiv_debut, attendu_debut = _d(s.suivant.get("debut")), echeance_suivante(c)
            if suiv_debut and (fin is None or suiv_debut <= fin):
                e("CONTINUITE", "bloquant", f"L'abonnement n° {s.suivant['id']} chevauche l'abonnement en cours",
                  detail=f"Il commence le {_fr(suiv_debut)} ; l'abonnement n° {c['id']} "
                         + ("n'a pas de terme" if fin is None else f"court jusqu'au {_fr(fin)}") + " : deux loyers seraient facturés.",
                  action="Borner l'abonnement en cours dans Pennylane", montant=s.attendu_annuel)
            elif suiv_debut and attendu_debut and suiv_debut > attendu_debut:
                e("CONTINUITE", "bloquant", f"Échéance(s) non facturée(s) entre les deux abonnements",
                  detail=f"Dernière échéance de l'abonnement n° {c['id']} le {_fr(fin)}, première du n° {s.suivant['id']} "
                         f"le {_fr(suiv_debut)} : l'échéance du {_fr(attendu_debut)} n'est couverte par aucun abonnement.",
                  action="Facturer l'échéance manquante, ou corriger la date de début dans Pennylane", montant=s.facture_annuel / n)
            revise = prochaine is not None and suiv_debut is not None and suiv_debut >= prochaine
            cible = ((bail.get("loyer_prochain_annuel") + (bail.get("charges_annuelles") or 0)) if revise and bail.get("loyer_prochain_annuel") is not None
                     else None if revise and not suite else s.attendu_annuel)
            if suite and suiv_debut and suiv_debut >= _d(suite["depuis"]):
                cible = total_suite
            facture_suivant = round((s.suivant.get("montant_ht") or 0) * occurrences_par_an(s.suivant), 2)
            if cible is not None and abs(cible - facture_suivant) > TOLERANCE_ANNUELLE:
                e("MONTANT_SUIVANT", "bloquant", f"L'abonnement n° {s.suivant['id']} ne facture pas le loyer "
                  + ("révisé" if revise else "en vigueur"),
                  detail=f"Attendu {_eur(cible / n)} par échéance, programmé {_eur(s.suivant.get('montant_ht') or 0)}.",
                  action="Corriger le montant de l'abonnement suivant dans Pennylane", montant=round(cible - facture_suivant, 2))
        lues = (c.get("parametres") or {}).get("lignes")
        attendue = CODES_TVA.get(float(bail["tva_pct"])) if bail.get("tva_pct") is not None else None
        if lues and attendue and any(l.get("tva") and l["tva"] != attendue for l in lues):
            e("TVA", "a_traiter", "Taux de TVA de l'abonnement différent de celui du bail",
              detail="Abonnement : " + ", ".join(sorted({l["tva"] for l in lues if l.get("tva")})) + f" ; bail : {attendue}.",
              action="Corriger le taux sur le bail ou sur l'abonnement")
        if c.get("mode") in ("finalized", "email"):
            e("MODE", "info", "Factures de l'abonnement émises sans relecture",
              detail="Mode « " + ("finalisées et envoyées par courriel" if c["mode"] == "email" else "finalisées") + " » : "
                     "elles ne passent pas en brouillon avant l'envoi.")
        precedente = _d(c.get("occurrence_precedente"))
        if precedente and not any((_d(f.get("date")) or date.min) >= precedente and f.get("statut") not in STATUTS_HORS_FACTURE
                                  for f in factures):
            e("ECHEANCE_MANQUANTE", "bloquant", f"Échéance du {_fr(precedente)} non facturée",
              detail="L'abonnement a une occurrence passée sans facture correspondante.",
              action="Contrôler la génération de la facture dans Pennylane", montant=c["montant_ht"])

    statut = bail.get("statut_revision") or ""
    if statut.startswith("⚠"):
        e("INDICE_ATTENDU", "info", "Révision échue, indice non encore publié",
          detail="Le loyer en vigueur reste provisoire ; un rappel sera dû à la publication.")
    elif statut.startswith("❄"):
        e("GEL", "info", "Dernière révision gelée par décision du bailleur")
    fin_bail = _d(bail.get("date_fin"))
    if fin_bail and fin_bail <= aujourdhui + timedelta(days=180):
        e("FIN_BAIL", "info", f"Terme contractuel du bail le {_fr(fin_bail)}",
          detail="Renouvellement, congé ou tacite prolongation à instruire.")

    for f in factures:
        d_f = _d(f.get("date"))                          # le règlement des factures n'est pas suivi : il relève du recouvrement
        if f.get("statut") == "draft" and d_f and aujourdhui - d_f > timedelta(days=DELAI_BROUILLON):
            e("FACTURE_BROUILLON", "a_traiter", f"Facture du {_fr(d_f)} restée en brouillon",
              detail=f"{_eur(f['montant_ht'])} HT, en attente de validation depuis {(aujourdhui - d_f).days} jours.",
              action="Valider la facture dans Pennylane", montant=f["montant_ht"])

    if convenu and not sorti:
        ecart_bail = convenu["ecart_bail"]
        e("LOYER_CONVENU", "info", f"Loyer convenu, hors bail : {convenu['motif_lisible'].lower()}",
          detail=f"Loyer retenu : {_eur(convenu['loyer'])} par an"
                 + (f" ; loyer du bail : {_eur(convenu['loyer_bail'])}, soit {_eur(abs(ecart_bail))} "
                    + ("non facturés" if ecart_bail > 0 else "facturés en plus") + " par an" if ecart_bail and abs(ecart_bail) > TOLERANCE_ANNUELLE else "")
                 + f". Prochain point le {_fr(_d(convenu['revue']))}.", montant=ecart_bail or 0.0)
        revue = _d(convenu["revue"])
        if (revue - aujourdhui).days <= DELAI_RENOUVELLEMENT:
            e("POINT_ANNUEL", "a_traiter", f"Point annuel sur le loyer convenu, à faire pour le {_fr(revue)}",
              detail=f"Loyer convenu de {_eur(convenu['loyer'])} par an, motif : {convenu['motif_lisible'].lower()}.",
              action="Reconduire, fixer un nouveau montant ou revenir au bail, depuis la fiche")

    depot = garantie.situation(bail)                      # dépôt de garantie : à compléter, à restituer, à constater
    if depot and not sorti:
        if (depot["ecart"] or 0) > 0:
            e("DEPOT", "a_traiter", f"Complément de dépôt de garantie à appeler : {_eur(depot['ecart'])}",
              detail=f"Dépôt de {garantie.mois_lisible(depot['mois'])} de loyer, réajusté avec le loyer : {_eur(depot['du'])} dû "
                     f"au loyer en vigueur, {_eur(depot['detenu'])} détenu" + (f" au {_fr(_d(depot['detenu_le']))}" if depot["detenu_le"] else "") + ".",
              action="Appeler le complément auprès du locataire, puis constater son versement sur le bail", montant=depot["ecart"])
        elif (depot["ecart"] or 0) < 0:
            e("DEPOT", "a_traiter", f"Dépôt de garantie à restituer en partie : {_eur(-depot['ecart'])}",
              detail=f"Le bail réajuste le dépôt à la baisse : {_eur(depot['du'])} dû au loyer en vigueur, {_eur(depot['detenu'])} détenu.",
              action="Restituer ou imputer la différence, puis la constater sur le bail", montant=-depot["ecart"])
        elif depot["detenu"] is None and depot["regle"] != "non":
            e("DEPOT", "info", "Montant du dépôt de garantie détenu non renseigné",
              detail="Sans lui, la console ne peut pas dire quel complément appeler à la prochaine révision.",
              action="Saisir le montant détenu sur le bail")

    if any(x.type in ("TERME_ECHU", "SANS_ABONNEMENT", "RENOUVELLEMENT", "REVISION_NON_REPERCUTEE") for x in s.ecarts):
        s.proposition = proposer_abonnement(bail, s.courant, aujourdhui, reglages, s.courant or s.dernier_termine)
    return s


def decalage(abo: dict, revision: date) -> dict:
    """Échéances d'un abonnement tombant à la date de réindexation ou après, jusqu'à son terme (sans terme : aucune
    listée), et dernière échéance qui précède la réindexation : celle où l'abonnement aurait dû s'arrêter."""
    debut, fin = _d(abo.get("debut")), _d(abo.get("fin"))
    apres, derniere_avant = [], None
    if debut:
        pas, d = _pas_mois(abo), debut
        while d <= (fin or revision):
            if d < revision:
                derniere_avant = d
            elif fin is not None:
                apres.append(d)
            d = ajouter_mois(d, pas)
    return {"apres": apres, "nombre": len(apres), "derniere_avant": derniere_avant}


def echeance_suivante(abo: dict) -> date | None:
    """Première échéance qui suivrait le terme de l'abonnement : la date où commence l'abonnement de la période suivante.

    Le terme lu dans Pennylane est tantôt la dernière échéance (01/12), tantôt une date de fin postérieure (31/12).
    On repart donc du début et de la périodicité, pas du terme : un abonnement facturé le 1er et clos le 31/12 se
    poursuit le 01/01, pas le 31/01. None pour un abonnement sans terme."""
    debut, fin = _d(abo.get("debut")), _d(abo.get("fin"))
    if fin is None:
        return None
    pas = _pas_mois(abo)
    if debut is None or debut > fin:
        return ajouter_mois(fin, pas)
    k, d = 0, debut
    while d <= fin:
        k += 1
        d = ajouter_mois(debut, k * pas)                 # depuis le début : le jour de facturation ne dérive pas
    return d


def _pas_mois(abo: dict) -> int:
    intervalle = max(int(abo.get("intervalle") or 1), 1)
    return 12 * intervalle if abo.get("type_regle") == "yearly" else intervalle


def calculer_rappel(bail: dict, courant: dict, derniere: date | None, aujourdhui: date) -> dict | None:
    """Loyer dû depuis la dernière révision et facturé à l'ancien prix : nombre d'occurrences
    de l'abonnement entre la date de révision et aujourd'hui, fois l'écart par échéance."""
    debut = _d(courant.get("debut"))
    if not derniere or not debut:
        return None
    pas, d, echeances = _pas_mois(courant), debut, 0
    while d <= aujourdhui:
        if d >= derniere:
            echeances += 1
        d = ajouter_mois(d, pas)
    ecart = round(_attendu_echeance(bail) - (courant.get("montant_ht") or 0), 2)
    return {"echeances": echeances, "ecart_par_echeance": ecart, "montant": round(echeances * ecart, 2),
            "depuis": derniere.isoformat()}


def ventiler(abo: dict) -> dict | None:
    """Loyer, provision sur charges et autres lignes d'un abonnement lu dans Pennylane, par occurrence.

    Une ligne dont le libellé parle de charges ou de provision est une ligne de charges ; une ligne qui parle de
    loyer est une ligne de loyer ; à défaut de libellé « loyer », la plus forte des autres l'est. None si les
    lignes n'ont pas été lues."""
    lues = (abo.get("parametres") or {}).get("lignes")
    if not lues:
        return None
    montant = lambda l: round(l["quantite"] * float(l["prix"]), 2)
    est_charge = lambda l: any(m in l["label"].lower() for m in ("charge", "provision"))
    charges = [l for l in lues if est_charge(l)]
    reste = [l for l in lues if not est_charge(l)]
    loyers = [l for l in reste if "loyer" in l["label"].lower()] or ([max(reste, key=montant)] if reste else [])
    autres = [l for l in reste if l not in loyers]
    codes = {l["tva"] for l in loyers if l.get("tva")}
    taux = {v: k for k, v in CODES_TVA.items()}
    return {"loyer": round(sum(map(montant, loyers)), 2), "charges": round(sum(map(montant, charges)), 2),
            "autres": [(l["label"], montant(l)) for l in autres],
            "tva_pct": taux.get(codes.pop()) if len(codes) == 1 else None,
            "detail": [(l["label"], montant(l), "loyer" if l in loyers else "charges" if l in charges else "autre") for l in lues],
            "produits": {"loyer": [(l.get("produit"), l["label"]) for l in loyers],
                         "charges": [(l.get("produit"), l["label"]) for l in charges]}}


def controler_produits(dossier: dict, situations: list) -> dict:
    """Produits Pennylane portés par les lignes de loyer et de charges des abonnements en cours d'une société.

    Ajoute aux baux concernés un écart « PRODUIT » : ligne sans produit, loyer et charges sur le même produit, ou
    produit différent de celui que porte la majorité des baux de la société. Retourne la synthèse de la société :
    {"loyer": [{id, libelle, baux}], "charges": [...], "sans": lignes sans produit, "non_lus": abonnements dont les
    lignes n'ont pas été lues}. La console ne lit pas le catalogue des produits : elle ne connaît que leur numéro."""
    usage = {"loyer": {}, "charges": {}}
    libelles: dict = {}
    lus, non_lus, sans = [], 0, 0
    for s in situations:
        if not s.courant:
            continue
        v = ventiler(s.courant)
        if v is None:
            non_lus += 1
            continue
        lus.append((s, v["produits"]))
        for nature in usage:
            for pid in {p for p, _ in v["produits"][nature]}:
                usage[nature][pid] = usage[nature].get(pid, 0) + 1
            for pid, libelle in v["produits"][nature]:
                libelles.setdefault(pid, libelle)
    majoritaire = {n: max((p for p in d if p is not None), key=lambda p: d[p], default=None) for n, d in usage.items()}
    for s, par_nature in lus:
        b = s.bail
        e = lambda gravite, titre, detail, action: s.ecarts.append(Ecart(
            type="PRODUIT", gravite=gravite, dossier=dossier["code"], titre=titre, detail=detail, action=action,
            bail_id=b["id"], bail_code=b.get("code", ""), locataire=b.get("locataire", ""), abonnement_id=s.courant["id"]))
        for nature in ("loyer", "charges"):
            ids = [p for p, _ in par_nature[nature]]
            if None in ids:
                sans += ids.count(None)
                e("a_traiter", f"Ligne de {nature} sans produit Pennylane",
                  f"L'abonnement n° {s.courant['id']} facture « {next(l for p, l in par_nature[nature] if p is None)} » sur une ligne libre, "
                  "sans produit : elle échappe au paramétrage comptable du produit.", "Rattacher la ligne à son produit dans Pennylane")
            autre = next((p for p in ids if p is not None and majoritaire[nature] not in (None, p)), None)
            if autre is not None and usage[nature][majoritaire[nature]] > usage[nature][autre]:
                e("info", f"Produit de la ligne de {nature} différent de celui des autres baux",
                  f"Produit n° {autre}, contre n° {majoritaire[nature]} pour {usage[nature][majoritaire[nature]]} bail/baux de la société.",
                  "Vérifier le produit de la ligne dans Pennylane")
        communs = {p for p, _ in par_nature["loyer"]} & {p for p, _ in par_nature["charges"]} - {None}
        if communs:
            e("a_traiter", "Loyer et charges facturés sur le même produit",
              f"L'abonnement n° {s.courant['id']} porte le produit n° {sorted(communs)[0]} sur sa ligne de loyer et sur sa ligne de charges.",
              "Rattacher la provision sur charges à son propre produit dans Pennylane")
    synthese = {n: [{"id": p, "libelle": libelles.get(p, ""), "baux": k} for p, k in sorted(d.items(), key=lambda x: -x[1]) if p is not None]
                for n, d in usage.items()}
    return {**synthese, "sans": sans, "non_lus": non_lus, "lus": len(lus)}


# ---------------------------------------------------------------------------
# Coordonnées bancaires : l'IBAN n'est pas un champ de l'abonnement, il ne peut être que dans ses textes
# ---------------------------------------------------------------------------
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ \u00a0\u202f.-]?[A-Z0-9]){10,30}")
_BIC = re.compile(r"\b(BIC|SWIFT)\b", re.I)
# longueur de l'IBAN par pays, pour ne pas prendre pour un IBAN un numéro suivi d'un mot ; autre pays : la suite entière
LONGUEUR_IBAN = {"FR": 27, "MC": 27, "BE": 16, "DE": 22, "ES": 24, "IT": 27, "LU": 20, "NL": 18, "PT": 25, "CH": 21,
                 "GB": 22, "IE": 22, "AT": 20}


def ibans(texte: str | None) -> list[str]:
    """IBAN lus dans un texte, sans espaces, dans l'ordre, sans doublon. Il faut la longueur du pays et une clé
    de contrôle juste (modulo 97) : un numéro de TVA ou de contrat n'est pas pris pour un IBAN."""
    trouves: list[str] = []
    for m in _IBAN.finditer(texte or ""):
        brut = re.sub(r"[^A-Z0-9]", "", m.group(0))
        c = brut[:LONGUEUR_IBAN.get(brut[:2], len(brut))]
        if len(c) == LONGUEUR_IBAN.get(c[:2], len(c)) and int("".join(str(int(x, 36)) for x in c[4:] + c[:4])) % 97 == 1 \
                and c not in trouves:
            trouves.append(c)
    return trouves


def iban_lisible(iban: str) -> str:
    return " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))


def textes_parametres(p: dict | None) -> list[tuple[str, str]]:
    """(emplacement, texte) de tout ce qu'un abonnement lu dans Pennylane porte de texte libre."""
    p = p or {}
    t = [("mention spéciale", p.get("mention")), ("texte libre", p.get("texte_libre")), ("description", p.get("description")),
         ("objet", p.get("objet"))]
    for l in p.get("lignes") or []:
        t += [(f"ligne « {l.get('label', '')} »", l.get("label")), (f"ligne « {l.get('label', '')} »", l.get("description"))]
    for x in p.get("sections") or []:
        t += [("titre de section", x.get("title")), ("description de section", x.get("description"))]
    return [(ou, v) for ou, v in t if v]


def textes_corps(corps: dict) -> list[str]:
    """Tous les textes d'un corps de création, abonnement ou facture."""
    d = corps.get("customer_invoice_data") or corps
    t = [d.get("special_mention"), d.get("pdf_invoice_free_text"), d.get("pdf_description"), d.get("pdf_invoice_subject")]
    for l in d.get("invoice_lines") or []:
        t += [l.get("label"), l.get("description")]
    for x in d.get("invoice_line_sections") or []:
        t += [x.get("title"), x.get("description")]
    return [v for v in t if v]


def lignes_bancaires(ancienne: str | None, nouvelle: str) -> list[str]:
    """Lignes de l'ancienne mention qui portent un IBAN absent de la nouvelle, et les lignes « BIC » qui les
    accompagnent : la console les reporte telles quelles quand elle remplace la mention par le suivi des révisions."""
    deja = set(ibans(nouvelle))
    lignes = [l.strip() for l in (ancienne or "").splitlines() if l.strip()]
    if not any(set(ibans(l)) - deja for l in lignes):
        return []
    return [l for l in lignes if (set(ibans(l)) - deja) or (_BIC.search(l) and l not in nouvelle)]


def modeles_de_facture(situations: list) -> dict:
    """Modèle de facture et textes des abonnements en cours d'une société. Simple information, sans écart : les
    coordonnées bancaires sont portées par le pied de page du modèle de facture, que l'abonnement ne désigne que par
    son numéro. Un même numéro de modèle, c'est un même pied de page.

    Retourne {"lus", "modeles": [{id, nb, baux}], "sans": [baux sans modèle désigné], "textes": [{texte, nb, baux}],
    "divers": plusieurs modèles ou textes libres dans la société, "moyens", "conditions"}."""
    lus = [s for s in situations if s.courant and s.courant.get("parametres")]     # paramètres lus dans Pennylane seulement
    par_modele: dict = {}
    par_texte: dict = {}
    for s in lus:
        p = s.courant.get("parametres") or {}
        par_modele.setdefault(p.get("modele"), []).append(s.bail)
        par_texte.setdefault(" ".join((p.get("texte_libre") or "").split()), []).append(s.bail)
    codes = lambda baux: [b.get("code", "") for b in baux]
    modeles = sorted(({"id": k, "nb": len(v), "baux": codes(v)} for k, v in par_modele.items() if k), key=lambda m: -m["nb"])
    textes = sorted(({"texte": k, "nb": len(v), "baux": codes(v)} for k, v in par_texte.items() if k), key=lambda x: -x["nb"])
    sans = par_modele.get(None, []) + par_modele.get("", [])
    compter = lambda cle, libelles: sorted(((libelles.get(v, v or "non lu"), n) for v, n in
                                           _compte((s.courant.get("parametres") or {}).get(cle) for s in lus).items()), key=lambda x: -x[1])
    return {"lus": len(lus), "modeles": modeles, "sans": codes(sans), "textes": textes,
            "sans_texte": codes(par_texte.get("", [])) if textes else [],
            "divers": len(modeles) + (1 if sans and modeles else 0) > 1 or len(textes) + (1 if par_texte.get("") and textes else 0) > 1,
            "moyens": compter("paiement", LIBELLE_PAIEMENT), "conditions": compter("conditions", LIBELLE_CONDITIONS)}


def _compte(valeurs) -> dict:
    sortie: dict = {}
    for v in valeurs:
        sortie[v] = sortie.get(v, 0) + 1
    return sortie


def reference_rappel(bail: dict, revision: date) -> str:
    """Référence externe inscrite sur la facture de rappel : elle relie la facture Pennylane au bail et à la révision."""
    return f"console-{bail['dossier']}-{bail['code']}-rappel-{revision.isoformat()}"


def echeance_paiement(jour: date, conditions: str | None) -> date:
    """Date limite de paiement d'une facture datée de `jour`, selon les conditions de l'abonnement."""
    d = jour + timedelta(days=JOURS_PAIEMENT.get(conditions or "", 0))
    if (conditions or "").endswith("end_of_month"):
        d = d.replace(day=calendar.monthrange(d.year, d.month)[1])
    return d


# ---------------------------------------------------------------------------
# Mention portée sur les factures : le suivi des révisions du bail
# ---------------------------------------------------------------------------
def mention_speciale(bail: dict, a_la_date: date) -> str:
    """Historique du loyer à reporter sur la facture, arrêté à `a_la_date` ; vide pour un bail non calculé.

    Indice et loyer de départ, une ligne par révision passée, puis la date de la prochaine. Au-delà de
    REVISIONS_DANS_LA_MENTION révisions, les plus anciennes sont résumées par le loyer qu'elles ont donné."""
    suivi = bail.get("suivi")
    if not suivi:
        return ""
    limite = a_la_date.isoformat()
    passees = [r for r in suivi["revisions"] if r["date"] <= limite and r["texte"]]
    lignes = list(suivi["entete"])
    if len(passees) > REVISIONS_DANS_LA_MENTION:
        anciennes, passees = passees[:-(REVISIONS_DANS_LA_MENTION - 1)], passees[-(REVISIONS_DANS_LA_MENTION - 1):]
        resume = next((r for r in reversed(anciennes) if r["loyer"]), None)
        if resume:
            lignes.append(f"Révisions jusqu'au {_fr(_d(resume['date']))} : loyer porté à {resume['loyer']}.")
    lignes += [r["texte"] for r in passees]
    prochaine = next((r for r in suivi["revisions"] if r["date"] > limite), None)
    if prochaine:
        lignes.append(f"Prochaine ré-indexation {suivi['frequence']} du loyer au {_fr(_d(prochaine['date']))}."
                      .replace("  ", " "))
    return "\n".join(lignes)


# ---------------------------------------------------------------------------
# Reprise des paramètres d'un abonnement existant
# ---------------------------------------------------------------------------
def _ligne_reprise(l: dict, unite: str) -> dict:
    """Ligne lue dans Pennylane vers une ligne de création, à l'identique."""
    q = l["quantite"]
    sortie = {"label": l["label"] or "Loyer", "quantity": int(q) if q == int(q) else q, "unit": l["unit"] or unite,
              "raw_currency_unit_price": l["prix"], "vat_rate": l["tva"]}
    if l.get("description"):
        sortie["description"] = l["description"]
    if l.get("produit"):
        sortie["product_id"] = l["produit"]
    if l.get("section") is not None:
        sortie["section_rank"] = l["section"]
    if l.get("remise"):
        sortie["discount"] = l["remise"]
    return sortie


def reprendre_lignes(modele: dict | None, bail: dict, loyer_echeance: float) -> dict:
    """Lignes d'un nouvel abonnement recopiées de `modele`, la ligne de loyer portée à `loyer_echeance`.

    La ligne de charges est celle dont le montant est la provision du bail ; la ligne de loyer est la plus
    forte des autres ; toute autre ligne est recopiée telle quelle. Si la console ne sait pas dire avec
    certitude quelle ligne est le loyer, elle ne reprend rien (`lignes` vaut None) et dit pourquoi (`motif`)."""
    vide = {"lignes": None, "detail": [], "motif": "", "ligne_loyer": None}
    if not modele:
        return vide
    p = modele.get("parametres") or {}
    lues = p.get("lignes")
    refus = lambda motif: {**vide, "motif": motif}
    if lues is None:
        return refus(f"les lignes de l'abonnement n° {modele['id']} n'ont pas été lues dans Pennylane"
                     + (f" ({p['erreur_lignes']})" if p.get("erreur_lignes") else " : actualiser"))
    if not lues:
        return refus(f"l'abonnement n° {modele['id']} n'a aucune ligne")
    if p.get("remise"):
        return refus(f"l'abonnement n° {modele['id']} porte une remise globale, que la console ne reconduit pas")
    montant = lambda l: round(l["quantite"] * float(l["prix"]), 2)
    n = ECHEANCES_PAR_AN.get(bail.get("periodicite"), 12)
    charges = round((bail.get("charges_annuelles") or 0) / n, 2)
    i_charges = None
    if charges > 0:
        candidats = [i for i, l in enumerate(lues) if abs(montant(l) - charges) <= 0.02]
        if not candidats:
            return refus(f"aucune ligne de l'abonnement n° {modele['id']} ne vaut la provision sur charges du bail "
                         f"({_eur(charges)} par échéance)")
        i_charges = next((i for i in candidats if "charge" in lues[i]["label"].lower()), candidats[0])
    reste = [i for i in range(len(lues)) if i != i_charges]
    if not reste:
        return refus(f"l'abonnement n° {modele['id']} n'a pas de ligne de loyer distincte des charges")
    i_loyer = max(reste, key=lambda i: montant(lues[i]))
    if lues[i_loyer]["quantite"] != 1 or lues[i_loyer].get("remise"):
        return refus(f"la ligne de loyer de l'abonnement n° {modele['id']} porte une quantité ou une remise")
    unite = UNITE.get(bail.get("periodicite"), "mois")
    lignes, detail = [], []
    for i, l in enumerate(lues):
        nouvelle = _ligne_reprise(l, unite)
        if i == i_loyer:
            nouvelle["raw_currency_unit_price"] = f"{loyer_echeance:.2f}"
        lignes.append(nouvelle)
        detail.append({"label": nouvelle["label"], "role": "loyer" if i == i_loyer else "charges" if i == i_charges else "autre",
                       "ancien": montant(l), "nouveau": loyer_echeance if i == i_loyer else montant(l)})
    return {"lignes": lignes, "detail": detail, "motif": "", "ligne_loyer": lues[i_loyer]}


def _reprise(modele: dict | None, repris: dict, mention: str, corps: dict | None = None, reportees: list | None = None) -> dict | None:
    """Ce que la proposition doit à l'abonnement existant, pour l'affichage et les contrôles."""
    if not modele:
        return None
    p = modele.get("parametres") or {}
    dans_le_corps = {i for v in textes_corps(corps or {}) for i in ibans(v)}
    vus: dict = {}
    for ou, v in textes_parametres(p):
        for i in ibans(v):
            vus.setdefault(i, ou)
    return {"abonnement": modele["id"], "lignes": repris["lignes"] is not None, "detail": repris["detail"],
            "motif": repris["motif"], "conditions": LIBELLE_CONDITIONS.get(p.get("conditions"), p.get("conditions") or ""),
            "paiement": LIBELLE_PAIEMENT.get(p.get("paiement"), p.get("paiement") or ""),
            "prelevement": p.get("paiement") not in (None, "", "offline"), "modele_facture": p.get("modele"),
            "tva_loyer": (repris["ligne_loyer"] or {}).get("tva"),
            "ibans": [{"iban": iban_lisible(i), "ou": ou, "repris": i in dans_le_corps} for i, ou in vus.items()],
            "lignes_bancaires": reportees or [], "textes_lus": p.get("lignes") is not None,
            "mention_remplacee": p.get("mention") if p.get("mention") and p.get("mention") != mention else ""}


# ---------------------------------------------------------------------------
# Proposition d'abonnement : une période d'indexation, bornée par count
# ---------------------------------------------------------------------------
def libelle_abonnement(bail: dict, debut: date, dernier: date | None, revise_le: date | None, fixe: bool = False,
                       convenu: bool = False) -> str:
    """Nom de l'abonnement dans Pennylane : ce qui permet de le reconnaître dans la liste sans l'ouvrir.

    Le bail, le local, la période couverte, et ce qui fixe le loyer de cette période : la révision appliquée, le
    loyer en vigueur si la période précède la révision, ou « loyer fixe ». Le nom du client n'y est pas : Pennylane
    l'affiche déjà. Exemple : « Loyer B04 – Acajou – 01/2027 à 12/2027 – ILC révisé au 01/01/2027 »."""
    local = re.split(r",| – | - ", bail.get("local") or "")[0].strip()[:32]
    periode = f"{debut:%m/%Y}" + (f" à {dernier:%m/%Y}" if dernier and (dernier.year, dernier.month) != (debut.year, debut.month) else "")
    indice = bail.get("indice") or ""
    regle = "loyer convenu" if convenu else "loyer fixe" if fixe else f"{indice} révisé au {_fr(revise_le)}" if revise_le else f"{indice}, loyer en vigueur".strip(", ")
    return " – ".join(x for x in (f"Loyer {bail.get('code') or ''}".strip(), local, periode, regle) if x)[:100]


def choix_paiement(conditions: str | None, methode: str | None) -> dict:
    """Conditions et moyen de paiement choisis sur la page de création, réduits aux valeurs du schéma Pennylane ;
    une valeur inconnue est ignorée (l'abonnement existant s'applique alors)."""
    return {k: v for k, v in (("conditions", conditions), ("paiement", methode))
            if v and v in (LIBELLE_CONDITIONS if k == "conditions" else LIBELLE_PAIEMENT)}


def proposer_abonnement(bail: dict, courant: dict | None, aujourdhui: date, reglages: dict | None = None,
                        modele: dict | None = None, choix: dict | None = None) -> dict:
    """Corps de POST /billing_subscriptions pour la période allant jusqu'à la prochaine révision.

    `modele` : abonnement existant dont la proposition reprend les paramètres (conditions et mode de paiement,
    modèle de facture, textes, lignes). Seuls changent le loyer, les dates et la mention de suivi des révisions."""
    reglages = reglages or {}
    periodicite = bail.get("periodicite") or "Mensuelle"
    pas = INTERVALLE_MOIS.get(periodicite, 1)
    fin_courant = _d(courant.get("fin")) if courant else None
    if fin_courant and fin_courant >= aujourdhui:
        debut = echeance_suivante(courant) or ajouter_mois(fin_courant, pas)
    else:
        debut = ajouter_mois(date(aujourdhui.year, aujourdhui.month, 1), 1)
        effet = _d(bail.get("date_effet"))
        while pas > 1 and effet and (debut.year * 12 + debut.month - effet.year * 12 - effet.month) % pas:
            debut = ajouter_mois(debut, 1)               # calé sur les termes du bail : pas d'échéance à cheval sur la révision
    convenu = bail.get("convenu")
    suite = (convenu or {}).get("a_venir")
    if suite and debut >= _d(suite["depuis"]):           # la période commence au nouveau loyer convenu : c'est lui qui se facture
        bail = {**bail, "loyer_attendu_annuel": suite["loyer"], "charges_annuelles": suite["charges"]}
    prochaine = _d(bail.get("date_prochaine_revision"))
    fixe = bail.get("indice") == SANS_INDEXATION
    if fixe:                                             # loyer fixe : douze mois, renouvelés chaque année à l'identique
        prochaine = ajouter_mois(debut, 12)
        if suite and debut < _d(suite["depuis"]) < prochaine:
            prochaine = _d(suite["depuis"])              # borné au nouveau loyer convenu
    loyer, revise_le, loyer_connu, periode_revisee = bail.get("loyer_attendu_annuel") or 0, _d(bail.get("date_derniere_revision")), True, False
    count = None
    if prochaine and prochaine <= debut:
        # la période proposée commence à la date anniversaire ou après : c'est le loyer RÉVISÉ qui se facture.
        # Il n'est connu que si l'indice de cette révision est publié.
        periode_revisee, revise_le = True, prochaine
        loyer_connu = bail.get("loyer_prochain_annuel") is not None
        loyer = bail.get("loyer_prochain_annuel") if loyer_connu else loyer
        prochaine = _d(bail.get("date_revision_suivante")) or ajouter_mois(prochaine, 12)
        if prochaine <= debut:                       # référentiel en retard de plus d'une période
            loyer_connu, prochaine = False, ajouter_mois(debut, 12)
    if prochaine:
        count, d = 0, debut
        while d < prochaine:
            count, d = count + 1, ajouter_mois(d, pas)
    n = ECHEANCES_PAR_AN.get(periodicite, 12)
    taux = bail.get("tva_pct")
    tva = CODES_TVA.get(float(taux) if taux is not None else 20.0)     # None : taux inconnu, jamais « exonéré » par défaut
    unite = UNITE.get(periodicite, "mois")
    regle: dict = ({"type": "yearly", "interval": 1} if periodicite == "Annuelle"
                   else {"type": "monthly", "interval": pas, "day_of_month": debut.day})
    if count:
        regle["count"] = count
    lignes = [{"label": f"Loyer {ADJECTIF.get(periodicite, '')} – {bail.get('local', '')}", "quantity": 1, "unit": unite,
               "raw_currency_unit_price": f"{loyer / n:.2f}", "vat_rate": tva}]
    if (bail.get("charges_annuelles") or 0) > 0:
        lignes.append({"label": "Provision sur charges", "quantity": 1, "unit": unite,
                       "raw_currency_unit_price": f"{bail['charges_annuelles'] / n:.2f}", "vat_rate": tva})
    p = (modele or {}).get("parametres") or {}
    repris = reprendre_lignes(modele, bail, round(loyer / n, 2))
    if repris["lignes"] is not None:                 # lignes de l'abonnement existant, seul le prix du loyer change
        lignes, tva = repris["lignes"], repris["ligne_loyer"]["tva"] or tva
    mention = (mention_speciale(bail, debut) or p.get("mention") or (f"Loyer – {bail.get('local', '')}" if convenu else "")
               or f"Loyer indexé sur l'{bail.get('indice', '')}" + (f", révisé le {_fr(revise_le)}" if revise_le and loyer_connu else "") + ".")
    reportees = lignes_bancaires(p.get("mention"), mention)   # l'IBAN de l'ancienne mention survit à son remplacement
    if reportees:
        mention += "\n" + "\n".join(reportees)
    donnees = {"currency": p.get("devise") or "EUR", "language": p.get("langue") or "fr_FR",
               "pdf_invoice_subject": p.get("objet") or f"Loyer {bail.get('local', '')}", "special_mention": mention}
    if p.get("modele"):
        donnees["customer_invoice_template_id"] = p["modele"]
    if p.get("texte_libre"):
        donnees["pdf_invoice_free_text"] = p["texte_libre"]
    if p.get("description"):
        donnees["pdf_description"] = p["description"]
    if repris["lignes"] is not None:
        # une section sans titre ni description n'apparaît pas sur la facture : on ne la recopie pas, ni le rang qui y renvoie
        sections = [x for x in p.get("sections") or [] if (x.get("title") or "").strip() or (x.get("description") or "").strip()]
        rangs = {x.get("rank") for x in sections}
        lignes = [l if l.get("section_rank") in rangs else {k: v for k, v in l.items() if k != "section_rank"} for l in lignes]
        if sections:
            donnees["invoice_line_sections"] = sections
    donnees["invoice_lines"] = lignes
    corps = {
        "customer_id": bail.get("customer_id"),
        "label": libelle_abonnement(bail, debut, ajouter_mois(debut, pas * (count - 1)) if count else None,
                                    revise_le if periode_revisee else None, fixe, bool(convenu)),
        "start": debut.isoformat(),
        "mode": {"type": reglages.get("mode", "awaiting_validation")},
        "payment_conditions": (choix or {}).get("conditions") or p.get("conditions") or reglages.get("payment_conditions", "upon_receipt"),
        "payment_method": (choix or {}).get("paiement") or p.get("paiement") or reglages.get("payment_method", "offline"),
        "recurring_rule": regle,
        "customer_invoice_data": donnees,
    }
    dernier = ajouter_mois(debut, pas * (count - 1)) if count else None
    return {"corps": corps, "debut": debut.isoformat(), "occurrences": count,
            "derniere_occurrence": dernier.isoformat() if dernier else None,
            "reprise": _reprise(modele, repris, mention, corps, reportees),
            "paiement_choisi": {k: v for k, v in (choix or {}).items() if v != p.get(k)},
            "paiement_existant": {"conditions": p.get("conditions") or "", "paiement": p.get("paiement") or ""} if modele else None,
            "envoyable": bail.get("customer_id") is not None and tva is not None, "tva_connue": tva is not None,
            "loyer_connu": loyer_connu, "periode_revisee": periode_revisee, "loyer_annuel": loyer,
            "date_revision": revise_le.isoformat() if periode_revisee and revise_le else None,
            "note": ("Loyer révisé inconnu : l'indice de la révision du " + _fr(revise_le) + " n'est pas publié. "
                     "Le montant ci-dessous est l'ancien loyer") if not loyer_connu else
                    ("Période au loyer révisé le " + _fr(revise_le) + ", bornée à la révision suivante du " + _fr(prochaine))
                    if periode_revisee else
                    "Loyer convenu, hors indexation : abonnement de douze mois, jusqu'au prochain point" if convenu else
                    "Loyer fixe, sans indexation : abonnement de douze mois, à renouveler à l'identique" if fixe else
                    ("Borné à la prochaine révision du " + _fr(prochaine)) if count else
                    "Prochaine révision inconnue : abonnement non borné, à surveiller"}


# ---------------------------------------------------------------------------
# Facture de rappel : le loyer dû depuis la révision et facturé à l'ancien prix
# ---------------------------------------------------------------------------
def proposer_facture_rappel(bail: dict, courant: dict | None, aujourdhui: date) -> dict | None:
    """Corps de POST /customer_invoices, en brouillon, pour le rappel de loyer d'une révision non répercutée.

    Le rappel couvre toutes les échéances de l'abonnement en cours depuis la date de révision jusqu'à son
    terme : il n'est complet que si cet abonnement est borné. None s'il n'y a ni abonnement ni révision."""
    derniere, debut = _d(bail.get("date_derniere_revision")), _d(courant.get("debut")) if courant else None
    if courant is None or derniere is None or debut is None:
        return None
    fin = _d(courant.get("fin"))
    pas, d, dates = _pas_mois(courant), debut, []
    while d <= (fin or aujourdhui):
        if d >= derniere:
            dates.append(d)
        d = ajouter_mois(d, pas)
    ecart = round(_attendu_echeance(bail) - (courant.get("montant_ht") or 0), 2)
    periodicite = bail.get("periodicite") or "Mensuelle"
    taux = bail.get("tva_pct")
    tva = CODES_TVA.get(float(taux) if taux is not None else 20.0)
    reference = reference_rappel(bail, derniere)
    periode = (f"échéances du {_fr(dates[0])} au {_fr(dates[-1])}" if len(dates) > 1 else f"échéance du {_fr(dates[0])}") if dates else ""
    # la facture reprend de l'abonnement resté à l'ancien loyer : conditions de paiement, modèle, langue, et pour sa
    # ligne l'unité, la TVA et le produit de la ligne de loyer
    p = courant.get("parametres") or {}
    repris = reprendre_lignes(courant, bail, _attendu_echeance(bail) - round((bail.get("charges_annuelles") or 0)
                                                                              / ECHEANCES_PAR_AN.get(periodicite, 12), 2))
    modele_ligne = repris["ligne_loyer"] or {}
    tva = modele_ligne.get("tva") or tva
    suivi = mention_speciale(bail, aujourdhui)
    ligne = {"label": f"Rappel de loyer, révision du {_fr(derniere)} – {periode}", "quantity": len(dates),
             "unit": modele_ligne.get("unit") or UNITE.get(periodicite, "mois"), "raw_currency_unit_price": f"{ecart:.2f}", "vat_rate": tva}
    if modele_ligne.get("produit"):
        ligne["product_id"] = modele_ligne["produit"]
    corps = {
        "date": aujourdhui.isoformat(), "deadline": echeance_paiement(aujourdhui, p.get("conditions")).isoformat(),
        "customer_id": bail.get("customer_id"),
        "draft": True, "currency": p.get("devise") or "EUR", "language": p.get("langue") or "fr_FR", "external_reference": reference,
        "pdf_invoice_subject": f"Rappel de loyer – {bail.get('local', '')}",
        "special_mention": (f"Rappel de loyer consécutif à la révision du {_fr(derniere)}, indexée sur l'{bail.get('indice', '')} : "
                            f"{periode}, soit {len(dates)} échéance(s) à {_eur(ecart)} hors taxes."
                            + ("\n" + suivi if suivi else "")),
        "invoice_lines": [ligne],
    }
    reportees = lignes_bancaires(p.get("mention"), corps["special_mention"])
    if reportees:
        corps["special_mention"] += "\n" + "\n".join(reportees)
    if p.get("modele"):
        corps["customer_invoice_template_id"] = p["modele"]
    if p.get("texte_libre"):
        corps["pdf_invoice_free_text"] = p["texte_libre"]
    return {"corps": corps, "reference": reference, "date_revision": derniere.isoformat(), "echeances": len(dates),
            "reprise": _reprise(courant, repris, "", corps, reportees) if p else None,
            "du": dates[0].isoformat() if dates else None, "au": dates[-1].isoformat() if dates else None,
            "ecart_par_echeance": ecart, "montant_ht": round(len(dates) * ecart, 2), "borne": fin is not None,
            "tva_connue": tva is not None, "debut": f"rappel-{derniere.isoformat()}"}


# ---------------------------------------------------------------------------
# Analyse d'un dossier et synthèses
# ---------------------------------------------------------------------------
def origine_facture(f: dict, creees: dict) -> str:
    """D'où vient une facture : la chaîne entre Pennylane et la console, lisible sur la page du bail."""
    reference = f.get("reference") or ""
    rappel = re.search(r"-rappel-(\d{4}-\d{2}-\d{2})$", reference) if reference.startswith("console-") else None
    if rappel:
        return f"Rappel de la révision du {_fr(_d(rappel.group(1)))}, créé par la console"
    if f.get("id") in creees:
        return "Créée par la console"
    if f.get("subscription_id"):
        return f"Abonnement n° {f['subscription_id']}"
    return "Hors abonnement"


def analyser_dossier(dossier: dict, baux: list[dict], abonnements: list[dict], factures: list[dict],
                     aujourdhui: date, reglages: dict | None = None, liens: dict | None = None,
                     archives: list[dict] | None = None) -> dict:
    """`liens` : ce que la console a créé elle-même, d'après son journal ({"abonnements": {id: bail}, "factures": {id: bail}}).
    `archives` : baux archivés du dossier. Ils ne sont pas analysés, mais un abonnement encore actif pour l'un
    d'eux est signalé comme tel : c'est le contrôle qui évite qu'un bail archivé continue d'être facturé."""
    archives = archives or []
    liens = liens or {}
    creees = liens.get("factures") or {}
    par_bail, orphelins = rattacher(baux, abonnements, liens.get("abonnements"))
    bail_de_l_abonnement = {a["id"]: bail_id for bail_id, abos in par_bail.items() for a in abos}
    prefixes = {f"console-{b['dossier']}-{b['code']}-rappel-": b["id"] for b in baux}

    def proprietaire(f: dict) -> int | None:
        """Bail auquel la facture appartient à coup sûr : créée par la console pour lui, ou née d'un de ses abonnements."""
        if f.get("id") in creees:
            return creees[f["id"]]
        for prefixe, bail_id in prefixes.items():
            if (f.get("reference") or "").startswith(prefixe):
                return bail_id
        return bail_de_l_abonnement.get(f.get("subscription_id"))

    fact_client: dict = {}
    for f in factures:
        fact_client.setdefault(f.get("customer_id"), []).append({**f, "origine": origine_facture(f, creees)})
    situations = []
    for b in baux:
        clients_partages = sum(1 for x in baux if x.get("customer_id") == b.get("customer_id")) > 1
        fs = [f for f in fact_client.get(b.get("customer_id"), [])
              if proprietaire(f) == b["id"] or (proprietaire(f) is None and (not clients_partages or f.get("subscription_id") is None))]
        situations.append(analyser_bail(b, par_bail[b["id"]], sorted(fs, key=lambda f: f.get("date") or "", reverse=True),
                                        aujourdhui, reglages))
    produits = controler_produits(dossier, situations)
    ecarts = [e for s in situations for e in s.ecarts]
    crees = liens.get("abonnements") or {}
    for a in orphelins:
        if a.get("statut") in STATUTS_ACTIFS:
            ancien = next((b for b in archives if b["id"] == crees.get(a["id"]) or b.get("subscription_id") == a["id"]), None) or next(
                (b for b in archives if a.get("customer_id") is not None and b.get("customer_id") == a["customer_id"]), None)
            ecarts.append(Ecart(type="ORPHELIN", gravite="a_traiter", dossier=dossier["code"],
                                titre=(f"Abonnement n° {a['id']} encore actif pour le bail archivé {ancien['code']}" if ancien else
                                       f"Abonnement n° {a['id']} sans bail dans la console"),
                                detail=f"« {a.get('label', '')} », {_eur(a['montant_ht'])} par occurrence"
                                       + (f", client Pennylane n° {a['customer_id']}." if a.get("customer_id") else ".")
                                       + (f" Le bail {ancien['code']} ({ancien.get('locataire') or ''}) est archivé : arrêter "
                                          "l'abonnement dans Pennylane, ou désarchiver le bail." if ancien else ""),
                                customer_id=None if ancien else a.get("customer_id"), abonnement_id=a["id"],
                                action=("Arrêter l'abonnement dans Pennylane, ou désarchiver le bail" if ancien else
                                        "Créer le bail dans la console, ou arrêter l'abonnement"),
                                montant=round(a["montant_ht"] * occurrences_par_an(a), 2)))
    attendu = round(sum(s.attendu_annuel for s in situations), 2)
    facture = round(sum(s.facture_annuel for s in situations), 2)
    ordre = {g: i for i, g in enumerate(GRAVITES)}
    ecarts.sort(key=lambda x: (ordre[x.gravite], -abs(x.montant)))
    return {
        "dossier": dossier, "situations": situations, "ecarts": ecarts, "orphelins": orphelins, "archives": archives, "produits": produits, "modeles": modeles_de_facture(situations),
        "attendu_annuel": attendu, "facture_annuel": facture, "ecart_annuel": round(attendu - facture, 2),
        "nb_baux": len(baux), "nb_ok": sum(1 for s in situations if s.gravite in ("ok", "info")),
        "compte": {g: sum(1 for e in ecarts if e.gravite == g) for g in GRAVITES},
        "brouillons": sum(1 for e in ecarts if e.type == "FACTURE_BROUILLON"),
    }


def echeancier(analyses: list[dict], aujourdhui: date, horizon_jours: int = 120) -> list[dict]:
    """Révisions et termes d'abonnement à venir, triés par date."""
    limite = aujourdhui + timedelta(days=horizon_jours)
    lignes = []
    for a in analyses:
        for s in a["situations"]:
            prochaine = _d(s.bail.get("date_prochaine_revision"))
            fin = _d(s.courant.get("fin")) if s.courant else None
            if prochaine and aujourdhui <= prochaine <= limite:
                lignes.append({"date": prochaine, "nature": "Révision du loyer", "dossier": a["dossier"]["code"],
                               "bail": s.bail, "jours": (prochaine - aujourdhui).days,
                               "pret": s.suivant is not None,
                               "detail": f"Indice {s.bail.get('indice', '')} ; " +
                                         ("abonnement suivant déjà créé" if s.suivant else
                                          ("abonnement en cours borné au " + _fr(fin) if fin and fin < prochaine
                                           else "abonnement en cours non borné"))})
            if fin and aujourdhui <= fin <= limite and not (prochaine and fin < prochaine <= limite):
                lignes.append({"date": fin, "nature": "Terme de l'abonnement", "dossier": a["dossier"]["code"],
                               "bail": s.bail, "jours": (fin - aujourdhui).days, "pret": s.suivant is not None,
                               "detail": "Abonnement suivant " + ("déjà créé" if s.suivant else "à créer")})
    return sorted(lignes, key=lambda l: l["date"])
