"""Courriers PDF d'information des locataires (révision appliquée, gelée ou en attente d'indice).

Un PDF par (bail, échéance). Le texte vient de ``config/courrier_modele.json`` ;
les chiffres viennent du moteur ``calcul`` (donc identiques au classeur).
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_JUSTIFY, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import calcul, charte
from .baux import Bail, est_gel
from .insee import Observation, charger_config
from .workbook import Saisies, Societe

log = logging.getLogger(__name__)
RACINE = Path(__file__).resolve().parent.parent
CHEMIN_MODELE = RACINE / "config" / "courrier_modele.json"

Cible = tuple[Bail, calcul.LigneRevision]


def charger_modele(chemin: Path = CHEMIN_MODELE) -> dict:
    with open(chemin, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Sélection des échéances à notifier
# ---------------------------------------------------------------------------
def selectionner(baux: list[Bail], observations: list[Observation], saisies: Saisies,
                 horizon_jours: int = 120, bail_id: str | None = None, tous: bool = False,
                 aujourdhui: date | None = None) -> list[Cible]:
    """Échéances à notifier : révision échue ou à venir dans ``horizon_jours``, dont le sort est
    connu (indice publié ou gel décidé) ou échue sans indice (courrier d'attente),
    non encore notifiée (« Courrier envoyé le » vide) et non appliquée, sauf ``tous``."""
    aujourdhui = aujourdhui or date.today()
    indices = calcul.table_indices(observations)
    limite = aujourdhui + timedelta(days=horizon_jours)
    cibles: list[Cible] = []
    for b in baux:
        if bail_id and b.id != bail_id:
            continue
        lignes = calcul.calculer(b, indices, horizon=b.date_fin or limite, aujourdhui=aujourdhui, decisions=saisies.decision)
        for l in lignes:
            cle = (b.id, l.echeance.numero)
            if l.echeance.date_revision > limite:
                continue
            if l.statut == calcul.STATUT_A_VENIR:
                continue  # ni indice ni décision : rien à dire
            if not tous and (saisies.courrier.get(cle) or str(saisies.applique.get(cle, "")).strip().lower() == "oui"):
                continue
            if l.loyer_precedent is None:
                continue  # chaîne interrompue en amont : impossible de chiffrer
            cibles.append((b, l))
    return cibles


# ---------------------------------------------------------------------------
# Génération
# ---------------------------------------------------------------------------
def _eur(x: float | None) -> str:
    if x is None:
        return "—"
    s = f"{x:,.2f}".replace(",", "\u00a0").replace(".", ",")
    return f"{s} €"


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:+.2f} %".replace(".", ",")


def _periodicite_adj(p: str) -> str:
    return {"Mensuelle": "mensuel", "Trimestrielle": "trimestriel", "Semestrielle": "semestriel", "Annuelle": "annuel"}.get(p, p.lower())


UNITE = {"Mensuelle": "mois", "Trimestrielle": "trimestre", "Semestrielle": "semestre", "Annuelle": "an"}
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


def _de_mois(d: date) -> str:
    mois = f"{MOIS[d.month - 1]} {d.year}"
    return ("d'" if mois[0] in "ao" else "de ") + mois


def montants_echeance(bail: Bail, loyer_annuel: float | None) -> dict[str, float | None]:
    """Ce que paie le locataire à chaque échéance : loyer, provision sur charges, TVA, total TTC."""
    if loyer_annuel is None:
        return {"loyer": None, "charges": None, "tva": None, "ttc": None}
    n = bail.echeances_par_an
    loyer, charges = round(loyer_annuel / n, 2), round((bail.charges_annuelles_ht or 0) / n, 2)
    tva = round((loyer + charges) * (bail.tva_pct or 0) / 100, 2)
    return {"loyer": loyer, "charges": charges, "tva": tva, "ttc": round(loyer + charges + tva, 2)}


def valeurs_courrier(societe: Societe, bail: Bail, l: calcul.LigneRevision) -> dict[str, str]:
    cfg = charger_config()["series"].get(bail.indice, {})
    n = bail.echeances_par_an
    nouveau = l.loyer_retenu if not est_gel(l.decision) else l.loyer_precedent
    avant, apres = montants_echeance(bail, l.loyer_precedent), montants_echeance(bail, nouveau)
    return {
        "unite": UNITE.get(bail.periodicite_facturation, "échéance"),
        "de_mois_revision": _de_mois(l.echeance.date_revision),
        "mois_revision": f"{MOIS[l.echeance.date_revision.month - 1]} {l.echeance.date_revision.year}",
        "total_ttc_precedent": _eur(avant["ttc"]), "total_ttc_nouveau": _eur(apres["ttc"]),
        "locataire": bail.locataire, "local": bail.local, "indice": bail.indice,
        "indice_libelle": cfg.get("libelle", bail.indice).split(" - ")[0], "idbank": cfg.get("idbank", ""),
        "trimestre_reference": l.echeance.trimestre_reference, "valeur_reference": f"{l.indice_reference:g}".replace(".", ",") if l.indice_reference else "non publié",
        "trimestre_precedent": l.trimestre_precedent_effectif, "valeur_precedente": f"{l.indice_precedent:g}".replace(".", ",") if l.indice_precedent else "—",
        "coefficient": f"{l.coefficient:.6f}".replace(".", ",") if l.coefficient else "—",
        "loyer_precedent_annuel": _eur(l.loyer_precedent), "loyer_nouveau_annuel": _eur(nouveau),
        "loyer_precedent_echeance": _eur(l.loyer_precedent / n if l.loyer_precedent is not None else None),
        "loyer_nouveau_echeance": _eur(nouveau / n if nouveau is not None else None),
        "periodicite": _periodicite_adj(bail.periodicite_facturation), "variation_pct": _pct(l.variation_pct),
        "date_revision": f"{l.echeance.date_revision:%d/%m/%Y}", "date_effet_bail": f"{bail.date_effet:%d/%m/%Y}",
        "plafond": f"{bail.plafond_annuel_pct:g} % du loyer antérieur à chaque révision".replace(".", ",") if bail.plafond_annuel_pct is not None else "",
        "bailleur": societe.nom, "signataire": societe.signataire or societe.nom, "qualite": societe.qualite_signataire,
    }


def _styles(k: float = 1.0):
    """Styles du courrier, pris dans la charte : texte en encre, titres et objet en marine, notes en gris.
    `k` réduit tailles et interlignes d'un même facteur, pour faire tenir le courrier sur une page."""
    base = ParagraphStyle("base", parent=charte.CORPS, alignment=TA_JUSTIFY)
    styles = {
        "base": base,
        "droite": ParagraphStyle("droite", parent=charte.CORPS, alignment=TA_RIGHT),
        "entete": ParagraphStyle("entete", parent=charte.TITRE_2, spaceBefore=0, spaceAfter=1),
        "petit": ParagraphStyle("petit", parent=charte.LEGENDE, spaceAfter=7),
        "objet": ParagraphStyle("objet", parent=charte.CORPS, fontName=charte.GRAS, textColor=charte.MARINE, spaceBefore=6, spaceAfter=3),
        "demo": charte.DEMO,
    }
    if k == 1:
        return styles
    return {nom: ParagraphStyle(nom + "-k", parent=st, fontSize=st.fontSize * k, leading=st.leading * k,
                                spaceAfter=st.spaceAfter * k, spaceBefore=st.spaceBefore * k) for nom, st in styles.items()}


def _xml(texte) -> str:
    """Texte saisi (raison sociale, locataire, adresse) vers le balisage des paragraphes : rien n'y est interprété."""
    return escape(str(texte or ""))


def _nl(texte: str) -> str:
    return _xml(texte).replace("\n", "<br/>")


def _a_regler(v: dict, bail: Bail, gel: bool, attente: bool) -> tuple[str, str, str]:
    """L'encadré qui ouvre le courrier : le montant TTC à mettre en paiement, et lui seul. Aucun montant hors taxes n'y
    figure : c'est là que le locataire prend le chiffre de son virement."""
    montant = v["total_ttc_precedent" if attente else "total_ttc_nouveau"]
    compris = ["loyer"] + (["provision sur charges"] if bail.charges_annuelles_ht else []) + (["TVA"] if bail.tva_pct else [])
    detail = (", ".join(compris[:-1]) + " et " + compris[-1] + " compris") if len(compris) > 1 else "loyer seul"
    quand = ("montant inchangé, à titre provisoire" if attente else "montant inchangé" if gel else f"à compter de l'échéance {v['de_mois_revision']}")
    return "Montant à mettre en paiement", f"{montant} TTC par {v['unite']}", f"{detail[0].upper()}{detail[1:]}, {quand}."


ECHELLES = (1.0, 0.96, 0.92, 0.88, 0.84, 0.8)   # 10 pt au départ, jamais sous 8 pt


def generer_un(societe: Societe, bail: Bail, l: calcul.LigneRevision, chemin: Path, modele: dict | None = None,
               aujourdhui: date | None = None, depot: dict | None = None) -> Path:
    """Le courrier d'une révision, sur une seule page : s'il déborde, il est recomposé un peu plus petit, jusqu'à
    tenir. À la plus petite échelle, il sort tel quel, sur deux pages s'il le faut.

    `depot` : ce que la révision change au dépôt de garantie ({mois, apres, ecart}), si le bail le réajuste."""
    modele = modele or charger_modele()
    aujourdhui = aujourdhui or date.today()
    for k in ECHELLES:
        if _composer(societe, bail, l, chemin, modele, aujourdhui, k, depot) <= 1:
            break
    return chemin


def _composer(societe: Societe, bail: Bail, l: calcul.LigneRevision, chemin: Path, modele: dict, aujourdhui: date, k: float,
              depot: dict | None = None) -> int:
    """Compose le courrier à l'échelle `k` et retourne son nombre de pages."""
    v = valeurs_courrier(societe, bail, l)
    st = _styles(k)
    gel = est_gel(l.decision)
    attente = (not gel) and l.loyer_retenu is None

    doc = SimpleDocTemplate(str(chemin), pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
                            title=f"Révision de loyer – {bail.local}", author=societe.nom)
    vx = {**v, **{k: _xml(v[k]) for k in ("locataire", "local", "bailleur", "signataire", "qualite") if k in v}}   # dans un paragraphe
    mention = modele["mention_bas_de_page"].format(**v)
    largeur_texte = A4[0] - 44 * mm - 12                 # largeur utile : la page, ses marges, le retrait du cadre

    def _pied(canvas, _doc):
        largeur = largeur_texte - (18 * mm if _doc.page > 1 else 0)
        texte = mention
        while canvas.stringWidth(texte, charte.NORMAL, 7.5) > largeur and len(texte) > 10:
            texte = texte[:-4] + "…"
        charte.pied(canvas, texte, A4[0], 22 * mm + 6, _doc.page if _doc.page > 1 else None)
    el = []
    if societe.demo:
        el += [Paragraph("DOCUMENT DE DÉMONSTRATION – VALEURS FICTIVES", st["demo"]), Spacer(1, 4 * mm * k)]
    el += [Paragraph(f"<b>{_xml(societe.nom)}</b>", st["entete"])]
    if societe.adresse:
        el.append(Paragraph(_nl(societe.adresse), st["base"]))
    if societe.siren:
        el.append(Paragraph(f"SIREN {_xml(societe.siren)}", st["petit"]))
    el += [Spacer(1, 8 * mm * k),
           Paragraph(f"<b>{_xml(bail.locataire)}</b><br/>{_nl(bail.adresse_courrier)}", st["droite"]),
           Spacer(1, 6 * mm * k),
           Paragraph(f"{_xml(societe.ville_signature) + ', ' if societe.ville_signature else ''}le {aujourdhui:%d/%m/%Y}", st["droite"]),
           Spacer(1, 4 * mm * k)]
    objet = modele["objet_gel" if gel else "objet_attente" if attente else "objet_application"].format(**vx)
    el += [Paragraph(f"Objet : {objet}", st["objet"]),
           Paragraph(f"Bail du {v['date_effet_bail']} – locaux : {_xml(bail.local)}", st["petit"]),
           Spacer(1, 2 * mm * k), charte.montant_a_regler(*_a_regler(v, bail, gel, attente), largeur_texte, k),
           Spacer(1, 5 * mm * k), Paragraph(modele["intro"], st["base"])]
    if gel:
        paras = list(modele["gel"])
        if l.decision.endswith("rattrapage possible") or bail.methode == "Base fixe":
            paras.append(modele["gel_rattrapage"])
    elif attente:
        paras = list(modele["attente"])
    else:
        paras = list(modele["application"])
        avant_ttc, apres_ttc = (montants_echeance(bail, x)["ttc"] for x in (l.loyer_precedent, l.loyer_retenu))
        if avant_ttc != apres_ttc and modele.get("virement"):      # juste sous l'encadré, avant tout montant hors taxes
            suite = modele.get("rappel_baisse" if apres_ttc < avant_ttc else "rappel_hausse", "")
            paras.append(modele["virement"] + (" " + suite if suite else ""))
    for ptxt in paras:
        el.append(Paragraph(ptxt.format(**vx), st["base"]))

    if not attente:
        # tableaux de la charte : en-tête marine, un filet sous chaque ligne, total sous un filet marine, sans fond
        cadre = lambda t, entete=True, total=False: t.setStyle(TableStyle([
            *charte.style_tableau(entete, total, 9 * k, interligne=3.5 * k), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            *([("LINEABOVE", (0, 0), (-1, 0), 0.5, charte.GRAPHITE)] if not entete else [])]))
        # 1. le calcul de l'indice
        calc = [[f"Indice {v['indice']} du {v['trimestre_reference']}", v["valeur_reference"]],
                [f"Indice {v['indice']} du {v['trimestre_precedent']}", v["valeur_precedente"]],
                ["Variation de l'indice", f"{(l.coefficient - 1) * 100:+.2f} %".replace(".", ",") if l.coefficient else "—"]]
        t = Table(calc, colWidths=[largeur_texte * 0.7, largeur_texte * 0.3], hAlign="LEFT")
        cadre(t, entete=False)
        el += [Spacer(1, 1 * mm * k), Paragraph(modele["titre_detail"], st["objet"])]
        if not gel:
            plafonne = bail.plafond_annuel_pct is not None and l.loyer_brut is not None and l.loyer_retenu < l.loyer_brut
            el.append(Paragraph((modele["loyer_ht"] + (" " + modele["application_plafond"] if plafonne else "")).format(**vx), st["petit"]))
        el += [t, Spacer(1, 4 * mm * k)]
        # 2. ce qui change pour le locataire : annuel, puis chaque échéance, jusqu'au montant TTC à régler
        u = v["unite"]
        apres = montants_echeance(bail, l.loyer_precedent if gel else l.loyer_retenu)
        titre_col = ParagraphStyle("tc", parent=charte.ENTETE_DROITE, fontSize=9 * k, leading=11 * k, textColor=charte.MARINE)
        # une seule colonne de montants, ceux qui s'appliquent : l'ancien montant à régler n'est cité nulle part,
        # pour qu'il ne soit pas repris par erreur dans un virement
        tab = [["", Paragraph("Loyer maintenu" if gel else "À compter " + v["de_mois_revision"], titre_col)],
               ["Loyer annuel hors taxes", v["loyer_nouveau_annuel"]],
               [f"Loyer hors taxes, par {u}", _eur(apres["loyer"])]]
        if bail.charges_annuelles_ht:
            tab.append([f"Provision sur charges hors taxes, par {u}", _eur(apres["charges"])])
        tab += [[f"TVA à {bail.tva_pct:g} %, par {u}".replace(".", ","), _eur(apres["tva"])],
                [f"MONTANT À METTRE EN PAIEMENT, TTC, par {u}", _eur(apres["ttc"])]]
        t = Table(tab, colWidths=[largeur_texte * 0.64, largeur_texte * 0.36], hAlign="LEFT")
        cadre(t, total=True)
        # les lignes hors taxes en gris, le montant à régler sur fond marine : l'œil ne peut en retenir qu'un
        t.setStyle(TableStyle([("TEXTCOLOR", (0, 1), (-1, -2), charte.GRIS), ("BACKGROUND", (0, 0), (-1, 0), charte.PAPIER),
                               ("BACKGROUND", (0, -1), (-1, -1), charte.MARINE), ("TEXTCOLOR", (0, -1), (-1, -1), charte.BLANC),
                               ("FONTSIZE", (0, -1), (-1, -1), 10.5 * k), ("TOPPADDING", (0, -1), (-1, -1), 6 * k),
                               ("BOTTOMPADDING", (0, -1), (-1, -1), 7 * k)]))
        el += [t, Spacer(1, 5 * mm * k)]
        if depot and not gel and modele.get("depot_hausse"):
            # seul le montant à verser ou à restituer est chiffré : l'ancien dépôt n'est pas cité, pour éviter une confusion
            texte = modele["depot_hausse" if depot["ecart"] > 0 else "depot_baisse"]
            el.append(Paragraph(texte.format(mois=f"{float(depot['mois']):g}".replace(".", ","), depot_nouveau=_eur(depot["apres"]),
                                             depot_ecart=_eur(abs(depot["ecart"]))), st["base"]))
    el += [Paragraph(modele["cloture"], st["base"]), Spacer(1, 8 * mm * k),
           Paragraph(f"{vx['signataire']}<br/>{vx['qualite']}, {_xml(societe.nom)}", st["droite"])]
    chemin.parent.mkdir(parents=True, exist_ok=True)
    doc.build(el, onFirstPage=_pied, onLaterPages=_pied)
    return doc.page


def generer(societe: Societe, cibles: list[Cible], dossier: Path, aujourdhui: date | None = None) -> list[Path]:
    modele = charger_modele()
    chemins = []
    for b, l in cibles:
        nature = "gel" if est_gel(l.decision) else "attente_indice" if l.loyer_retenu is None else "revision"
        nom = f"{_slug(b.id)}_{l.echeance.date_revision:%Y-%m-%d}_{nature}_{_slug(b.locataire)[:30]}.pdf"
        chemins.append(generer_un(societe, b, l, dossier / nom, modele, aujourdhui))
    return chemins


def marquer_envoyes(chemin_classeur: Path, cibles: list[Cible], aujourdhui: date | None = None) -> int:
    """Inscrit la date du jour dans « Courrier envoyé le » pour les échéances notifiées (avec sauvegarde)."""
    from .workbook import ecrire_cellules_revisions
    aujourdhui = aujourdhui or date.today()
    return ecrire_cellules_revisions(chemin_classeur, {(b.id, l.echeance.numero): aujourdhui for b, l in cibles}, "Courrier envoyé le")


def _slug(s: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in s).strip("_")
