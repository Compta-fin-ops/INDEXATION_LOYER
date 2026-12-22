"""Charte graphique des éditions PDF : couleurs, police, tableaux, encadré de synthèse.

Reprend la charte du cabinet : marine pour la marque, vert-de-gris pour l'accent, neutres sans teinte, une seule
police (DM Sans), angles vifs, ni dégradé ni ombre. Tableaux : en-tête marine à texte blanc, un filet graphite
sous chaque ligne, pas de quadrillage vertical ni de lignes alternées, total sous un filet marine, sans fond.
Les tailles de la charte sont données pour l'écran ; à l'impression, le corps de 14 px vaut 10 pt, et le reste suit.

Le logo du cabinet figure sur les documents que le cabinet remet à son client (situation des loyers, état annuel
des révisions), jamais sur un courrier adressé au locataire, qui part au nom du bailleur.
"""
from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, Paragraph, Table, TableStyle

MARINE = colors.HexColor("#001a57")
VERT_DE_GRIS = colors.HexColor("#3c8266")
BLANC = colors.HexColor("#ffffff")
PAPIER = colors.HexColor("#f2f2f1")
GRAPHITE = colors.HexColor("#bec0c1")
GRIS = colors.HexColor("#666a6d")
ENCRE = colors.HexColor("#2a2d34")
VERMILLON = colors.HexColor("#c5391f")
POLICES = Path(__file__).parent / "polices"
LOGOS = Path(__file__).parent / "logos"              # fichiers de la charte, copiés tels quels ; les PNG en sont le rendu


def _polices() -> tuple[str, str, str, str]:
    """(texte, texte gras, chiffres de tableau, chiffres gras). Repli sur Helvetica si un fichier manque."""
    noms = {"DMSans": "DMSans-Regular.ttf", "DMSans-Bold": "DMSans-Bold.ttf",
            "DMSansTab": "DMSansTab-Regular.ttf", "DMSansTab-Bold": "DMSansTab-Bold.ttf"}
    try:
        for nom, fichier in noms.items():
            pdfmetrics.registerFont(TTFont(nom, str(POLICES / fichier)))
        for famille in ("DMSans", "DMSansTab"):          # <b> dans un paragraphe : la graisse 700 de la même police
            pdfmetrics.registerFontFamily(famille, normal=famille, bold=famille + "-Bold", italic=famille, boldItalic=famille + "-Bold")
        return "DMSans", "DMSans-Bold", "DMSansTab", "DMSansTab-Bold"
    except Exception:
        return "Helvetica", "Helvetica-Bold", "Helvetica", "Helvetica-Bold"


NORMAL, GRAS, CHIFFRES, CHIFFRES_GRAS = _polices()

CORPS = ParagraphStyle("corps", fontName=NORMAL, fontSize=10, leading=14.5, textColor=ENCRE, spaceAfter=7)
TITRE_1 = ParagraphStyle("titre-1", parent=CORPS, fontName=GRAS, fontSize=20, leading=24, textColor=MARINE, spaceAfter=4)
TITRE_2 = ParagraphStyle("titre-2", parent=CORPS, fontName=GRAS, fontSize=14, leading=18, textColor=MARINE, spaceBefore=8, spaceAfter=6)
SURTITRE = ParagraphStyle("surtitre", parent=CORPS, fontName=GRAS, fontSize=7.5, leading=10, textColor=GRIS, spaceAfter=2)
LEGENDE = ParagraphStyle("legende", parent=CORPS, fontSize=8, leading=10.5, textColor=GRIS, spaceAfter=0)
CELLULE = ParagraphStyle("cellule", parent=CORPS, fontName=CHIFFRES, fontSize=8.5, leading=11.5, spaceAfter=0)
CELLULE_DROITE = ParagraphStyle("cellule-droite", parent=CELLULE, alignment=TA_RIGHT)
CELLULE_GRAS = ParagraphStyle("cellule-gras", parent=CELLULE_DROITE, fontName=CHIFFRES_GRAS)
CELLULE_NOTE = ParagraphStyle("cellule-note", parent=CELLULE, fontSize=7.5, leading=10, textColor=GRIS)
ENTETE = ParagraphStyle("entete", parent=CELLULE, fontName=CHIFFRES_GRAS, textColor=BLANC, alignment=TA_LEFT, splitLongWords=0)
ENTETE_DENSE = ParagraphStyle("entete-dense", parent=ENTETE, fontSize=7.5, leading=9.5)      # tableaux à nombreuses colonnes
ENTETE_DROITE = ParagraphStyle("entete-droite", parent=ENTETE, alignment=TA_RIGHT)
DEMO = ParagraphStyle("demo", parent=CORPS, fontName=GRAS, textColor=VERMILLON, alignment=1)


def gris(texte: str) -> str:
    """Texte secondaire dans une cellule ou un paragraphe."""
    return f'<font color="{GRIS.hexval().replace("0x", "#")}">{texte}</font>'


def ecart(texte: str, favorable: bool | None) -> str:
    """Écart au sens économique : favorable en vert-de-gris gras ; défavorable en vermillon gras, précédé du petit
    carré qui le signale à qui ne distingue pas le rouge du vert. `None` : ni l'un ni l'autre."""
    if favorable is None:
        return texte
    if favorable:
        return f'<font color="#3c8266"><b>{texte}</b></font>'
    return f'<font name="ZapfDingbats" color="#c5391f" size="5.5">n</font> <font color="#c5391f"><b>{texte}</b></font>'


