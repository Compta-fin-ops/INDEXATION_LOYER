"""Éditions de la console : état annuel des révisions d'une société, situation des loyers remise au gérant, en PDF et en Excel."""
from __future__ import annotations

import io
from xml.sax.saxutils import escape
from datetime import date, timedelta

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from indexation_loyer import charte
from indexation_loyer.baux import est_gel

from . import garantie


def _xml(texte) -> str:
    """Texte saisi ou lu dans Pennylane vers le balisage des paragraphes : rien n'y est interprété."""
    return escape(str(texte or ""))


def _signe(x: float) -> str:
    """Montant précédé de son signe : un écart s'écrit toujours avec + ou −."""
    return ("+" if x > 0.005 else "−" if x < -0.005 else "") + _eur(abs(x))


def _eur(x) -> str:
    return "—" if x is None else f"{x:,.2f}".replace(",", " ").replace(".", ",") + " €"


def _nb(x, decimales: int = 2) -> str:
    return "—" if x is None else f"{x:.{decimales}f}".replace(".", ",").rstrip("0").rstrip(",") if decimales > 2 else f"{x:g}".replace(".", ",")


def lignes_etat(baux: list[dict], annee: int, aujourdhui: date | None = None) -> list[dict]:
    """Une ligne par bail : la révision tombée dans l'année, s'il y en a une, et le loyer en fin d'année.

    `baux` : [{bail (ligne de la table), revisions (LigneRevision), decisions {numero: ligne}}]."""
    fin = date(annee, 12, 31)
    sortie = []
    for x in baux:
        b, revs = x["bail"], x["revisions"]
        dans_l_annee = [l for l in revs if l.echeance.date_revision.year == annee]
        avant_fin = [l for l in revs if l.echeance.date_revision <= fin and l.loyer_retenu is not None]
        depart = b.get("reprise_loyer_annuel") if b.get("reprise_date") else b.get("loyer_initial_annuel")
        loyer_fin = b["convenu"]["loyer"] if b.get("convenu") else avant_fin[-1].loyer_retenu if avant_fin else depart
        l = dans_l_annee[-1] if dans_l_annee else None
        dec = x["decisions"].get(l.echeance.numero, {}) if l else {}
        if l is None:
            nature = "Loyer convenu, hors indexation" if b.get("convenu") else "Pas de révision dans l'année"
        elif est_gel(l.decision):
            nature = "Gelée" + (", rattrapage possible" if l.decision.endswith("rattrapage possible") else ", sans rattrapage")
        elif l.loyer_retenu is None:
            nature = "Indice non publié"
        elif aujourdhui and l.echeance.date_revision > aujourdhui:
            nature = "À venir, indice publié"
        elif l.loyer_brut is not None and l.loyer_retenu < l.loyer_brut:
            nature = "Appliquée, plafonnée"
        else:
            nature = "Appliquée"
        # le commentaire n'est repris que pour un gel, dont il est le motif : une note de travail n'a pas sa place ici
        sortie.append({"bail": b, "l": l, "nature": nature,
                       "commentaire": (dec.get("commentaire") or "") if l and est_gel(l.decision) else "",
                       "courrier_le": dec.get("courrier_le"), "loyer_fin": loyer_fin,
                       # validation du bailleur : la date va au client ; l'auteur et le commentaire restent au cabinet (Excel)
                       "valide_le": dec.get("valide_le"), "valide_par": dec.get("valide_par") or "",
                       "validation_commentaire": (dec.get("commentaire") or "") if dec.get("valide_le") else "",
                       "loyer_debut": (l.loyer_precedent if l else loyer_fin)})
    return sortie


