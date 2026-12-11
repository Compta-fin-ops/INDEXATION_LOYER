"""Loyers des douze prochains mois : ce que les réindexations rapportent sur l'année, bail par bail.

Fonctions pures, sans base ni Pennylane : l'application leur passe les baux, leurs révisions et la date du jour.

Hypothèse unique, écrite sur chaque état : une réindexation dont l'indice n'est pas encore publié est comptée sans
hausse. Seul le connu est retenu ; l'état ne prévoit aucune variation d'indice.

Loyers hors taxes et hors charges. Un mois se compte au douzième du loyer annuel en vigueur, au prorata des jours
quand le loyer change ou que le bail commence ou finit en cours de mois.
"""
from __future__ import annotations

import io
from calendar import monthrange
from datetime import date, timedelta
from xml.sax.saxutils import escape

from indexation_loyer.baux import est_gel

MOIS_COURTS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")
HYPOTHESE = ("Réindexation dont l'indice n'est pas encore publié : comptée sans hausse. Seuls les indices publiés sont retenus ; "
             "aucune variation d'indice n'est anticipée.")


def _d(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def ajouter_mois(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def fenetre(debut: date) -> tuple[date, date]:
    """Douze mois civils à partir du mois de `debut` : (premier jour, dernier jour)."""
    premier = date(debut.year, debut.month, 1)
    return premier, ajouter_mois(premier, 12) - timedelta(days=1)


def mois_de(debut: date) -> list[date]:
    premier = date(debut.year, debut.month, 1)
    return [ajouter_mois(premier, k) for k in range(12)]


def libelle_mois(m: date) -> str:
    return f"{MOIS_COURTS[m.month - 1]} {m.year}"


def reindexations(bail: dict, revisions: list, aujourdhui: date, fin: date) -> list[dict]:
    """Réindexations qui changent (ou changeraient) le loyer entre aujourd'hui et `fin` comprise.

    Bail calculé : ses lignes de révision ; une révision échue dont l'indice manque compte aussi, le loyer en vigueur
    étant resté l'ancien. Bail aux valeurs importées : sa prochaine révision et le loyer importé pour elle."""
    sortie = []
    if revisions:
        for l in revisions:
            d = l.echeance.date_revision
            echue_sans_indice = d <= aujourdhui and l.loyer_retenu is None and not est_gel(l.decision)
            if not (aujourdhui < d <= fin or echue_sans_indice):
                continue
            gel = est_gel(l.decision)
            apres = l.loyer_precedent if gel else l.loyer_retenu
            sortie.append({"date": d, "indice": f"{bail.get('indice') or ''} {l.echeance.trimestre_reference}".strip(),
                           "connu": apres is not None, "gel": gel, "avant": l.loyer_precedent, "apres": apres,
                           "echue": d <= aujourdhui})
    else:
        d = _d(bail.get("date_prochaine_revision"))
        if d and aujourdhui < d <= fin and bail.get("indice") not in (None, "", "Sans indexation"):
            apres = bail.get("loyer_prochain_annuel")
            sortie.append({"date": d, "indice": bail.get("indice") or "", "connu": apres is not None, "gel": False,
                           "avant": bail.get("loyer_attendu_annuel"), "apres": apres, "echue": False})
    return sorted(sortie, key=lambda r: r["date"])


def _paliers(loyer: float, revs: list[dict], aujourdhui: date) -> list[tuple[date, float]]:
    """Loyer annuel en vigueur par date : (à partir du, loyer). Une réindexation inconnue ne change rien (hypothèse)."""
    paliers = [(date.min, loyer)]
    for r in revs:
        if r["connu"] and not r["echue"] and r["date"] > aujourdhui:
            paliers.append((r["date"], r["apres"]))
    return paliers


def _montant_mois(m: date, paliers: list[tuple[date, float]], entree: date | None, sortie: date | None) -> float:
    """Douzième du loyer annuel, au prorata des jours de chaque palier et des jours où le bail court."""
    jours = monthrange(m.year, m.month)[1]
    dernier = date(m.year, m.month, jours)
    total = 0.0
    for i, (a_partir, loyer) in enumerate(paliers):
        jusqua = paliers[i + 1][0] - timedelta(days=1) if i + 1 < len(paliers) else date.max
        debut, fin = max(a_partir, m), min(jusqua, dernier)
        if entree:
            debut = max(debut, entree)
        if sortie:
            fin = min(fin, sortie)
        if fin >= debut:
            total += loyer / 12 * ((fin - debut).days + 1) / jours
    return total


def projeter(bail: dict, revisions: list, aujourdhui: date, debut: date | None = None,
             ecart_pennylane: float | None = None) -> dict | None:
    """Projection d'un bail sur douze mois civils à partir du mois de `debut` (par défaut, le mois suivant).

    None pour un bail dont le locataire est sorti avant la période."""
    premier, dernier = fenetre(debut or ajouter_mois(date(aujourdhui.year, aujourdhui.month, 1), 1))
    entree, sortie = _d(bail.get("date_effet")), _d(bail.get("date_sortie"))
    if sortie and sortie < premier:
        return None
    loyer = bail.get("loyer_attendu_annuel") or 0.0
    revs = reindexations(bail, revisions, aujourdhui, dernier)
    paliers = _paliers(loyer, revs, aujourdhui)
    mois = mois_de(premier)
    avec = [_montant_mois(m, paliers, entree, sortie) for m in mois]
    sans = [_montant_mois(m, [(date.min, loyer)], entree, sortie) for m in mois]
    total, total_sans = round(sum(avec), 2), round(sum(sans), 2)         # totaux sur les montants exacts, mois arrondis ensuite
    avec = [round(x, 2) for x in avec]
    impact = round(total - total_sans, 2)
    loyer_fin = loyer
    for a_partir, l in paliers:
        if a_partir <= dernier:
            loyer_fin = l
    return {"bail": bail, "actuel": round(loyer, 2), "fin": round(loyer_fin, 2) if not (sortie and sortie <= dernier) else 0.0,
            "mois": avec, "total": total, "sans": total_sans, "impact": impact,
            "impact_pct": impact / total_sans if total_sans else None, "reindexations": revs,
            "non_publiees": [r for r in revs if not r["connu"] and not r["gel"]],
            "sortie": sortie if sortie and sortie <= dernier else None, "ecart_pennylane": ecart_pennylane}


def totaliser(lignes: list[dict]) -> dict:
    mois = [round(sum(l["mois"][k] for l in lignes), 2) for k in range(12)]
    actuel, sans, total = (round(sum(l[c] for l in lignes), 2) for c in ("actuel", "sans", "total"))
    return {"actuel": actuel, "fin": round(sum(l["fin"] for l in lignes), 2), "mois": mois, "total": total, "sans": sans,
            "impact": round(total - sans, 2), "impact_pct": (total - sans) / sans if sans else None,
            "nb": len(lignes), "nb_reindexes": sum(1 for l in lignes if any(r["connu"] and not r["gel"] for r in l["reindexations"])),
            "nb_non_publiees": sum(len(l["non_publiees"]) for l in lignes),
            "ecart_pennylane": round(sum(l["ecart_pennylane"] or 0 for l in lignes), 2)}


# ---------------------------------------------------------------------------
# Éditions : PDF et Excel
# ---------------------------------------------------------------------------
def _eur(x) -> str:
    return "—" if x is None else f"{x:,.2f}".replace(",", " ").replace(".", ",") + " €"


def _pct(x) -> str:
    return "—" if x is None else f"{x * 100:+.2f} %".replace(".", ",").replace("-", "−")


def _reindexation_texte(r: dict) -> str:
    if r["gel"]:
        return f"{r['date']:%d/%m/%Y} · gel décidé"
    if not r["connu"]:
        return f"{r['date']:%d/%m/%Y} · {r['indice']} non publié, comptée sans hausse"
    return f"{r['date']:%d/%m/%Y} · {r['indice']} · {_eur(r['avant'])} → {_eur(r['apres'])}"


def pdf(titre_perimetre: str, societes: list[dict], premier: date, aujourdhui: date, fictif: bool = False) -> bytes:
    """`societes` : [{nom, siren, lignes (projeter), total (totaliser)}]."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from indexation_loyer import charte

    _, dernier = fenetre(premier)
    base = ParagraphStyle("b", parent=charte.CELLULE, fontSize=8, leading=10.5)
    petit = ParagraphStyle("p", parent=base, fontSize=7, leading=9.5, textColor=charte.GRIS)
    droite = ParagraphStyle("d", parent=base, alignment=2)
    gras_droite = ParagraphStyle("gd", parent=droite, fontName=charte.CHIFFRES_GRAS)
    titre = ParagraphStyle("t", parent=charte.TITRE_1, spaceAfter=2)
    section = ParagraphStyle("s", parent=charte.TITRE_2, fontSize=11, leading=14, spaceBefore=10, spaceAfter=5, keepWithNext=1)
    x = lambda t: escape(str(t or ""))
    en = lambda titres: [Paragraph(t, charte.ENTETE_DENSE) for t in titres]
    sens = lambda v: None if not v or abs(v) < 0.005 else v > 0
    largeur = landscape(A4)[0]
    periode = f"de {libelle_mois(premier)} à {libelle_mois(date(dernier.year, dernier.month, 1))}"

    tampon = io.BytesIO()
    doc = SimpleDocTemplate(tampon, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=f"Loyers des douze prochains mois – {titre_perimetre}", author=titre_perimetre)
    el = []
    if fictif:
        el.append(Paragraph("DOCUMENT DE DÉMONSTRATION – VALEURS FICTIVES", charte.DEMO))
    if charte.logo():
        el += [charte.logo(), Spacer(1, 7 * mm)]
    ensemble = totaliser([l for s in societes for l in s["lignes"]])
    el += [Paragraph(f"Loyers des douze prochains mois, {periode}", titre),
           Paragraph(f"<b>{x(titre_perimetre)}</b> · loyers hors taxes et hors charges · état établi le {aujourdhui:%d/%m/%Y}", base),
           charte.synthese([("Loyers en vigueur, annualisés", _eur(ensemble["actuel"])),
                            ("Loyers de la période", _eur(ensemble["total"])),
                            ("Apport des réindexations", f"{_eur(ensemble['impact'])} ({_pct(ensemble['impact_pct'])})")],
                           largeur - 28 * mm - 12), Spacer(1, 2 * mm)]
    for s in societes:
        if len(societes) > 1:
            el.append(Paragraph(x(s["nom"]), section))
        corps = [en(["Bail", "Locataire et local", "Loyer annuel en vigueur", "Réindexation dans la période", "Loyer annuel en fin de période",
                     "Loyers de la période", "Sans réindexation", "Apport", "Variation"])]
        for l in s["lignes"]:
            b = l["bail"]
            revs = "<br/>".join(x(_reindexation_texte(r)) for r in l["reindexations"]) or "<font color='#666a6d'>aucune</font>"
            if l["sortie"]:
                revs += f"<br/><font color='#666a6d'>sortie du locataire le {l['sortie']:%d/%m/%Y}</font>"
            corps.append([Paragraph(f"<b>{x(b.get('code'))}</b>", base),
                          Paragraph(f"{x(b.get('locataire'))}<br/><font color='#666a6d'>{x(b.get('local'))}</font>", base),
                          Paragraph(_eur(l["actuel"]), droite), Paragraph(revs, petit), Paragraph(_eur(l["fin"]), droite),
                          Paragraph(_eur(l["total"]), gras_droite), Paragraph(_eur(l["sans"]), droite),
                          Paragraph(charte.ecart(_eur(l["impact"]), sens(l["impact"])) if abs(l["impact"]) >= 0.005 else "—", droite),
                          Paragraph(_pct(l["impact_pct"]) if abs(l["impact"]) >= 0.005 else "—", droite)])
        t = s["total"]
        corps.append([Paragraph("<b>Total</b>", base), Paragraph(f"{t['nb']} bail/baux", base), Paragraph(_eur(t["actuel"]), gras_droite), "",
                      Paragraph(_eur(t["fin"]), gras_droite), Paragraph(_eur(t["total"]), gras_droite), Paragraph(_eur(t["sans"]), gras_droite),
                      Paragraph(_eur(t["impact"]), gras_droite), Paragraph(_pct(t["impact_pct"]), droite)])
        tableau = Table(corps, colWidths=[13 * mm, 56 * mm, 25 * mm, 62 * mm, 25 * mm, 25 * mm, 25 * mm, 20 * mm, 18 * mm], repeatRows=1)
        tableau.setStyle(TableStyle(charte.style_tableau(True, True, 8, 4)))
        el.append(tableau)

    el.append(Paragraph("Loyers de la période, mois par mois", section))
    mois = mois_de(premier)
    corps = [en(["", *[libelle_mois(m) for m in mois], "Total"])]
    for s in societes:
        corps.append([Paragraph(x(s["nom"]), base), *[Paragraph(f"{v:,.0f}".replace(",", " "), droite) for v in s["total"]["mois"]],
                      Paragraph(f"{s['total']['total']:,.0f}".replace(",", " "), gras_droite)])
    if len(societes) > 1:
        corps.append([Paragraph("<b>Total</b>", base), *[Paragraph(f"{v:,.0f}".replace(",", " "), gras_droite) for v in ensemble["mois"]],
                      Paragraph(f"{ensemble['total']:,.0f}".replace(",", " "), gras_droite)])
    t = Table(corps, colWidths=[45 * mm, *[17 * mm] * 12, 20 * mm], repeatRows=1)
    t.setStyle(TableStyle(charte.style_tableau(True, len(societes) > 1, 7.5, 3)))
    el += [t, Spacer(1, 4 * mm),
           Paragraph("Montants en euros, hors taxes et hors charges. « Sans réindexation » : la même période au loyer en vigueur aujourd'hui ; "
                     "l'apport est la différence. Un mois compte pour un douzième du loyer annuel, au prorata des jours quand le loyer change "
                     f"en cours de mois. Hypothèse : {HYPOTHESE[0].lower() + HYPOTHESE[1:]} Indices publiés par l'INSEE. "
                     "Document d'information ; seules les stipulations de chaque bail font foi.", petit)]

    def pied(canvas, d):
        charte.pied(canvas, f"{titre_perimetre} – loyers des douze prochains mois", largeur, 14 * mm + 6, d.page)

    def suite(canvas, d):
        charte.entete_suite(canvas, f"Loyers des douze prochains mois – {titre_perimetre}", *landscape(A4), 14 * mm + 6)
        pied(canvas, d)

    doc.build(el, onFirstPage=pied, onLaterPages=suite)
    return tampon.getvalue()


# ----------------------------------------------------------------- Excel
EUROS = '#,##0.00 "€";[Red]-#,##0.00 "€"'
POURCENT = '+0.00%;[Red]-0.00%'


def classeur(feuilles: list[dict]) -> bytes:
    """Classeur Excel générique : [{titre, colonnes [(libellé, largeur, format | None)], lignes [[valeurs]], total? [valeurs],
    notes? [texte]}]. Valeurs écrites telles quelles (pas de formules) : le fichier se lit partout, même sans recalcul."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    entete, fond = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="001A57")
    gras = Font(bold=True)
    for f in feuilles:
        ws = wb.create_sheet(f["titre"][:31])
        for j, (libelle, largeur, _) in enumerate(f["colonnes"], 1):
            c = ws.cell(row=1, column=j, value=libelle)
            c.font, c.fill = entete, fond
            c.alignment = Alignment(wrap_text=True, vertical="top")
            ws.column_dimensions[get_column_letter(j)].width = largeur
        ws.row_dimensions[1].height = 32
        rangs = [*f["lignes"], *([f["total"]] if f.get("total") else [])]
        for i, valeurs in enumerate(rangs, 2):
            for j, v in enumerate(valeurs, 1):
                c = ws.cell(row=i, column=j, value=v)
                fmt = f["colonnes"][j - 1][2]
                if fmt and isinstance(v, (int, float)):
                    c.number_format = fmt
                elif fmt == "date" and isinstance(v, date):
                    c.number_format = "DD/MM/YYYY"
                if f.get("total") and i == len(rangs) + 1:
                    c.font = gras
        ws.freeze_panes = "A2"
        if f["lignes"]:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(f['colonnes']))}{len(f['lignes']) + 1}"
        for k, note in enumerate(f.get("notes") or [], len(rangs) + 3):
            ws.cell(row=k, column=1, value=note).font = Font(italic=True, color="666A6D")
    tampon = io.BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