def style_tableau(entete: bool = True, total: bool = False, taille: float = 8.5, marge: float = 6, interligne: float = 4) -> list:
    """Commandes de TableStyle de la charte, pour un tableau dont la première ligne est l'en-tête."""
    debut = 1 if entete else 0
    cmd = [("FONT", (0, 0), (-1, -1), CHIFFRES, taille), ("TEXTCOLOR", (0, 0), (-1, -1), ENCRE),
           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), interligne), ("BOTTOMPADDING", (0, 0), (-1, -1), interligne),
           ("LEFTPADDING", (0, 0), (-1, -1), marge), ("RIGHTPADDING", (0, 0), (-1, -1), marge),
           ("LINEBELOW", (0, debut), (-1, -1), 0.5, GRAPHITE)]
    if entete:
        cmd += [("BACKGROUND", (0, 0), (-1, 0), MARINE), ("TEXTCOLOR", (0, 0), (-1, 0), BLANC),
                ("FONT", (0, 0), (-1, 0), CHIFFRES_GRAS, taille), ("VALIGN", (0, 0), (-1, 0), "MIDDLE")]
    if total:
        cmd += [("LINEABOVE", (0, -1), (-1, -1), 1, MARINE), ("FONT", (0, -1), (-1, -1), CHIFFRES_GRAS, taille),
                ("TEXTCOLOR", (0, -1), (-1, -1), MARINE), ("LINEBELOW", (0, -1), (-1, -1), 0, BLANC)]
    return cmd


def synthese(cases: list[tuple[str, str]], largeur: float, k: float = 1.0) -> Table:
    """Encadré de synthèse qui ouvre le document : fond papier, filet marine en tête, une étiquette et une valeur
    par case. Le lecteur y trouve la réponse avant de lire."""
    etiquette = ParagraphStyle("case-etiquette", parent=SURTITRE, textColor=ENCRE, spaceAfter=3 * k, fontSize=7.5 * k, leading=10 * k)
    valeur = ParagraphStyle("case-valeur", parent=CORPS, fontName=GRAS, fontSize=13 * k, leading=16 * k, textColor=MARINE, spaceAfter=0)
    t = Table([[[Paragraph(e.upper(), etiquette), Paragraph(v, valeur)] for e, v in cases]],
              colWidths=[largeur / len(cases)] * len(cases), hAlign="LEFT")
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), PAPIER), ("LINEABOVE", (0, 0), (-1, 0), 2, MARINE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 9 * k),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 10 * k), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 8)]))
    return t


def montant_a_regler(etiquette: str, montant: str, precision: str, largeur: float, k: float = 1.0) -> Table:
    """Le seul montant que le lecteur doit retenir : fond marine, chiffre en très grand, ce qu'il comprend en dessous.
    Un seul par document, et jamais pour un montant hors taxes."""
    haut = ParagraphStyle("mr-etiquette", parent=SURTITRE, textColor=BLANC, fontSize=9 * k, leading=12 * k, spaceAfter=3 * k)
    gros = ParagraphStyle("mr-montant", parent=CORPS, fontName=GRAS, fontSize=24 * k, leading=29 * k, textColor=BLANC, spaceAfter=3 * k)
    bas = ParagraphStyle("mr-precision", parent=CORPS, fontSize=9.5 * k, leading=13 * k, textColor=BLANC, spaceAfter=0)
    t = Table([[[Paragraph(etiquette.upper(), haut), Paragraph(montant, gros), Paragraph(precision, bas)]]], colWidths=[largeur], hAlign="LEFT")
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), MARINE), ("TOPPADDING", (0, 0), (-1, -1), 10 * k),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 11 * k), ("LEFTPADDING", (0, 0), (-1, -1), 14), ("RIGHTPADDING", (0, 0), (-1, -1), 14)]))
    return t


def logo(hauteur: float = 11 * mm):
    """Logo complet du cabinet, en marine, pour l'en-tête de première page. None si le fichier manque."""
    fichier = LOGOS / "mcl-logo-fonce.png"
    if not fichier.exists():
        return None
    image = Image(str(fichier), width=hauteur * 352 / 136, height=hauteur, mask="auto")
    image.hAlign = "LEFT"
    return image


def entete_suite(canvas, reference: str, largeur_page: float, hauteur_page: float, marge: float = 14 * mm) -> None:
    """En-tête des pages suivantes : le symbole seul à gauche, la référence du document à droite, sur un filet graphite."""
    canvas.saveState()
    fichier = LOGOS / "mcl-symbole-fonce.png"
    haut = hauteur_page - 4 * mm
    if fichier.exists():
        canvas.drawImage(str(fichier), marge, haut - 6 * mm, width=6 * mm, height=6 * mm, mask="auto")
    canvas.setFont(NORMAL, 7.5)
    canvas.setFillColor(GRIS)
    canvas.drawRightString(largeur_page - marge, haut - 4.2 * mm, reference)
    canvas.setStrokeColor(GRAPHITE)
    canvas.setLineWidth(0.5)
    canvas.line(marge, haut - 7.5 * mm, largeur_page - marge, haut - 7.5 * mm)
    canvas.restoreState()


def pied(canvas, texte: str, largeur_page: float, marge: float = 14 * mm, page: int | None = None) -> None:
    """Pied de page : un filet graphite, la mention en gris, le numéro de page à droite."""
    canvas.saveState()
    canvas.setStrokeColor(GRAPHITE)
    canvas.setLineWidth(0.5)
    canvas.line(marge, 13 * mm, largeur_page - marge, 13 * mm)
    canvas.setFont(NORMAL, 7.5)
    canvas.setFillColor(GRIS)
    canvas.drawString(marge, 9 * mm, texte)
    if page is not None:
        canvas.drawRightString(largeur_page - marge, 9 * mm, f"Page {page}")
    canvas.restoreState()