def etat_annuel(societe: dict, baux: list[dict], annee: int, aujourdhui: date, fictif: bool = False) -> bytes:
    """PDF paysage : les révisions de loyer d'une société sur une année civile."""
    lignes = lignes_etat(baux, annee, aujourdhui)
    ss = getSampleStyleSheet()
    base = ParagraphStyle("b", parent=charte.CELLULE, fontSize=8, leading=10.5)
    petit = ParagraphStyle("p", parent=base, fontSize=7, leading=9.5, textColor=charte.GRIS)
    droite = ParagraphStyle("d", parent=base, alignment=2)
    gras_droite = ParagraphStyle("gd", parent=droite, fontName=charte.CHIFFRES_GRAS)
    titre = ParagraphStyle("t", parent=charte.TITRE_1, spaceAfter=2)
    sous_titre = ParagraphStyle("st", parent=charte.CORPS, textColor=charte.GRIS, spaceAfter=8)
    tampon = io.BytesIO()
    doc = SimpleDocTemplate(tampon, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=f"Révisions de loyer {annee} – {societe['nom']}", author=societe["nom"])
    el = []
    if fictif:
        el.append(Paragraph("DOCUMENT DE DÉMONSTRATION – VALEURS FICTIVES",
                            charte.DEMO))
    if charte.logo():                                    # document remis par le cabinet à son client
        el += [charte.logo(), Spacer(1, 7 * mm)]
    el += [Paragraph(f"Révisions de loyer de l'année {annee}", titre),
           Paragraph(f"<b>{_xml(societe['nom'])}</b>" + (f" · SIREN {_xml(societe['siren'])}" if societe.get("siren") else "")
                     + f" · état établi le {aujourdhui:%d/%m/%Y}", base), Spacer(1, 5 * mm)]
    entete = ["Bail", "Locataire et local", "Révision", "Indice de référence", "Indice précédent", "Coefficient",
              "Loyer annuel HT avant", "Loyer annuel HT après", "Variation", "Suite donnée"]
    corps = [[Paragraph(t, charte.ENTETE_DENSE) for t in entete]]
    total_debut = total_fin = 0.0
    for x in lignes:
        b, l = x["bail"], x["l"]
        suite = x["nature"] + (f"<br/><font color='#666a6d'>{_xml(x['commentaire'])}</font>" if x["commentaire"] else "") + (
            f"<br/><font color='#666a6d'>validée par le bailleur le {date.fromisoformat(x['valide_le']):%d/%m/%Y}</font>" if x["valide_le"] else "") + (
            f"<br/><font color='#666a6d'>courrier du {date.fromisoformat(x['courrier_le']):%d/%m/%Y}</font>" if x["courrier_le"] else "")
        apres = None if l is None else (l.loyer_precedent if est_gel(l.decision) else l.loyer_retenu)
        corps.append([
            Paragraph(f"<b>{_xml(b['code'])}</b>", base),
            Paragraph(f"{_xml(b.get('locataire'))}<br/><font color='#666a6d'>{_xml(b.get('local'))}</font>", base),
            Paragraph(f"{l.echeance.date_revision:%d/%m/%Y}" if l else "—", base),
            Paragraph(f"{b.get('indice')} {l.echeance.trimestre_reference}<br/>{_nb(l.indice_reference)}" if l else "—", base),
            Paragraph(f"{l.trimestre_precedent_effectif}<br/>{_nb(l.indice_precedent)}" if l else "—", base),
            Paragraph(f"{l.coefficient:.5f}".replace(".", ",") if l and l.coefficient else "—", droite),
            Paragraph(_eur(x["loyer_debut"]), droite),
            Paragraph(_eur(apres if l else x["loyer_fin"]), gras_droite),
            Paragraph(f"{l.variation_pct * 100:+.2f} %".replace(".", ",") if l and l.variation_pct is not None and not est_gel(l.decision) else "—", droite),
            Paragraph(suite, base)])
        total_debut += x["loyer_debut"] or 0
        total_fin += (x["loyer_fin"] or 0)
    corps.append([Paragraph("<b>Total</b>", base), Paragraph(f"{len(lignes)} bail/baux", base), "", "", "", "",
                  Paragraph(_eur(total_debut), gras_droite), Paragraph(_eur(total_fin), gras_droite),
                  Paragraph(f"{(total_fin / total_debut - 1) * 100:+.2f} %".replace(".", ",") if total_debut else "—", droite), ""])
    tableau = Table(corps, colWidths=[14 * mm, 59 * mm, 23 * mm, 27 * mm, 22 * mm, 19 * mm, 27 * mm, 27 * mm, 17 * mm, 34 * mm], repeatRows=1)
    tableau.setStyle(TableStyle(charte.style_tableau(True, True, 8, 4)))
    el += [tableau, Spacer(1, 4 * mm),
           Paragraph("Loyers annuels hors taxes et hors charges. « Avant » : loyer en vigueur avant la révision de l'année, ou loyer de l'année "
                     "en l'absence de révision. Le total « après » additionne les loyers en vigueur au 31 décembre. Indices publiés par l'INSEE. "
                     "Document d'information ; seules les stipulations de chaque bail font foi.", petit)]

    def pied(canvas, d):
        charte.pied(canvas, f"{societe['nom']} – révisions de loyer {annee}", landscape(A4)[0], 14 * mm + 6, d.page)
    def suite(canvas, d):
        charte.entete_suite(canvas, f"Révisions de loyer {annee} – {societe['nom']}", *landscape(A4), 14 * mm + 6)
        pied(canvas, d)

    doc.build(el, onFirstPage=pied, onLaterPages=suite)
    return tampon.getvalue()


