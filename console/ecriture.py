"""Les deux seules écritures de la console dans Pennylane : créer un abonnement, créer une facture de rappel en brouillon.

Règle de construction : ne rien faire qui puisse mettre des données en danger.
  - La console ne contient aucun code de modification, d'arrêt ni de suppression. Elle ne sait que
    CRÉER : un abonnement nouveau, ou une facture nouvelle. Les données existantes ne sont jamais touchées.
  - Par défaut, tout ce qu'elle crée reste à valider dans Pennylane : les factures d'un abonnement naissent
    en brouillon (mode « awaiting_validation »), une facture de rappel est créée avec `draft: true`, toujours.
  - Le mode de finalisation des factures d'un abonnement se règle société par société, par un administrateur :
    brouillon de facture (défaut), facture finalisée, facture finalisée et envoyée. Hors brouillon, les factures
    de l'abonnement partent SANS relecture : le mode est affiché à chaque création et inscrit au journal, et le
    corps envoyé doit porter le mode réglé pour la société, sinon l'envoi est refusé.
  - L'écriture est désactivée par défaut, dossier par dossier. Elle n'existe que pour un dossier doté d'un jeton
    d'écriture, distinct du jeton de lecture, déposé par un administrateur depuis l'onglet « Connexion
    Pennylane » de la société (rangé dans le coffre du système sous le nom du jeton de lecture suivi de _ECRITURE).
  - Une base de test n'écrit que dans un environnement de test Pennylane (Sandbox) : le dossier doit y avoir été
    reconnu comme tel par la console, puis déclaré par un administrateur. Toute autre création y est simulée.
  - Un envoi n'a lieu que si TOUS les contrôles bloquants passent, sur des données relues à l'instant.
  - Chaque tentative est journalisée avant l'appel, avec le corps exact et son empreinte.
  - Une création à la fois, ou plusieurs confirmées ensemble (page « Réindexations », étape 3) : dans les deux cas
    chaque création repasse seule tous ses contrôles, sur des données relues, et a sa ligne au journal.
    Un lot s'arrête à la première création que Pennylane ne confirme pas.
  - Ce que Pennylane renvoie est comparé à ce qui a été envoyé : un montant différent est signalé au journal.
  - Un seul point du code émet vers Pennylane : la fonction `_poster`, en POST.

État de vérification : aucun appel réel d'écriture n'a été exécuté. Les schémas d'entrée sont ceux des
OpenAPI « Create a billing subscription » et « Create a customer invoice » fournies par le cabinet.
Le premier ne permet pas de demander que l'ABONNEMENT lui-même naisse en brouillon : son statut de
création est lu dans la réponse et affiché, à constater sur un environnement de test.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import jetons, referentiel
from .pennylane_api import BASE_V2
from .rapprochement import (CODES_TVA, INTERVALLE_MOIS, LIBELLE_CONDITIONS, LIBELLE_PAIEMENT, SituationBail, _d, _eur, _fr,
                             decalage, iban_lisible, ibans)

MODE_IMPOSE = "awaiting_validation"          # le mode par défaut : brouillon de facture
# les trois modes de Pennylane, dans les termes de son écran « Mode de finalisation »
MODES_FINALISATION = {"awaiting_validation": "Un brouillon de facture", "finalized": "Une facture finalisée",
                      "email": "Une facture finalisée et envoyée"}
EFFET_MODE = {
    "awaiting_validation": "Chaque facture naît en brouillon : elle se relit et se valide dans Pennylane avant tout envoi au locataire.",
    "finalized": "Chaque facture est finalisée à sa date, sans relecture. Elle n'est pas envoyée par Pennylane. "
                 "Une facture finalisée ne se supprime pas : elle se corrige par un avoir.",
    "email": "Chaque facture est finalisée et envoyée par courriel au locataire à sa date, sans relecture. "
             "Une facture finalisée ne se supprime pas : elle se corrige par un avoir.",
}
VARIATION_MAX = 0.15              # écart toléré avec le montant de l'abonnement précédent
FRAICHEUR_MAX = timedelta(hours=24)
MOIS_PAR_AN = 12                  # un abonnement ne couvre jamais plus d'une période d'indexation du bail : 1, 2 ou 3 ans


@dataclass
class Controle:
    libelle: str
    ok: bool
    detail: str = ""
    bloquant: bool = True


def ecriture_activee(dossier: dict | None = None) -> bool:
    """Vrai si ce dossier a un jeton d'écriture sur ce poste. Sans dossier : faux, l'écriture n'est jamais globale."""
    return bool(dossier) and bool(jetons.lire(variable_jeton_ecriture(dossier.get("variable_jeton", ""))))


