#!/usr/bin/env python3
"""Fichier de reprise des baux pour la console des loyers : le créer, le contrôler.

    python reprise_baux.py creer lignes.json reprise_baux.xlsx
    python reprise_baux.py controler reprise_baux.xlsx

`lignes.json` : {"baux": [{"<titre de colonne>": valeur, ...}], "controle": [{"Bail": ..., "Colonne": ...,
"Valeur": ..., "Origine": ..., "Source": ..., "Commentaire": ...}]}. Les titres sont ceux de COLONNES, à la lettre.
Le classeur produit porte la feuille « Baux », que la console importe, et la feuille « Contrôle », qu'elle ignore.
Les règles de contrôle sont celles de l'import de la console : un fichier accepté ici l'est aussi là-bas, sauf
pour ce que seule la console sait (sociétés et baux déjà présents, indices INSEE publiés).
"""
import json
import re
import sys
from datetime import date, datetime

# (titre, obligatoire) — identiques à console/import_tableur.py : un test du dépôt vérifie qu'ils le restent
COLONNES = (
    ("Code dossier", True), ("Raison sociale", False), ("Forme", False), ("SIREN", False), ("Adresse société", False),
    ("Signataire", False), ("Qualité signataire", False), ("Ville de signature", False), ("Code bail", False),
    ("Locataire", True), ("Local", True), ("Adresse de correspondance", False), ("Type de bail", False),
    ("Prise d'effet", True), ("Durée (ans)", False), ("Terme contractuel", False), ("Sortie du locataire", False),
    ("Loyer initial annuel HT", True), ("Charges annuelles HT", False), ("TVA (%)", False), ("Facturation", False),
    ("Indice", False), ("Trimestre de départ", False), ("Révision tous les (ans)", False), ("Méthode", False),
    ("Plafond par révision (%)", False), ("Reprise : date de la dernière révision", False),
    ("Reprise : loyer annuel HT à cette date", False), ("Reprise : trimestre de l'indice appliqué", False),
    ("Reprise : historique à porter sur les factures", False), ("Dépôt de garantie (mois de loyer)", False),
    ("Dépôt de garantie : réajustement", False), ("Dépôt de garantie détenu", False), ("Dépôt de garantie détenu au", False),
    ("Client Pennylane", False),
    ("Abonnement Pennylane", False), ("Notes", False),
)
TITRES = [t for t, _ in COLONNES]
TYPES_BAIL = ("Commercial", "Professionnel", "Habitation", "Dérogatoire", "Autre")
FACTURATIONS = {"Mensuelle": 12, "Trimestrielle": 4, "Semestrielle": 2, "Annuelle": 1}
INDICES = ("ILC", "ILAT", "ICC", "IRL", "Sans indexation")
METHODES = ("Chaînée", "Base fixe")
TAUX_TVA = (0.0, 2.1, 5.5, 8.5, 10.0, 20.0)
DATES = ("Prise d'effet", "Terme contractuel", "Sortie du locataire", "Reprise : date de la dernière révision",
         "Dépôt de garantie détenu au")
NOMBRES = ("Loyer initial annuel HT", "Charges annuelles HT", "TVA (%)", "Plafond par révision (%)",
           "Reprise : loyer annuel HT à cette date", "Dépôt de garantie (mois de loyer)", "Dépôt de garantie détenu")
REAJUSTEMENTS = ("Non", "Hausse", "Hausse et baisse")
ENTIERS = ("Durée (ans)", "Révision tous les (ans)", "Client Pennylane", "Abonnement Pennylane")
TRIMESTRES = ("Trimestre de départ", "Reprise : trimestre de l'indice appliqué")
REPRISE = ("Reprise : date de la dernière révision", "Reprise : loyer annuel HT à cette date",
           "Reprise : trimestre de l'indice appliqué")
CONTROLE = ("Bail", "Colonne", "Valeur", "Origine", "Source", "Commentaire")
ORIGINES = ("lu", "calculé", "déduit", "à confirmer", "absent")
HISTORIQUE_MAX = 1500


def _date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    texte = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texte, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"date illisible « {texte} » (attendu JJ/MM/AAAA)")


def _nombre(v):
    if isinstance(v, bool):
        raise ValueError("valeur illisible")
    if isinstance(v, (int, float)):
        return float(v)
    texte = str(v).replace(" ", "").replace("\xa0", "").replace(" ", "").replace("€", "").replace("%", "").replace(",", ".")
    try:
        return float(texte)
    except ValueError:
        raise ValueError(f"« {v} » n'est pas un nombre")


def _vide(v) -> bool:
    return v is None or str(v).strip() == ""


