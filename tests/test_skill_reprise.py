"""La procédure « reprise-baux-depuis-factures » (dossier skills/) produit un fichier que l'import de la console accepte."""
import importlib.util
import json
from datetime import date
from pathlib import Path

from console import db, import_tableur

SKILL = Path(__file__).resolve().parents[1] / "skills" / "reprise-baux-depuis-factures"


def _script():
    spec = importlib.util.spec_from_file_location("reprise_baux", SKILL / "scripts" / "reprise_baux.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_colonnes_et_listes_identiques_a_celles_de_l_import():
    from console.rapprochement import CODES_TVA
    from indexation_loyer.baux import INDICES_BAIL as INDICES, METHODES, PERIODICITES_FACTURATION, TYPES_BAIL
    s = _script()
    assert list(s.COLONNES) == [(titre, obligatoire) for titre, _, obligatoire, _ in import_tableur.COLONNES]
    assert (s.TYPES_BAIL, s.INDICES, s.METHODES) == (tuple(TYPES_BAIL), tuple(INDICES), tuple(METHODES))
    assert s.FACTURATIONS == dict(PERIODICITES_FACTURATION) and s.TAUX_TVA == tuple(sorted(CODES_TVA))
    # tout titre cité par la procédure existe, et le modèle joint est celui de la console
    procedure = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    exemple = json.loads(procedure.split("```json\n")[1].split("```")[0])
    assert set(exemple["baux"][0]) <= set(s.TITRES) and set(exemple["controle"][0]) == set(s.CONTROLE)
    from openpyxl import load_workbook
    modele = load_workbook(SKILL / "assets" / "modele_reprise_baux.xlsx", read_only=True)
    assert [c.value for c in next(modele["Baux"].iter_rows(max_row=1))] == s.TITRES


def test_le_fichier_produit_passe_l_import_de_la_console(tmp_path):
    s = _script()
    procedure = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    (tmp_path / "lignes.json").write_text(procedure.split("```json\n")[1].split("```")[0], encoding="utf-8")
    sortie = tmp_path / "reprise_baux_HALLES.xlsx"
    assert s.creer(str(tmp_path / "lignes.json"), str(sortie)) == 0 and s.controler(str(sortie)) == 0
    analyse = import_tableur.analyser(db.connecter(tmp_path / "base.sqlite"), import_tableur.lire(sortie.name, sortie.read_bytes()),
                                      {}, date(2026, 12, 9))
    ligne = analyse["lignes"][0]
    assert analyse["possible"] and not ligne["erreurs"] and ligne["loyer_en_vigueur"] == 15847.92
    assert ligne["valeurs"]["mention_historique"].startswith("Révision au 01/10/2023") and ligne["valeurs"]["plafond_annuel_pct"] == 10


def test_le_controle_refuse_ce_que_l_import_refuserait():
    s = _script()
    base = {"Code dossier": "HALLES", "Raison sociale": "SCI", "Locataire": "L", "Local": "X", "Prise d'effet": "01/12/2019",
            "Loyer initial annuel HT": "13 920,00 €"}
    assert s.controler_lignes([base])[0] == []
    for defaut, message in (({"Reprise : date de la dernière révision": "01/12/2025"}, "trois colonnes"),
                            ({"Trimestre de départ": "T1 2019"}, "illisible"), ({"Indice": "ILCC"}, "hors liste"),
                            ({"TVA (%)": 19.6}, "taux inconnu"), ({"Code dossier": "sci halles"}, "Code dossier"),
                            ({"Loyer mensuel": 1160}, "inconnue"), ({"Locataire": ""}, "obligatoire"),
                            ({"Prise d'effet": "décembre 2019"}, "date illisible")):
        erreurs, _ = s.controler_lignes([{**base, **defaut}])
        assert any(message in e for e in erreurs), (defaut, erreurs)
    assert any("en double" in e for e in s.controler_lignes([{**base, "Code bail": "B01"}, {**base, "Code bail": "b01"}])[0])