def controle_jeton(dossier: dict) -> Controle:
    variable = variable_jeton_ecriture(dossier.get("variable_jeton", ""))
    present = ecriture_activee(dossier)
    return Controle("Jeton d'écriture déposé pour ce dossier", present,
                    "Déposé par un administrateur, distinct du jeton de lecture." if present else
                    "Aucun jeton d'écriture : la console reste en lecture seule pour ce dossier. Un administrateur le dépose depuis "
                    "l'onglet « Connexion Pennylane » de la société." if variable else "Dossier sans nom de jeton.")


def variable_jeton_ecriture(variable_lecture: str) -> str:
    return f"{variable_lecture}_ECRITURE" if variable_lecture else ""


def empreinte(corps: dict) -> str:
    """Empreinte du corps exact : ce qui a été affiché est ce qui est envoyé, sinon l'envoi est refusé."""
    return hashlib.sha256(json.dumps(corps, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def cle_idempotence(dossier: str, bail_code: str, debut: str) -> str:
    return f"{dossier}|{bail_code}|{debut}"


def imposer_brouillon(corps: dict) -> dict:
    """Retourne le corps avec le mode des factures forcé à brouillon, quoi qu'il contienne."""
    return {**corps, "mode": {"type": MODE_IMPOSE}}


def mode_du_dossier(dossier: dict | None) -> str:
    """Mode de finalisation réglé pour la société. Toute valeur absente ou inconnue vaut brouillon."""
    mode = (dossier or {}).get("mode_finalisation")
    return mode if mode in MODES_FINALISATION else MODE_IMPOSE


def corps_du_mode(mode: str, destinataires: list[str] | tuple = ()) -> dict:
    """Objet `mode` de « Create a billing subscription ». Le mode « email » exige `email_settings` ; sans
    destinataires, Pennylane utilise ceux de la fiche du client (c'est ce que dit son schéma)."""
    if mode == "email":
        return {"type": "email", "email_settings": {"recipients": list(destinataires)} if destinataires else {}}
    return {"type": mode if mode in MODES_FINALISATION else MODE_IMPOSE}


def imposer_mode(corps: dict, dossier: dict | None, destinataires: list[str] | tuple = ()) -> dict:
    """Retourne le corps avec le mode de finalisation réglé pour la société, quoi qu'il contienne."""
    return {**corps, "mode": corps_du_mode(mode_du_dossier(dossier), destinataires)}


def controler(sit: SituationBail, proposition: dict, dossier: dict, envois: list[dict], aujourdhui: date,
              simulation: bool, maintenant: datetime | None = None) -> list[Controle]:
    """Tous les contrôles préalables à la création. Un seul contrôle bloquant en échec interdit l'envoi."""
    maintenant = maintenant or datetime.now()
    bail, corps = sit.bail, proposition["corps"]
    c: list[Controle] = []
    debut = _d(proposition["debut"])
    regle = corps.get("recurring_rule", {})
    pas = INTERVALLE_MOIS.get(bail.get("periodicite"), 1)
    lignes = corps.get("customer_invoice_data", {}).get("invoice_lines", [])
    montant = round(sum(float(l["raw_currency_unit_price"]) * l.get("quantity", 1) for l in lignes), 2)

    if simulation:
        c.append(Controle("Mode simulation", True, "Aucun appel à Pennylane : l'envoi est joué dans la base locale."))
    else:
        c.append(controle_jeton(dossier))
        synchro = dossier.get("derniere_synchro")
        frais = bool(synchro) and maintenant - datetime.fromisoformat(synchro) <= FRAICHEUR_MAX
        c.append(Controle("État Pennylane relu depuis moins de 24 heures", frais,
                          f"Dernière collecte : {synchro or 'jamais'}"))

    c.append(Controle("Client Pennylane identifié", isinstance(corps.get("customer_id"), int),
                      f"customer_id = {corps.get('customer_id')}"))
    mode = mode_du_dossier(dossier)
    c.append(Controle("Mode de finalisation : " + MODES_FINALISATION[mode].lower(), (corps.get("mode") or {}).get("type") == mode,
                      EFFET_MODE[mode] if (corps.get("mode") or {}).get("type") == mode else
                      "Le corps ne porte pas le mode réglé pour la société : recharger la page."))
    mode_courant = (sit.courant or {}).get("mode")
    if mode_courant in MODES_FINALISATION and mode_courant != mode:
        c.append(Controle("Même mode de finalisation que l'abonnement en cours", False,
                          f"L'abonnement n° {sit.courant['id']} est réglé sur « {MODES_FINALISATION[mode_courant].lower()} », "
                          f"celui-ci le sera sur « {MODES_FINALISATION[mode].lower()} ». Le mode se règle dans l'onglet "
                          "« Connexion Pennylane » de la société.", bloquant=False))
    if mode == "email":
        destinataires = proposition.get("destinataires") or []
        connu = proposition.get("courriel_client") or ""
        c.append(Controle("Destinataires du courriel connus", bool(destinataires or connu),
                          ("Repris de l'abonnement existant : " + ", ".join(destinataires) + ".") if destinataires else
                          (f"Aucun destinataire sur l'abonnement existant : Pennylane utilisera ceux de la fiche du client ({connu} d'après la dernière lecture)."
                           if connu else
                           "La console ne connaît aucun courriel pour ce client : Pennylane utilisera ceux de sa fiche. "
                           "Vérifier la fiche du client dans Pennylane avant de créer."), bloquant=False))
    c.append(Controle("Début strictement postérieur à aujourd'hui", bool(debut and debut > aujourdhui),
                      f"Début le {_fr(debut)} : rien n'est généré avant cette date, ce qui laisse le temps de vérifier."))
    count = regle.get("count")
    periode = int(bail.get("periodicite_revision_ans") or 1)      # révision annuelle, biennale ou triennale selon le bail
    borne = isinstance(count, int) and 0 < count * pas <= MOIS_PAR_AN * periode
    c.append(Controle("Abonnement borné à une période d'indexation", borne,
                      f"{count} occurrence(s), dernière le {_fr(_d(proposition.get('derniere_occurrence')))}"
                      + ("" if borne else f" : plus que la période de {periode} an(s) entre deux révisions du bail.") if count
                      else "Aucun nombre d'occurrences : un abonnement sans terme est refusé."))
    c.append(Controle("Taux de TVA reconnu", proposition.get("tva_connue", True),
                      "Code Pennylane " + str(lignes[0].get("vat_rate")) + "." if lignes and proposition.get("tva_connue", True) else
                      f"Le taux de {bail.get('tva_pct')} % du bail n'a pas de code Pennylane connu de la console : "
                      "corriger le taux du bail. Aucune facture n'est créée « exonérée » par défaut."))
    c.append(Controle("Loyer de la période connu", bool(proposition.get("loyer_connu")),
                      ("Loyer révisé de " + _eur(proposition["loyer_annuel"]) + " par an, calculé sur l'indice publié."
                       if proposition.get("periode_revisee") else "Loyer en vigueur, aucune révision avant le terme proposé.")
                      if proposition.get("loyer_connu") else
                      "L'indice de la révision n'est pas publié : la console ne crée pas d'abonnement à un loyer "
                      "qu'elle ne connaît pas."))

    fin_courant = _d(sit.courant.get("fin")) if sit.courant else None
    libre = sit.suivant is None and (sit.courant is None or (fin_courant is not None and debut is not None and fin_courant < debut))
    if sit.suivant is not None:
        detail = f"L'abonnement n° {sit.suivant['id']} est déjà programmé au {_fr(_d(sit.suivant.get('debut')))}."
    elif sit.courant is not None and not libre:
        detail = (f"L'abonnement n° {sit.courant['id']} " + ("n'a pas de terme" if fin_courant is None else f"court jusqu'au {_fr(fin_courant)}")
                  + ". La console n'arrête jamais un abonnement : le clore dans Pennylane, puis actualiser.")
    else:
        detail = "Aucun abonnement ne couvre la période proposée."
    c.append(Controle("Aucun chevauchement avec un abonnement existant", libre, detail))

    cle = cle_idempotence(bail["dossier"], bail["code"], proposition["debut"])
    # une simulation ne crée rien dans Pennylane : elle ne bloque pas une création réelle. Un envoi resté sans
    # réponse a pu créer l'abonnement : il bloque jusqu'à ce qu'un administrateur l'acquitte, après vérification
    # dans Pennylane. Une simple relecture ne suffit pas, la liste de Pennylane pouvant être en retard.
    deja = [e for e in envois if e["cle"] == cle and e.get("bail_id") in (None, bail.get("id"))
            and (simulation or e.get("mode") != "simulation") and (
        e["etat"] in ("créé", "en cours", "incertain") and not e.get("acquitte"))]
    c.append(Controle("Aucun envoi antérieur pour ce bail et cette période", not deja,
                      "Envoi n° " + ", ".join(str(e["id"]) for e in deja) + " déjà journalisé"
                      + (" : issue incertaine. Vérifier dans Pennylane, puis faire acquitter l'envoi par un administrateur, dans le journal."
                         if any(e["etat"] != "créé" for e in deja) else
                         ". Si ce qui avait été créé a été supprimé depuis dans Pennylane : actualiser, puis lever le blocage "
                         "depuis cet envoi, dans le journal (administrateur).")
                      if deja else "Le journal ne contient aucun envoi pour cette clé."))

    reference = sit.courant or sit.dernier_termine
    if reference and reference.get("montant_ht"):
        variation = montant / reference["montant_ht"] - 1
        c.append(Controle(f"Montant cohérent avec l'abonnement précédent (± {VARIATION_MAX:.0%})".replace("%", " %"),
                          abs(variation) <= VARIATION_MAX and montant > 0,
                          f"{_eur(montant)} par occurrence, contre {_eur(reference['montant_ht'])} : {variation:+.1%}".replace("%", " %")
                          .replace(".", ",")))
    else:
        c.append(Controle("Montant strictement positif", montant > 0, f"{_eur(montant)} par occurrence, sans abonnement de référence."))

    revision = _d(proposition.get("date_revision"))
    if revision and sit.courant is not None and fin_courant is not None:
        dec = decalage(sit.courant, revision)
        c.append(Controle("Abonnement en cours arrêté avant la réindexation", fin_courant < revision,
                          f"Dernière échéance le {_fr(fin_courant)}, avant la réindexation du {_fr(revision)}." if fin_courant < revision else
                          f"L'abonnement n° {sit.courant['id']} court jusqu'au {_fr(fin_courant)}, après la réindexation du {_fr(revision)} : "
                          f"{dec['nombre']} échéance(s) seraient facturées à l'ancien loyer. Le raccourcir dans Pennylane"
                          + (f" pour que sa dernière échéance soit celle du {_fr(dec['derniere_avant'])}" if dec["derniere_avant"] else "")
                          + ", puis actualiser : le nouvel abonnement démarrera alors à la réindexation."))
    if revision and debut and debut.day != revision.day:
        precedente = _d(sit.courant.get("fin")) if sit.courant else None
        c.append(Controle("Jour de facturation calé sur la date de révision", False,
                          f"Les factures sont émises le {debut.day} du mois, la révision prend effet le {_fr(revision)}. "
                          + (f"L'échéance du {_fr(precedente)} reste à l'ancien loyer : si elle facture d'avance la période qui suit, "
                             "elle aurait dû porter le nouveau loyer, et un rappel sera dû." if precedente else
                             "Vérifier que la première facture au nouveau loyer couvre bien la période qui commence à la révision."),
                          bloquant=False))
    if debut and debut.day > 28:
        c.append(Controle("Jour de facturation présent dans tous les mois", False,
                          f"Factures le {debut.day} du mois : le comportement de Pennylane les mois plus courts n'a pas été vérifié.",
                          bloquant=False))
    if (bail.get("statut_revision") or "").startswith("⚠"):
        c.append(Controle("Indice de la dernière révision publié", False,
                          "Indice attendu : le loyer facturé sera provisoire, un rappel sera dû.", bloquant=False))
    return c + controles_paiement(proposition) + controles_reprise(proposition, bail)


def controles_paiement(proposition: dict) -> list[Controle]:
    """Conditions et moyen de paiement choisis sur la page de création, quand ils diffèrent de l'abonnement existant,
    et ce que le schéma de Pennylane dit des prélèvements. Rien de bloquant : c'est un choix du valideur."""
    corps, c = proposition["corps"], []
    choisi, avant = proposition.get("paiement_choisi") or {}, proposition.get("paiement_existant") or {}
    methode = corps.get("payment_method")
    if choisi:
        morceaux = []
        for k, v in choisi.items():
            libelles = LIBELLE_CONDITIONS if k == "conditions" else LIBELLE_PAIEMENT
            ancien = libelles.get(avant.get(k), avant.get(k)) if avant.get(k) else "aucun abonnement existant"
            morceaux.append(f"{'conditions' if k == 'conditions' else 'moyen'} : {ancien} → {libelles[v]}")
        c.append(Controle("Paiement différent de l'abonnement existant", False,
                          (lambda t: t[:1].upper() + t[1:])(" ; ".join(morceaux)) + ". Choix fait sur cette page.", bloquant=False))
    if methode == "pro_account_sepa_core":
        c.append(Controle("Prélèvement SEPA du compte pro Pennylane", False,
                          "Selon le schéma de Pennylane, le client doit avoir une adresse électronique, sauf mandat SEPA Core "
                          "déjà actif ou demande de mandat en cours. La console ne lit pas les mandats : vérifier celui du locataire "
                          "dans Pennylane avant de créer." + ("" if proposition.get("courriel_client") else
                          " Aucune adresse électronique connue pour ce client à la dernière lecture."), bloquant=False))
    elif methode == "gocardless_direct_debit":
        c.append(Controle("Prélèvement GoCardless", False,
                          "Selon le schéma de Pennylane, chaque occurrence prélève le client par GoCardless, ce qui suppose un compte "
                          "GoCardless configuré. La console ne le lit pas, ni les mandats : à vérifier dans Pennylane.", bloquant=False))
    return c


def controles_reprise(proposition: dict, bail: dict) -> list[Controle]:
    """Ce que la création reprend de l'abonnement existant. Aucun de ces contrôles n'est bloquant : ils disent
    au valideur ce qui a été recopié, et ce qui n'a pas pu l'être."""
    r = proposition.get("reprise")
    if not r:
        return []
    c = [Controle(f"Paramètres repris de l'abonnement n° {r['abonnement']}", True,
                  (" · ".join(x for x in (f"paiement {r['conditions']}" if r["conditions"] else "", r["paiement"],
                                         f"modèle de facture n° {r['modele_facture']}" if r["modele_facture"] else "") if x)
                  or "Aucun paramètre lu sur cet abonnement.") + (" Paiement remplacé par le choix fait sur cette page."
                                                                   if proposition.get("paiement_choisi") else ""), bloquant=False)]
    if r["lignes"]:
        c.append(Controle("Lignes recopiées, seul le loyer change", True, " ; ".join(
            f"« {d['label']} » {_eur(d['ancien'])} → {_eur(d['nouveau'])}" if d["role"] == "loyer" else
            f"« {d['label']} » {_eur(d['ancien'])}, inchangée" for d in r["detail"]), bloquant=False))
        autres = [d for d in r["detail"] if d["role"] == "autre"]
        if autres:
            c.append(Controle("Aucune ligne étrangère au loyer et aux charges du bail", False,
                              "Recopiée(s) telle(s) quelle(s) : " + ", ".join(f"« {d['label']} » {_eur(d['ancien'])}" for d in autres)
                              + ". À retirer dans Pennylane si elle(s) ne doi(ven)t pas être reconduite(s).", bloquant=False))
    elif r["motif"]:
        c.append(Controle("Lignes de l'abonnement existant recopiées", False,
                          f"Non : {r['motif']}. Les lignes sont celles que la console construit d'après le bail.", bloquant=False))
    attendue = CODES_TVA.get(float(bail["tva_pct"])) if bail.get("tva_pct") is not None else None
    if r["tva_loyer"] and attendue and r["tva_loyer"] != attendue:
        c.append(Controle("TVA de la ligne de loyer conforme au bail", False,
                          f"L'abonnement facture le loyer au code {r['tva_loyer']}, le bail prévoit {attendue}. "
                          "La création reprend le code de l'abonnement : corriger l'un ou l'autre.", bloquant=False))
    if r["prelevement"] and not proposition.get("paiement_choisi"):
        c.append(Controle("Mode de paiement reconduit", True,
                          f"{r['paiement'].capitalize()}, comme sur l'abonnement n° {r['abonnement']}.", bloquant=False))
    if r.get("mention_remplacee"):
        c.append(Controle("Mention de l'abonnement existant remplacée par le suivi des révisions", True,
                          "Ancienne mention : " + r["mention_remplacee"].replace("\n", " / ")[:600], bloquant=False))
    return c + controles_iban(proposition)


def controles_iban(proposition: dict) -> list[Controle]:
    """L'IBAN n'est pas un champ de l'abonnement Pennylane : s'il y figure, c'est dans un texte. Tout IBAN lu dans
    les textes de l'abonnement existant doit se retrouver dans ce qui va être créé ; sinon la création d'un
    abonnement est bloquée. Une facture de rappel naît en brouillon : l'absence y est signalée, sans bloquer."""
    r = proposition["reprise"]
    abonnement = "customer_invoice_data" in proposition["corps"]
    trouves, perdus = r.get("ibans") or [], [i for i in r.get("ibans") or [] if not i["repris"]]
    if perdus:
        return [Controle("IBAN de l'abonnement existant reconduit", False,
                         " ; ".join(f"{i['iban']} ({i['ou']} de l'abonnement n° {r['abonnement']})" for i in perdus)
                         + " : absent de ce qui va être créé. "
                         + ("Lever d'abord ce qui empêche de recopier les lignes de l'abonnement, ou créer cette période à la main dans Pennylane."
                            if abonnement else "À ajouter sur le brouillon dans Pennylane avant de le valider."), bloquant=abonnement)]
    if trouves:
        return [Controle("IBAN de l'abonnement existant reconduit", True,
                         " ; ".join(f"{i['iban']} ({i['ou']})" for i in trouves)
                         + (". Ligne(s) de l'ancienne mention reportée(s) à la fin de la nouvelle : " + " / ".join(r["lignes_bancaires"])[:400]
                            if r.get("lignes_bancaires") else "."), bloquant=False)]
    modele = (f"le modèle de facture n° {r['modele_facture']}, reconduit," if r.get("modele_facture") else
              "le modèle de facture par défaut de la société, l'abonnement existant n'en désignant aucun,")
    return [Controle("Coordonnées bancaires", True,
                     f"Aucun IBAN dans les textes de l'abonnement n° {r['abonnement']}"
                     + ("" if r.get("textes_lus") else " (ses lignes n'ont pas été lues)")
                     + f" : s'il figure sur les factures, il vient de Pennylane ({modele} ou les réglages de facturation), "
                     "que la console ne lit pas. À constater sur la première facture.", bloquant=False)]


def verifier_reponse(nature: str, corps: dict, reponse: dict | None) -> str:
    """Compare le montant hors taxes que Pennylane dit avoir créé à celui du corps envoyé."""
    lignes = corps.get("invoice_lines") or corps.get("customer_invoice_data", {}).get("invoice_lines") or []
    envoye = round(sum(float(l["raw_currency_unit_price"]) * float(l.get("quantity", 1)) for l in lignes), 2)
    donnees = (reponse or {}) if nature == "facture" else (reponse or {}).get("customer_invoice_data") or {}
    try:
        relu = round(float(donnees.get("currency_amount_before_tax")), 2)
    except (TypeError, ValueError):
        return "Montant non relu : la réponse de Pennylane ne le porte pas. À contrôler dans Pennylane."
    if abs(relu - envoye) > 0.01:
        return f"ÉCART : Pennylane a créé {_eur(relu)} hors taxes pour {_eur(envoye)} envoyés. À corriger dans Pennylane avant de valider."
    if nature != "facture":                              # le mode de finalisation créé est-il celui demandé ?
        demande, recu = (corps.get("mode") or {}).get("type"), (reponse or {}).get("mode")
        recu = recu if isinstance(recu, str) else (recu or {}).get("type")
        if recu and demande and recu != demande:
            return (f"ÉCART : montant conforme, mais Pennylane a créé l'abonnement en mode « {MODES_FINALISATION.get(recu, recu).lower()} » "
                    f"pour « {MODES_FINALISATION.get(demande, demande).lower()} » demandé. À corriger dans Pennylane.")
    if nature != "facture":
        for champ, libelles, nom in (("payment_method", LIBELLE_PAIEMENT, "le moyen de paiement"),
                                     ("payment_conditions", LIBELLE_CONDITIONS, "les conditions de paiement")):
            envoye, retenu = corps.get(champ), (reponse or {}).get(champ)
            if envoye and retenu and retenu != envoye:
                return (f"ÉCART : montant conforme, mais Pennylane a retenu {nom} « {libelles.get(retenu, retenu)} » "
                        f"pour « {libelles.get(envoye, envoye)} » demandé. À corriger dans Pennylane.")
    envoyees = corps if nature == "facture" else corps.get("customer_invoice_data") or {}
    demande, recu = envoyees.get("customer_invoice_template_id"), (donnees.get("customer_invoice_template") or {}).get("id")
    if demande and recu and int(recu) != int(demande):
        return (f"ÉCART : montant conforme, mais Pennylane a retenu le modèle de facture n° {recu} pour le n° {demande} demandé. "
                "À corriger dans Pennylane.")
    champs = ("special_mention", "pdf_invoice_free_text", "pdf_description")
    if any(k in donnees for k in champs):                # la réponse porte ces textes : les IBAN envoyés y sont-ils ?
        relus = {i for k in champs for i in ibans(donnees.get(k))}
        manquants = [i for k in champs for i in ibans(envoyees.get(k)) if i not in relus]
        if manquants:
            return (f"ÉCART : montant conforme, mais l'IBAN {iban_lisible(manquants[0])} envoyé n'est pas dans ce que Pennylane a créé. "
                    "À corriger dans Pennylane.")
    return f"Conforme : Pennylane a créé {_eur(relu)} hors taxes, montant envoyé."


def parametres_du_corps(corps: dict) -> dict:
    """Paramètres d'un abonnement tel qu'il vient d'être créé, au format de la collecte : en simulation,
    l'abonnement créé sert à son tour de modèle à la période suivante, comme dans Pennylane."""
    d = corps.get("customer_invoice_data", {})
    return {"conditions": corps.get("payment_conditions", ""), "paiement": corps.get("payment_method", ""),
            "devise": d.get("currency", ""), "langue": d.get("language", ""), "modele": d.get("customer_invoice_template_id"),
            "objet": d.get("pdf_invoice_subject", ""), "texte_libre": d.get("pdf_invoice_free_text", ""),
            "description": d.get("pdf_description", ""), "mention": d.get("special_mention", ""), "remise": None,
            "sections": d.get("invoice_line_sections", []),
            "destinataires": ((corps.get("mode") or {}).get("email_settings") or {}).get("recipients") or [],
            "lignes": [{"label": l["label"], "unit": l.get("unit", ""), "quantite": float(l.get("quantity", 1)),
                        "prix": l["raw_currency_unit_price"], "tva": l.get("vat_rate", ""), "description": l.get("description", ""),
                        "produit": l.get("product_id"), "section": l.get("section_rank"), "remise": l.get("discount"),
                        "montant_ht": round(float(l["raw_currency_unit_price"]) * float(l.get("quantity", 1)), 2)}
                       for l in d.get("invoice_lines", [])]}


def envoi_possible(controles: list[Controle]) -> bool:
    return all(c.ok for c in controles if c.bloquant)


# ---------------------------------------------------------------------------
# Journal des envois
# ---------------------------------------------------------------------------
def journal(cx: sqlite3.Connection, dossier: str | None = None, lot: str = "") -> list[dict]:
    filtre, args = ("WHERE dossier=?", (dossier,)) if dossier else ("WHERE lot=?", (lot,)) if lot else ("", ())
    return [dict(r) for r in cx.execute(f"SELECT * FROM envois {filtre} ORDER BY id DESC", args)]


def ouvrir_envoi(cx: sqlite3.Connection, bail: dict, proposition: dict, corps: dict, mode: str, nature: str = "abonnement",
                 lot: str = "") -> int:
    """Journalise la tentative AVANT l'appel : un envoi dont la réponse se perd laisse une trace."""
    cur = cx.execute("""INSERT INTO envois (horodatage, dossier, bail_id, bail_code, locataire, cle, empreinte, corps, mode, etat, auteur,
                        nature, lot) VALUES (?,?,?,?,?,?,?,?,?, 'en cours', ?, ?, ?)""",
                     (datetime.now().isoformat(timespec="seconds"), bail["dossier"], bail["id"], bail["code"],
                      bail.get("locataire", ""), cle_idempotence(bail["dossier"], bail["code"], proposition["debut"]),
                      empreinte(corps), json.dumps(corps, ensure_ascii=False, indent=2), mode, referentiel.utilisateur(), nature, lot))
    cx.commit()
    return cur.lastrowid


def clore_envoi(cx: sqlite3.Connection, envoi_id: int, etat: str, statut_http: int | None = None,
                subscription_id: int | None = None, statut_abonnement: str = "", reponse: str = "",
                facture_id: int | None = None, verification: str = "") -> None:
    cx.execute("""UPDATE envois SET etat=?, statut_http=?, subscription_id=?, statut_abonnement=?, reponse=?, facture_id=?,
                  verification=? WHERE id=?""",
               (etat, statut_http, subscription_id, statut_abonnement, reponse[:4000], facture_id, verification, envoi_id))
    cx.commit()


# ---------------------------------------------------------------------------
# Envoi
# ---------------------------------------------------------------------------
def _poster(dossier: dict, chemin: str, corps: dict, timeout: int = 60) -> tuple[str, int | None, dict | None, str]:
    """L'unique émission de la console vers Pennylane. Retourne (état, statut HTTP, réponse, texte brut).

    état : « créé » (201), « refusé » (réponse d'erreur de Pennylane : rien n'a été créé),
    « incertain » (pas de réponse : l'objet a pu être créé, à vérifier avant tout nouvel essai)."""
    jeton = jetons.lire(variable_jeton_ecriture(dossier.get("variable_jeton", "")))
    if not jeton:
        raise PermissionError("Écriture refusée : aucun jeton d'écriture pour ce dossier")
    if jeton == jetons.lire(dossier.get("variable_jeton", "")):
        raise PermissionError("Écriture refusée : le jeton d'écriture est identique au jeton de lecture")
    req = urllib.request.Request(f"{BASE_V2}{chemin}", data=json.dumps(corps).encode("utf-8"),
                                 method="POST", headers={"Authorization": f"Bearer {jeton}",
                                                         "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            brut = resp.read().decode("utf-8", "replace")
            return ("créé" if resp.status == 201 else "incertain"), resp.status, json.loads(brut), brut
    except urllib.error.HTTPError as e:                     # Pennylane a répondu par un refus : rien n'est créé
        brut = e.read().decode("utf-8", "replace")
        return ("refusé" if 400 <= e.code < 500 else "incertain"), e.code, None, brut
    except Exception as e:                                  # coupure, délai dépassé : issue inconnue
        return "incertain", None, None, f"{type(e).__name__} : {e}"


def creer_dans_pennylane(dossier: dict, corps: dict, timeout: int = 60) -> tuple[str, int | None, dict | None, str]:
    """Crée un abonnement (POST /billing_subscriptions). Le mode de finalisation du corps doit être celui réglé
    pour la société : brouillon par défaut."""
    mode = corps.get("mode") or {}
    if mode.get("type") != mode_du_dossier(dossier) or mode != corps_du_mode(
            mode.get("type"), (mode.get("email_settings") or {}).get("recipients") or ()):
        raise PermissionError("Envoi refusé : le mode de finalisation du corps n'est pas celui réglé pour la société")
    return _poster(dossier, "/billing_subscriptions", corps, timeout)


def creer_facture_dans_pennylane(dossier: dict, corps: dict, timeout: int = 60) -> tuple[str, int | None, dict | None, str]:
    """Crée une facture client en brouillon (POST /customer_invoices). Jamais une facture finalisée."""
    if corps.get("draft") is not True:
        raise PermissionError("Envoi refusé : seule une facture en brouillon est autorisée")
    return _poster(dossier, "/customer_invoices", corps, timeout)


# ---------------------------------------------------------------------------
# Contrôles d'une facture de rappel
# ---------------------------------------------------------------------------
def controler_rappel(sit: SituationBail, proposition: dict | None, dossier: dict, envois: list[dict], simulation: bool,
                     existe_deja: bool | None = None, maintenant: datetime | None = None) -> list[Controle]:
    """Contrôles préalables à la création d'une facture de rappel en brouillon.

    `existe_deja` : réponse de Pennylane à « une facture porte-t-elle déjà cette référence ? » ; None si inconnue."""
    maintenant = maintenant or datetime.now()
    c: list[Controle] = []
    if proposition is None:
        return [Controle("Révision non répercutée sur un abonnement en cours", False,
                         "Aucun rappel à facturer : il faut un abonnement en cours et une révision passée.")]
    corps, bail = proposition["corps"], sit.bail
    if simulation:
        c.append(Controle("Mode simulation", True, "Aucun appel à Pennylane : l'envoi est joué dans la base locale."))
    else:
        c.append(controle_jeton(dossier))
        synchro = dossier.get("derniere_synchro")
        frais = bool(synchro) and maintenant - datetime.fromisoformat(synchro) <= FRAICHEUR_MAX
        c.append(Controle("État Pennylane relu depuis moins de 24 heures", frais, f"Dernière collecte : {synchro or 'jamais'}"))
        c.append(Controle("Aucune facture ne porte déjà cette référence dans Pennylane", existe_deja is False,
                          f"Référence {proposition['reference']} : " + ("absente de Pennylane." if existe_deja is False else
                          "déjà présente, la facture existe." if existe_deja else "Pennylane n'a pas répondu, vérification impossible.")))
    c.append(Controle("Révision non répercutée constatée", any(e.type == "REVISION_NON_REPERCUTEE" for e in sit.ecarts),
                      f"Révision du {_fr(_d(proposition['date_revision']))}, abonnement n° {sit.courant['id'] if sit.courant else '—'} "
                      "resté à l'ancien loyer."))
    c.append(Controle("Client Pennylane identifié", isinstance(corps.get("customer_id"), int), f"customer_id = {corps.get('customer_id')}"))
    c.append(Controle("Facture créée en brouillon", corps.get("draft") is True,
                      "Brouillon imposé : la facture devra être relue et validée dans Pennylane avant tout envoi au locataire."))
    c.append(Controle("Abonnement en cours borné : le rappel est complet", proposition["borne"],
                      f"{proposition['echeances']} échéance(s), du {_fr(_d(proposition['du']))} au {_fr(_d(proposition['au']))}."
                      if proposition["borne"] else
                      "L'abonnement en cours n'a pas de terme : il continuerait à l'ancien loyer et le rappel serait incomplet. "
                      "Le borner dans Pennylane, puis actualiser."))
    c.append(Controle("Rappel strictement positif", proposition["echeances"] > 0 and proposition["ecart_par_echeance"] > 0,
                      f"{proposition['echeances']} × {_eur(proposition['ecart_par_echeance'])} = {_eur(proposition['montant_ht'])} hors taxes."
                      if proposition["ecart_par_echeance"] > 0 else
                      "Le loyer révisé est inférieur à l'ancien : c'est un avoir qu'il faut établir, à la main dans Pennylane."))
    c.append(Controle("Taux de TVA reconnu", proposition["tva_connue"],
                      f"Code Pennylane {corps['invoice_lines'][0]['vat_rate']}." if proposition["tva_connue"] else
                      f"Le taux de {bail.get('tva_pct')} % du bail n'a pas de code Pennylane connu de la console."))
    cle = cle_idempotence(bail["dossier"], bail["code"], proposition["debut"])
    deja = [e for e in envois if e["cle"] == cle and e.get("bail_id") in (None, bail.get("id"))
            and e["etat"] in ("créé", "en cours", "incertain") and not e.get("acquitte")
            and (simulation or e.get("mode") != "simulation")]
    c.append(Controle("Aucun rappel déjà envoyé pour ce bail et cette révision", not deja,
                      "Envoi n° " + ", ".join(str(e["id"]) for e in deja) + " déjà journalisé"
                      + (" : issue incertaine, vérifier dans Pennylane." if any(e["etat"] != "créé" for e in deja) else ".")
                      if deja else "Le journal ne contient aucun rappel pour cette révision."))
    return c + controles_reprise(proposition, bail)