def controler_lignes(lignes: list[dict]) -> tuple[list[str], list[str]]:
    """(erreurs, avertissements) sur des lignes {titre: valeur}."""
    erreurs, avertissements = [], []
    vus: dict[str, set[str]] = {}
    societes: dict[str, str] = {}
    if not lignes:
        erreurs.append("Aucune ligne de bail.")
    for n, l in enumerate(lignes, start=2):                 # la ligne 1 porte les titres
        ou = f"Ligne {n}"
        e = lambda message: erreurs.append(f"{ou} · {message}")
        a = lambda message: avertissements.append(f"{ou} · {message}")
        inconnues = [k for k in l if k not in TITRES]
        if inconnues:
            e("colonne(s) inconnue(s) : " + ", ".join(inconnues))
        for titre, obligatoire in COLONNES:
            if obligatoire and _vide(l.get(titre)):
                e(f"{titre} : obligatoire")
        dossier = str(l.get("Code dossier") or "").strip().upper()
        if dossier and not re.fullmatch(r"[A-Z0-9_]{2,12}", dossier):
            e("Code dossier : 2 à 12 lettres majuscules, chiffres ou soulignés, sans espace")
        nom = str(l.get("Raison sociale") or "").strip()
        if dossier and nom and societes.setdefault(dossier, nom) != nom:
            a(f"Raison sociale différente de la première ligne du dossier {dossier} : la console retient la première")
        if dossier and not nom and dossier not in societes:
            a("Raison sociale vide : acceptée seulement si la société existe déjà dans la console")
        siren = str(l.get("SIREN") or "").replace(" ", "")
        if siren and not re.fullmatch(r"\d{9}", siren.split(".")[0]):
            e("SIREN : 9 chiffres")
        code = str(l.get("Code bail") or "").strip().upper()
        if code:
            if code in vus.get(dossier, set()):
                e(f"Code bail {code} en double pour le dossier {dossier}")
            vus.setdefault(dossier, set()).add(code)
        valeurs = {}
        for titre in DATES:
            if not _vide(l.get(titre)):
                try:
                    valeurs[titre] = _date(l[titre])
                except ValueError as exc:
                    e(f"{titre} : {exc}")
        for titre in NOMBRES + ENTIERS:
            if not _vide(l.get(titre)):
                try:
                    valeurs[titre] = _nombre(l[titre])
                    if valeurs[titre] < 0:
                        e(f"{titre} : valeur négative")
                    if titre in ENTIERS and valeurs[titre] != int(valeurs[titre]):
                        e(f"{titre} : nombre entier attendu")
                except ValueError as exc:
                    e(f"{titre} : {exc}")
        for titre, permis in (("Type de bail", TYPES_BAIL), ("Facturation", tuple(FACTURATIONS)), ("Indice", INDICES), ("Méthode", METHODES)):
            if not _vide(l.get(titre)) and str(l[titre]).strip() not in permis:
                e(f"{titre} : « {l[titre]} » hors liste ({' / '.join(permis)})")
        if "TVA (%)" in valeurs and not any(abs(valeurs["TVA (%)"] - t) < 1e-9 for t in TAUX_TVA):
            e("TVA (%) : taux inconnu de la console (" + ", ".join(f"{t:g}" for t in TAUX_TVA) + ")")
        if "Révision tous les (ans)" in valeurs and valeurs["Révision tous les (ans)"] not in (1, 2, 3):
            e("Révision tous les (ans) : 1, 2 ou 3")
        if valeurs.get("Loyer initial annuel HT") == 0:
            e("Loyer initial annuel HT : nul")
        for titre in TRIMESTRES:
            if not _vide(l.get(titre)) and not re.fullmatch(r"(19|20)\d\d-T[1-4]", str(l[titre]).strip().upper().replace("Q", "T")):
                e(f"{titre} : « {l[titre]} » illisible (attendu AAAA-Tn, par exemple 2024-T2)")
        saisis = [not _vide(l.get(t)) for t in REPRISE]
        if any(saisis) and not all(saisis):
            e("Reprise : renseigner les trois colonnes (date, loyer, trimestre de l'indice), ou aucune")
        if all(saisis):
            effet, reprise = valeurs.get("Prise d'effet"), valeurs.get(REPRISE[0])
            if effet and reprise and reprise < effet:
                e("Reprise : date antérieure à la prise d'effet")
            if valeurs.get(REPRISE[1]) == 0:
                e("Reprise : loyer nul")
            if reprise and reprise > date.today():
                a("Reprise : date de dernière révision dans le futur")
        historique = str(l.get("Reprise : historique à porter sur les factures") or "")
        if len(historique) > HISTORIQUE_MAX:
            e(f"Reprise : historique de plus de {HISTORIQUE_MAX} caractères")
        if historique.strip() and not all(saisis):
            a("Historique renseigné sans point de reprise : la console ne le reportera pas sur les factures")
        reajuste = str(l.get("Dépôt de garantie : réajustement") or "").strip()
        if reajuste and reajuste.lower() not in [r.lower() for r in REAJUSTEMENTS]:
            e(f"Dépôt de garantie : réajustement « {reajuste} » hors liste ({' / '.join(REAJUSTEMENTS)})")
        elif reajuste.lower() in ("hausse", "hausse et baisse"):
            if _vide(l.get("Dépôt de garantie (mois de loyer)")):
                e("Dépôt de garantie réajusté : indiquer le nombre de mois de loyer")
            if str(l.get("Type de bail") or "").strip() == "Habitation":
                e("Dépôt de garantie réajusté : impossible pour un bail d'habitation, saisir « Non »")
            if str(l.get("Indice") or "").strip() == "Sans indexation":
                e("Dépôt de garantie réajusté : le bail à loyer fixe n'a aucune révision à suivre")
        if (valeurs.get("Dépôt de garantie (mois de loyer)") or 0) > 24:
            e("Dépôt de garantie (mois de loyer) : plus de 24 mois, valeur improbable")
        if not _vide(l.get("Dépôt de garantie détenu au")) and _vide(l.get("Dépôt de garantie détenu")):
            e("Dépôt de garantie : une date sans montant détenu")
        if _vide(l.get("Trimestre de départ")):
            a("Trimestre de départ vide : la console prendra deux trimestres avant la prise d'effet, à confirmer dans le bail")
        if _vide(l.get("Client Pennylane")):
            a("Client Pennylane vide : le rattachement se fera dans la console, onglet « Clients Pennylane »")
    return erreurs, avertissements