# ---------------------------------------------------------------------------
# Situation des loyers à date, pour décision du bailleur
# ---------------------------------------------------------------------------
HORIZON_SITUATION_JOURS = 365      # révisions passées et à venir retenues dans la situation remise au gérant


def lignes_situation(baux: list[dict], aujourdhui: date, horizon_jours: int = HORIZON_SITUATION_JOURS) -> dict[str, list[dict]]:
    """Quatre groupes pour la situation remise au gérant, chacun daté par la date de réindexation :
    « revises » (révisions des douze derniers mois, ancien et nouveau loyer), « connus » (à venir, indice publié),
    « attente » (indice pas encore publié, échéance passée ou à venir), « autres » (aucune révision dans la fenêtre).

    `baux` : [{bail (ligne avec ses champs calculés), revisions (LigneRevision, vide si le bail n'est pas calculé)}]."""
    debut, fin = aujourdhui - timedelta(days=horizon_jours), aujourdhui + timedelta(days=horizon_jours)
    groupes: dict[str, list[dict]] = {"revises": [], "connus": [], "attente": [], "autres": []}

    def ligne(b: dict, l) -> dict:
        return {"bail": b, "date": l.echeance.date_revision, "indice": b.get("indice") or "", "trimestre": l.echeance.trimestre_reference,
                "valeur": l.indice_reference, "precedent": l.trimestre_precedent_effectif, "valeur_precedente": l.indice_precedent,
                "avant": l.loyer_precedent, "apres": l.loyer_retenu, "gel": est_gel(l.decision),
                "plafonne": l.loyer_brut is not None and l.loyer_retenu is not None and l.loyer_retenu < l.loyer_brut and not est_gel(l.decision),
                "retard": l.echeance.date_revision <= aujourdhui}

    for x in baux:
        b, revs = x["bail"], x["revisions"]
        avant = len(groupes["revises"]) + len(groupes["connus"]) + len(groupes["attente"])
        passees = [l for l in revs if debut < l.echeance.date_revision <= aujourdhui]
        faites = [l for l in passees if l.loyer_retenu is not None]
        if faites:
            groupes["revises"].append(ligne(b, faites[-1]))
        for l in passees:                                # révision échue dont l'indice n'est pas encore publié
            if l.loyer_retenu is None and not est_gel(l.decision):
                groupes["attente"].append(ligne(b, l))
        prochaine = next((l for l in revs if aujourdhui < l.echeance.date_revision <= fin), None)
        if prochaine is not None:
            groupes["connus" if prochaine.loyer_retenu is not None else "attente"].append(ligne(b, prochaine))
        if len(groupes["revises"]) + len(groupes["connus"]) + len(groupes["attente"]) == avant:
            groupes["autres"].append({"bail": b, "loyer": b.get("loyer_attendu_annuel"),
                                      "prochaine": b.get("date_prochaine_revision")})
    for g in ("revises", "connus", "attente"):
        groupes[g].sort(key=lambda l: (l["date"], l["bail"].get("code") or ""))
    return groupes