def xlsx(societes: list[dict], premier: date, aujourdhui: date) -> bytes:
    mois = mois_de(premier)
    colonnes = [("Société", 26, None), ("Bail", 9, None), ("Locataire", 28, None), ("Local", 28, None), ("Indice", 10, None),
                ("Loyer annuel en vigueur", 14, EUROS), ("Réindexation dans la période", 14, "date"), ("Indice de la réindexation", 16, None),
                ("Indice publié ?", 11, None), ("Loyer annuel en fin de période", 14, EUROS),
                *[(libelle_mois(m), 11, EUROS) for m in mois],
                ("Loyers de la période", 14, EUROS), ("Sans réindexation", 14, EUROS), ("Apport des réindexations", 14, EUROS),
                ("Variation", 10, POURCENT), ("Écart de facturation Pennylane (annuel, charges comprises)", 18, EUROS),
                ("Sortie du locataire", 12, "date")]
    lignes = []
    for s in societes:
        for l in s["lignes"]:
            b, r = l["bail"], (l["reindexations"][0] if l["reindexations"] else None)
            lignes.append([s["nom"], b.get("code"), b.get("locataire"), b.get("local"), b.get("indice"), l["actuel"],
                           r["date"] if r else None, r["indice"] if r else None,
                           None if r is None else "gel décidé" if r["gel"] else "oui" if r["connu"] else "non : comptée sans hausse",
                           l["fin"], *l["mois"], l["total"], l["sans"], l["impact"], l["impact_pct"], l["ecart_pennylane"], l["sortie"]])
    ensemble = totaliser([l for s in societes for l in s["lignes"]])
    total = ["Total", None, f"{ensemble['nb']} bail/baux", None, None, ensemble["actuel"], None, None, None, ensemble["fin"],
             *ensemble["mois"], ensemble["total"], ensemble["sans"], ensemble["impact"], ensemble["impact_pct"],
             ensemble["ecart_pennylane"], None]
    return classeur([{"titre": "Loyers 12 mois", "colonnes": colonnes, "lignes": lignes, "total": total,
                      "notes": [f"État établi le {aujourdhui:%d/%m/%Y}. Loyers hors taxes et hors charges.",
                                f"Hypothèse : {HYPOTHESE}",
                                "Un mois compte pour un douzième du loyer annuel, au prorata des jours quand le loyer change en cours de mois.",
                                "Un bail réindexé deux fois dans la période n'affiche que la première réindexation ; ses montants mensuels tiennent compte des deux."]}])