def creer(source: str, sortie: str) -> int:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    donnees = json.load(open(source, encoding="utf-8"))
    lignes, fiche = donnees.get("baux") or [], donnees.get("controle") or []
    erreurs, avertissements = controler_lignes(lignes)
    for x in fiche:
        if x.get("Origine") not in ORIGINES:
            erreurs.append(f"Fiche de contrôle · origine « {x.get('Origine')} » hors liste ({' / '.join(ORIGINES)})")
    wb = Workbook()
    gras, fond, requis = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864"), PatternFill("solid", fgColor="9A5B00")
    baux = wb.active
    baux.title = "Baux"
    for i, (titre, obligatoire) in enumerate(COLONNES, start=1):
        c = baux.cell(row=1, column=i, value=titre)
        c.font, c.fill, c.alignment = gras, (requis if obligatoire else fond), Alignment(wrap_text=True, vertical="center")
        baux.column_dimensions[c.column_letter].width = max(14, min(34, len(titre) + 6))
    for n, l in enumerate(lignes, start=2):
        for i, titre in enumerate(TITRES, start=1):
            v = l.get(titre)
            if _vide(v):
                continue
            if titre in DATES:
                try:
                    v = _date(v)
                except ValueError:
                    pass
            elif titre in NOMBRES + ENTIERS:
                try:
                    v = _nombre(v)
                    v = int(v) if v == int(v) else v
                except ValueError:
                    pass
            cellule = baux.cell(row=n, column=i, value=v)
            if isinstance(v, date):
                cellule.number_format = "DD/MM/YYYY"
            if isinstance(v, str) and "\n" in v:
                cellule.alignment = Alignment(wrap_text=True, vertical="top")
    baux.freeze_panes, baux.row_dimensions[1].height = "A2", 32
    feuille = wb.create_sheet("Contrôle")
    feuille.append(list(CONTROLE))
    for c in feuille[1]:
        c.font, c.fill = gras, fond
    for x in fiche:
        feuille.append([x.get(k, "") for k in CONTROLE])
    for lettre, largeur in zip("ABCDEF", (22, 34, 30, 14, 34, 70)):
        feuille.column_dimensions[lettre].width = largeur
    wb.save(sortie)
    return _bilan(erreurs, avertissements, f"{len(lignes)} bail/baux écrit(s) dans {sortie}")


def controler(chemin: str) -> int:
    from openpyxl import load_workbook
    wb = load_workbook(chemin, read_only=True, data_only=True)
    feuille = wb["Baux"] if "Baux" in wb.sheetnames else wb[wb.sheetnames[0]]
    brut = [list(r) for r in feuille.iter_rows(values_only=True) if any(v is not None and str(v).strip() for v in r)]
    if not brut:
        return _bilan(["Le fichier ne contient aucune ligne."], [], chemin)
    entete = [str(t).strip() if t is not None else "" for t in brut[0]]
    erreurs = [f"Colonne inconnue : {t}. Reprendre les titres du modèle." for t in entete if t and t not in TITRES]
    erreurs += [f"Colonne obligatoire absente : {t}" for t, o in COLONNES if o and t not in entete]
    lignes = [{t: v for t, v in zip(entete, ligne) if t in TITRES} for ligne in brut[1:]]
    e, a = controler_lignes(lignes)
    return _bilan(erreurs + e, a, f"{len(lignes)} bail/baux lu(s) dans {chemin}")


def _bilan(erreurs: list[str], avertissements: list[str], titre: str) -> int:
    print(titre)
    for x in erreurs:
        print("ERREUR        ", x)
    for x in avertissements:
        print("AVERTISSEMENT ", x)
    print("Fichier refusé par l'import tant qu'il reste une erreur." if erreurs else
          "Aucune erreur de format : le fichier peut être déposé dans la console (Réglages, « Importer sociétés et baux »).")
    return 1 if erreurs else 0


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "creer":
        sys.exit(creer(sys.argv[2], sys.argv[3]))
    if len(sys.argv) == 3 and sys.argv[1] == "controler":
        sys.exit(controler(sys.argv[2]))
    print(__doc__)
    sys.exit(2)