def situation_loyers(societe: dict, groupes: dict[str, list[dict]], aujourdhui: date, fictif: bool = False) -> bytes:
    """PDF paysage remis au gérant, pour information : loyers révisés, révisions à venir avec ou sans indice publié."""
    ss = getSampleStyleSheet()
    base = ParagraphStyle("b", parent=charte.CELLULE, fontSize=8, leading=10.5)
    petit = ParagraphStyle("p", parent=base, fontSize=7, leading=9.5, textColor=charte.GRIS)
    droite = ParagraphStyle("d", parent=base, alignment=2)
    gras_droite = ParagraphStyle("gd", parent=droite, fontName=charte.CHIFFRES_GRAS)
    titre = ParagraphStyle("t", parent=charte.TITRE_1, spaceAfter=2)
    sous_titre = ParagraphStyle("st", parent=charte.CORPS, textColor=charte.GRIS, spaceAfter=8)
    section = ParagraphStyle("s", parent=charte.TITRE_2, fontSize=11, leading=14, spaceBefore=12, spaceAfter=5, keepWithNext=1)

    largeur = landscape(A4)[0]
    tampon = io.BytesIO()
    doc = SimpleDocTemplate(tampon, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=f"Situation des loyers – {societe['nom']}", author=societe["nom"])
    style = TableStyle(charte.style_tableau(True, False, 8, 4))
    en = lambda titres: [Paragraph(t, charte.ENTETE_DENSE) for t in titres]
    bail = lambda b: [Paragraph(f"<b>{_xml(b['code'])}</b>", base),
                      Paragraph(f"{_xml(b.get('locataire'))}<br/><font color='#666a6d'>{_xml(b.get('local'))}</font>", base)]
    pct = lambda v: "—" if v is None else f"{v * 100:+.2f} %".replace(".", ",")
    sens = lambda v: None if not v or abs(v) < 0.00005 else v > 0      # une hausse de loyer est favorable au bailleur
    tri = lambda t: (t or "").replace("-", " ")
    indice = lambda l: (f"{l['indice']} {tri(l['trimestre'])} : {_nb(l['valeur'])}<br/>"
                        f"<font color='#666a6d'>contre {tri(l['precedent'])} : {_nb(l['valeur_precedente'])}</font>")

    def tableau_variations(lignes: list[dict], total: str) -> Table:
        corps = [en(["Bail", "Locataire et local", "Réindexation au", "Indice", "Ancien loyer", "Nouveau loyer", "Variation",
                     "Écart annuel", "Observation"])]
        total_avant = total_apres = 0.0
        for l in lignes:
            variation = l["apres"] / l["avant"] - 1 if l["apres"] is not None and l["avant"] else None
            observation = "Gel décidé : loyer maintenu" if l["gel"] else "Hausse plafonnée par le bail" if l["plafonne"] else (
                "Baisse de l'indice" if variation is not None and variation < 0 else "")
            corps.append([*bail(l["bail"]), Paragraph(f"<b>{l['date']:%d/%m/%Y}</b>", base), Paragraph(indice(l), base),
                          Paragraph(_eur(l["avant"]), droite), Paragraph(_eur(l["apres"]), gras_droite),
                          Paragraph(charte.ecart(pct(variation).replace("-", "−"), sens(variation)), droite),
                          Paragraph(charte.ecart(_signe(l["apres"] - l["avant"]), sens(l["apres"] - l["avant"]))
                                    if l["apres"] is not None and l["avant"] is not None else "—", droite),
                          Paragraph(observation, petit)])
            total_avant += l["avant"] or 0
            total_apres += l["apres"] or 0
        corps.append([Paragraph("<b>Total</b>", base), "", "", "", Paragraph(_eur(total_avant), gras_droite),
                      Paragraph(_eur(total_apres), gras_droite), Paragraph(pct(total_apres / total_avant - 1) if total_avant else "—", droite),
                      Paragraph(_eur(total_apres - total_avant), gras_droite), Paragraph(total, petit)])
        t = Table(corps, colWidths=[13 * mm, 62 * mm, 22 * mm, 42 * mm, 26 * mm, 26 * mm, 17 * mm, 24 * mm, 37 * mm], repeatRows=1)
        t.setStyle(style)
        t.setStyle(TableStyle(charte.style_tableau(True, True, 8, 4)))
        return t

    el = []
    if fictif:
        el.append(Paragraph("DOCUMENT DE DÉMONSTRATION – VALEURS FICTIVES",
                            charte.DEMO))
    if charte.logo():                                    # document remis par le cabinet à son client
        el += [charte.logo(), Spacer(1, 7 * mm)]
    el += [Paragraph(f"Situation des loyers au {aujourdhui:%d/%m/%Y}", titre),
           Paragraph(f"<b>{_xml(societe['nom'])}</b>" + (f" · SIREN {_xml(societe['siren'])}" if societe.get("siren") else "")
                     + " · loyers annuels hors taxes et hors charges · document d'information", base)]

    nb = lambda n: f"{n} bail" if n == 1 else f"{n} baux"
    el += [charte.synthese([("Réindexés depuis douze mois", nb(len(groupes["revises"]))),
                            ("À venir, indice publié", nb(len(groupes["connus"]))),
                            ("En attente d'indice", nb(len(groupes["attente"])))], largeur - 28 * mm - 12), Spacer(1, 2 * mm)]
    el.append(Paragraph(f"1. Loyers réindexés au cours des douze derniers mois : {len(groupes['revises'])}", section))
    el.append(tableau_variations(groupes["revises"], "loyers en vigueur") if groupes["revises"] else Paragraph("Aucun.", base))

    el.append(Paragraph(f"2. Réindexations à venir, indice publié : {len(groupes['connus'])}", section))
    el.append(tableau_variations(groupes["connus"], "après ces réindexations") if groupes["connus"] else Paragraph("Aucune.", base))

    el.append(Paragraph(f"3. Réindexations dont l'indice n'est pas encore publié : {len(groupes['attente'])}", section))
    if groupes["attente"]:
        corps = [en(["Bail", "Locataire et local", "Réindexation au", "Indice attendu", "Loyer en cours", "Situation"])]
        for l in groupes["attente"]:
            situation = ("<b>Date dépassée.</b> Le loyer en cours reste facturé à titre provisoire ; un rappel sera dû à la publication."
                         if l["retard"] else "Nouveau loyer calculé dès la publication de l'indice.")
            corps.append([*bail(l["bail"]), Paragraph(f"<b>{l['date']:%d/%m/%Y}</b>", base),
                          Paragraph(f"{l['indice']} {tri(l['trimestre'])}", base), Paragraph(_eur(l["avant"]), droite), Paragraph(situation, base)])
        t = Table(corps, colWidths=[13 * mm, 70 * mm, 24 * mm, 32 * mm, 28 * mm, 102 * mm], repeatRows=1)
        t.setStyle(style)
        el.append(t)
    else:
        el.append(Paragraph("Aucune.", base))

    if groupes["autres"]:
        el.append(Paragraph(f"4. Autres baux : {len(groupes['autres'])}", section))
        corps = [en(["Bail", "Locataire et local", "Loyer en cours", "Prochaine réindexation"])]
        for x in groupes["autres"]:
            prochaine = date.fromisoformat(str(x["prochaine"])[:10]).strftime("%d/%m/%Y") if x["prochaine"] else (
                "loyer convenu, hors indexation" if x["bail"].get("convenu") else "loyer fixe, sans indexation" if x["bail"].get("indice") == "Sans indexation" else "non déterminée")
            corps.append([*bail(x["bail"]), Paragraph(_eur(x["loyer"]), droite), Paragraph(prochaine, base)])
        t = Table(corps, colWidths=[13 * mm, 100 * mm, 30 * mm, 126 * mm], repeatRows=1)
        t.setStyle(style)
        el.append(t)

    depots = [(x["bail"], garantie.situation(x["bail"])) for x in [*groupes["revises"], *groupes["connus"], *groupes["attente"], *groupes["autres"]]]
    vus, depots_uniques = set(), []
    for b, s in depots:                                  # un bail peut figurer dans deux groupes
        if s and b.get("id", b.get("code")) not in vus:
            vus.add(b.get("id", b.get("code")))
            depots_uniques.append((b, s))
    if depots_uniques:
        depots_uniques.sort(key=lambda x: x[0].get("code") or "")
        el.append(Paragraph(f"5. Dépôts de garantie : {len(depots_uniques)}", section))
        corps = [en(["Bail", "Locataire et local", "Prévu au bail", "Règle", "Détenu", "Dû au loyer en vigueur", "À appeler ou à restituer",
                     "Prochaine révision"])]
        for b, s in depots_uniques:
            ecart = ("—" if s["ecart"] is None else "" if not s["ecart"] else
                     charte.ecart(("complément " if s["ecart"] > 0 else "à restituer ") + _eur(abs(s["ecart"])), False))
            prochain = (f"au {date.fromisoformat(s['prochain']['date']):%d/%m/%Y} : porté à {_eur(s['prochain']['du'])}"
                        if s["prochain"] else "")
            corps.append([*bail(b), Paragraph(garantie.mois_lisible(s["mois"]), base),
                          Paragraph({"non": "fixe", "hausse": "à la hausse", "hausse_baisse": "hausse et baisse"}.get(s["regle"], s["regle"]), base),
                          Paragraph(_eur(s["detenu"]) if s["detenu"] is not None else "non renseigné", droite),
                          Paragraph(_eur(s["du"]), gras_droite), Paragraph(ecart, droite), Paragraph(prochain, petit)])
        t = Table(corps, colWidths=[13 * mm, 70 * mm, 22 * mm, 24 * mm, 26 * mm, 30 * mm, 36 * mm, 48 * mm], repeatRows=1)
        t.setStyle(style)
        el.append(t)

    el += [Spacer(1, 5 * mm),
           Paragraph("Indices publiés par l'INSEE. Document d'information établi d'après les paramètres de chaque bail ; "
                     "seules les stipulations du bail font foi.", petit)]

    def pied(canvas, d):
        charte.pied(canvas, f"{societe['nom']} – situation des loyers au {aujourdhui:%d/%m/%Y}", largeur, 14 * mm + 6, d.page)
    def suite(canvas, d):
        charte.entete_suite(canvas, f"Situation des loyers au {aujourdhui:%d/%m/%Y} – {societe['nom']}", *landscape(A4), 14 * mm + 6)
        pied(canvas, d)

    doc.build(el, onFirstPage=pied, onLaterPages=suite)
    return tampon.getvalue()


# ---------------------------------------------------------------------------
# Les mêmes états en Excel, pour une société ou tout le portefeuille
# ---------------------------------------------------------------------------
def _jour(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def situation_xlsx(societes: list[tuple[dict, dict[str, list[dict]]]], aujourdhui: date) -> bytes:
    """`societes` : [(société, groupes de lignes_situation)]. Une feuille par groupe, une colonne « Société »."""
    from .projection import EUROS, POURCENT, classeur

    tete = [("Société", 26, None), ("Bail", 9, None), ("Locataire", 28, None), ("Local", 28, None)]
    variations = [*tete, ("Réindexation au", 13, "date"), ("Indice", 10, None), ("Trimestre", 10, None), ("Valeur", 10, None),
                  ("Trimestre précédent", 11, None), ("Valeur précédente", 10, None), ("Ancien loyer annuel", 14, EUROS),
                  ("Nouveau loyer annuel", 14, EUROS), ("Variation", 10, POURCENT), ("Écart annuel", 13, EUROS), ("Observation", 26, None)]

    def ligne_variation(d: dict, l: dict) -> list:
        b = l["bail"]
        variation = l["apres"] / l["avant"] - 1 if l["apres"] is not None and l["avant"] else None
        return [d["nom"], b.get("code"), b.get("locataire"), b.get("local"), l["date"], l["indice"], l["trimestre"], l["valeur"],
                l["precedent"], l["valeur_precedente"], l["avant"], l["apres"], variation,
                round(l["apres"] - l["avant"], 2) if l["apres"] is not None and l["avant"] is not None else None,
                "Gel décidé : loyer maintenu" if l["gel"] else "Hausse plafonnée par le bail" if l["plafonne"] else ""]

    revises, connus, attente, autres, depots, convenus = [], [], [], [], [], []
    for d, g in societes:
        revises += [ligne_variation(d, l) for l in g["revises"]]
        connus += [ligne_variation(d, l) for l in g["connus"]]
        attente += [[d["nom"], l["bail"].get("code"), l["bail"].get("locataire"), l["bail"].get("local"), l["date"], l["indice"],
                     l["trimestre"], l["avant"], "Date dépassée : loyer en cours facturé à titre provisoire, rappel dû à la publication"
                     if l["retard"] else "Nouveau loyer calculé dès la publication de l'indice"] for l in g["attente"]]
        autres += [[d["nom"], x["bail"].get("code"), x["bail"].get("locataire"), x["bail"].get("local"), x["loyer"], _jour(x["prochaine"])]
                   for x in g["autres"]]
        for x in g["autres"]:                            # réservé au cabinet : le PDF du gérant ne porte pas l'écart
            c = x["bail"].get("convenu")
            if c:
                convenus.append([d["nom"], x["bail"].get("code"), x["bail"].get("locataire"), x["bail"].get("local"), c["motif_lisible"],
                                 c["commentaire"], c["loyer_bail"], c["loyer"], c["ecart_bail"], _jour(c["depuis"]), _jour(c["revue"]), c["auteur"]])
        vus = set()
        for x in [*g["revises"], *g["connus"], *g["attente"], *g["autres"]]:
            b, s = x["bail"], garantie.situation(x["bail"])
            if s and b.get("id", b.get("code")) not in vus:
                vus.add(b.get("id", b.get("code")))
                depots.append([d["nom"], b.get("code"), b.get("locataire"), b.get("local"), s["mois"],
                               {"non": "fixe", "hausse": "à la hausse", "hausse_baisse": "hausse et baisse"}.get(s["regle"], s["regle"]),
                               s["detenu"], s["du"], s["ecart"]])
    note = [f"Situation au {aujourdhui:%d/%m/%Y}. Loyers annuels hors taxes et hors charges. Indices publiés par l'INSEE.",
            "Document d'information établi d'après les paramètres de chaque bail ; seules les stipulations du bail font foi."]
    return classeur([
        {"titre": "Réindexés 12 derniers mois", "colonnes": variations, "lignes": revises, "notes": note},
        {"titre": "À venir, indice publié", "colonnes": variations, "lignes": connus, "notes": note},
        {"titre": "En attente d'indice", "colonnes": [*tete, ("Réindexation au", 13, "date"), ("Indice", 10, None), ("Trimestre attendu", 11, None),
                                                    ("Loyer annuel en cours", 14, EUROS), ("Situation", 50, None)], "lignes": attente, "notes": note},
        {"titre": "Autres baux", "colonnes": [*tete, ("Loyer annuel en cours", 14, EUROS), ("Prochaine réindexation", 13, "date")],
         "lignes": autres, "notes": note},
        {"titre": "Loyers convenus", "colonnes": [*tete, ("Motif", 26, None), ("Commentaire", 34, None), ("Loyer annuel du bail", 14, EUROS),
                                                ("Loyer annuel convenu", 14, EUROS), ("Écart annuel (bail − convenu)", 15, EUROS),
                                                ("Depuis le", 13, "date"), ("Prochain point", 13, "date"), ("Retenu par", 16, None)],
         "lignes": convenus, "notes": note},
        {"titre": "Dépôts de garantie", "colonnes": [*tete, ("Mois de loyer", 9, "0.##"), ("Réajustement", 14, None), ("Détenu", 13, EUROS),
                                                   ("Dû au loyer en vigueur", 14, EUROS), ("À appeler (+) ou à restituer (−)", 16, EUROS)],
         "lignes": depots, "notes": note}])


def etat_annuel_xlsx(societes: list[tuple[dict, list[dict]]], annee: int, aujourdhui: date) -> bytes:
    """`societes` : [(société, baux au format d'etat_annuel)]. Une ligne par bail."""
    from .projection import EUROS, POURCENT, classeur

    colonnes = [("Société", 26, None), ("Bail", 9, None), ("Locataire", 28, None), ("Local", 28, None), ("Réindexation au", 13, "date"),
                ("Indice", 10, None), ("Trimestre de référence", 11, None), ("Valeur", 10, None), ("Trimestre précédent", 11, None),
                ("Valeur précédente", 10, None), ("Coefficient", 11, "0.00000"), ("Loyer annuel avant", 14, EUROS),
                ("Loyer annuel après", 14, EUROS), ("Variation", 10, POURCENT), ("Suite donnée", 26, None), ("Motif du gel", 26, None),
                ("Validée le", 13, "date"), ("Validation saisie par", 18, None), ("Commentaire de validation", 34, None),
                ("Courrier envoyé le", 13, "date"), ("Loyer annuel au 31 décembre", 14, EUROS)]
    lignes, debut, fin = [], 0.0, 0.0
    for d, baux in societes:
        for x in lignes_etat(baux, annee, aujourdhui):
            b, l = x["bail"], x["l"]
            apres = None if l is None else (l.loyer_precedent if est_gel(l.decision) else l.loyer_retenu)
            lignes.append([d["nom"], b.get("code"), b.get("locataire"), b.get("local"), l.echeance.date_revision if l else None,
                           b.get("indice"), l.echeance.trimestre_reference if l else None, l.indice_reference if l else None,
                           l.trimestre_precedent_effectif if l else None, l.indice_precedent if l else None,
                           l.coefficient if l else None, x["loyer_debut"], apres,
                           l.variation_pct if l and l.variation_pct is not None and not est_gel(l.decision) else None,
                           x["nature"], x["commentaire"], _jour(x["valide_le"]), x["valide_par"], x["validation_commentaire"],
                           _jour(x["courrier_le"]), x["loyer_fin"]])
            debut += x["loyer_debut"] or 0
            fin += x["loyer_fin"] or 0
    total = ["Total", None, f"{len(lignes)} bail/baux", None, None, None, None, None, None, None, None, round(debut, 2), None,
             (fin / debut - 1) if debut else None, None, None, None, None, None, None, round(fin, 2)]
    return classeur([{"titre": f"Réindexations {annee}", "colonnes": colonnes, "lignes": lignes, "total": total,
                      "notes": [f"État établi le {aujourdhui:%d/%m/%Y}. Loyers annuels hors taxes et hors charges.",
                                "« Avant » : loyer en vigueur avant la révision de l'année, ou loyer de l'année sans révision. "
                                "La variation du total compare les loyers « avant » aux loyers en vigueur au 31 décembre.",
                                "« Validée le » : date à laquelle le bailleur a validé la décision (appliquer ou geler), telle que saisie "
                                "dans la console par l'utilisateur indiqué.",
                                "Indices publiés par l'INSEE. Document d'information ; seules les stipulations de chaque bail font foi."]}])
