---
name: reprise-baux-depuis-factures
description: Construit le fichier de reprise des baux (classeur Excel au format d'import de la « console des loyers » du cabinet) à partir de factures de loyer, de quittances, d'avis d'échéance ou de baux fournis en PDF, image ou texte. À utiliser dès que l'utilisateur met à disposition des factures de loyer et parle de reprise de baux, de fichier de reprise, de fichier d'import des baux, de mise en production d'un dossier ou d'une SCI dans la console, de reprendre l'historique des révisions ou la mention d'indexation portée sur les factures — même s'il dit seulement « fais-moi le fichier pour la console » ou « reprends les baux de ce dossier ». Ne pas utiliser pour calculer une révision de loyer isolée, rédiger un courrier au locataire ou préparer des écritures comptables.
---

# Reprise des baux depuis des factures

## À quoi sert ce fichier

Le cabinet suit les baux de ses clients bailleurs dans une « console des loyers » : elle calcule les
réindexations sur les indices INSEE, contrôle que Pennylane facture ce que le bail prévoit et prépare les
abonnements de la période suivante. Pour y entrer un dossier, on dépose un classeur Excel, une ligne par bail.

Les baux repris sont presque toujours en cours de vie : ils ont déjà été révisés, parfois plafonnés, parfois
renégociés. La console ne rejoue pas ce passé. Elle part d'un **point de reprise** — la dernière révision
réellement appliquée, le loyer en vigueur ce jour-là, l'indice utilisé — et calcule seulement la suite. Tout
l'enjeu de ce travail est donc de lire correctement, sur les factures, l'état actuel du bail et son point de
reprise.

Ce fichier alimente ensuite des factures envoyées à des locataires. Une donnée fausse devient un loyer faux.
D'où la règle qui gouverne tout le reste : **ne rien inventer**. Une valeur qui n'est pas lue sur un document
est soit calculée à partir de valeurs lues (et le calcul est montré), soit laissée vide, soit proposée comme
« à confirmer » avec la raison du doute. Ne jamais citer de mémoire une valeur d'indice INSEE, un article de
loi ou une clause de bail.

## Ce qu'on livre

1. `reprise_baux_<CODE>.xlsx`, avec deux feuilles :
   - « Baux » : les lignes à importer, aux titres exacts du modèle (la console refuse un titre inconnu) ;
   - « Contrôle » : pour chaque valeur, d'où elle vient. La console ignore cette feuille ; elle sert à la
     relecture par le collaborateur.
2. Dans la conversation : un tableau de synthèse par bail, puis la liste courte des points à confirmer.

## Déroulé

1. **Inventorier les documents.** Lister chaque pièce : émetteur, destinataire, numéro, date, période facturée.
   Écarter ce qui n'est pas une échéance courante de loyer — avoir, facture de rappel, régularisation de
   charges, dépôt de garantie, honoraires — mais le noter : un rappel ou un avoir signale souvent une révision.
   Un PDF scanné illisible se signale, il ne se devine pas.
2. **Regrouper par bail.** Un bail = un bailleur, un locataire, un local. Un même locataire peut avoir
   plusieurs baux (bureaux et parking) : une ligne par bail, et le rattachement se fera par abonnement.
3. **Lire les champs** selon le tableau ci-dessous, en gardant pour chacun la pièce et l'endroit où il est lu.
4. **Recouper dans le temps.** Avec plusieurs factures d'un même bail, les classer par date : un changement
   de montant date une révision ; des montants identiques confirment le loyer en vigueur. Vérifier que le
   montant de la dernière facture est bien celui que donne la dernière révision décrite dans la mention.
5. **Poser les questions qui restent**, en une seule fois, avant de produire le fichier (voir « Ce qu'une
   facture ne dit pas »). Si l'utilisateur veut le fichier tout de suite, le produire avec ces champs vides
   ou « à confirmer » et le dire clairement.
6. **Produire le fichier** avec le script, qui écrit les titres exacts et contrôle le résultat :

   ```bash
   python scripts/reprise_baux.py creer lignes.json reprise_baux_<CODE>.xlsx
   python scripts/reprise_baux.py controler reprise_baux_<CODE>.xlsx
   ```

   Corriger jusqu'à ce qu'il ne reste aucune ERREUR. Les AVERTISSEMENTS se reportent dans la synthèse.
   Sans exécution de code, donner à la place un CSV au séparateur `;` avec la même ligne de titres : la
   console l'accepte aussi.
7. **Rendre compte** (format plus bas).

`assets/modele_reprise_baux.xlsx` est le modèle vierge de la console, avec sa notice : à consulter en cas de
doute sur une colonne.

## Les colonnes, et où les lire

Les quatre colonnes obligatoires sont en gras. Dates au format JJ/MM/AAAA, montants annuels hors taxes.

| Colonne | Où la lire, comment la remplir |
|---|---|
| **Code dossier** | Code court de la société bailleresse (2 à 12 majuscules ou chiffres, sans espace). Le demander ; à défaut en proposer un tiré de la raison sociale. Identique sur tous les baux d'une société. |
| Raison sociale, Forme, SIREN, Adresse société | En-tête et pied de la facture, côté émetteur. SIREN : 9 chiffres (les 9 premiers d'un SIRET). |
| Signataire, Qualité signataire, Ville de signature | Rarement sur une facture : laisser vide, se complète dans la console. |
| Code bail | Laisser vide (numérotation B01, B02…), sauf si le cabinet a déjà ses codes. |
| **Locataire** | Destinataire de la facture : dénomination exacte. |
| **Local** | Adresse et désignation du bien loué : objet de la facture ou libellé de la ligne de loyer. Ce n'est pas l'adresse du locataire si elles diffèrent. |
| Adresse de correspondance | Adresse du destinataire, seulement si elle diffère du local. |
| Type de bail | Commercial / Professionnel / Habitation / Dérogatoire / Autre. À déduire de l'indice et du locataire seulement comme proposition « à confirmer ». |
| **Prise d'effet** | Date d'effet du bail. Sur une facture on trouve au mieux « Premier loyer : décembre 2019 » : proposer le 1er du mois, « à confirmer ». |
| Durée (ans), Terme contractuel, Sortie du locataire | Jamais sur une facture : vides, sauf bail fourni. |
| **Loyer initial annuel HT** | Loyer à la prise d'effet, hors charges : « loyer de base » de la mention × nombre d'échéances par an. Ce n'est pas le loyer actuel. |
| Charges annuelles HT | Ligne « provision sur charges » de la dernière facture × nombre d'échéances par an. |
| TVA (%) | Taux de la ligne de loyer : 20, 10, 8,5, 5,5, 2,1 ou 0. Une facture sans TVA : 0, et le noter. |
| Facturation | Mensuelle / Trimestrielle / Semestrielle / Annuelle : d'après la période facturée et l'écart entre deux factures. |
| Indice | ILC / ILAT / ICC / IRL : celui que nomme la mention. « Sans indexation » pour un bail à loyer fixe, sans clause d'indexation : seulement si un document le dit, ou si l'utilisateur le confirme. Une facture sans mention d'indice ne suffit pas à le conclure. Le loyer actuel va alors dans « Loyer initial annuel HT », et le trimestre, la périodicité de révision, le plafond et les colonnes « Reprise » restent vides. |
| Trimestre de départ | Trimestre de l'indice de base, sous la forme `2019-T1`. |
| Révision tous les (ans) | 1, 2 ou 3 : « annuelle », « triennale », ou l'écart entre deux révisions. |
| Méthode | Chaînée (chaque révision part du loyer précédent) ou Base fixe (chaque révision repart du loyer et de l'indice d'origine). Rarement lisible sur une facture : vide = Chaînée, à signaler. |
| Plafond par révision (%) | Plafond **prévu au bail**, en % du loyer antérieur, à chaque révision. Seulement si la mention le montre comme une règle (« l'augmentation est limitée à 10 % du loyer antérieur »). |
| Reprise : date de la dernière révision | Date de la dernière révision réellement appliquée. |
| Reprise : loyer annuel HT à cette date | Loyer hors charges en vigueur depuis cette date × nombre d'échéances par an. |
| Reprise : trimestre de l'indice appliqué | Trimestre de l'indice utilisé à cette révision, `2025-T1`. La révision suivante prendra le même trimestre, une période plus tard. |
| Reprise : historique à porter sur les factures | Les lignes de révision de la mention, une par ligne, recopiées telles quelles. |
| Dépôt de garantie (mois de loyer) | Nombre de mois de loyer hors taxes et hors charges que prévoit le bail (« trois mois de loyer » : 3). Rarement sur une facture : à lire sur le bail, sinon vide. |
| Dépôt de garantie : réajustement | Non / Hausse / Hausse et baisse : ce que dit la clause du bail (« le dépôt sera réajusté à chaque révision du loyer »). Sans le bail, vide (= Non), et le signaler. Bail d'habitation : toujours Non. |
| Dépôt de garantie détenu, détenu au | Montant réellement reçu par le bailleur et date du constat : dans la comptabilité ou fourni par l'utilisateur, jamais déduit du nombre de mois. Vides sinon. |
| Client Pennylane, Abonnement Pennylane | Identifiants numériques Pennylane : jamais sur le PDF. Vides ; le rattachement se fait dans la console. |
| Notes | Ce qui ne rentre nulle part et qu'un collaborateur doit savoir : franchise, renégociation, clause particulière vue sur la facture. |

Les trois colonnes « Reprise » (date, loyer, trimestre) vont ensemble : toutes, ou aucune. Un bail jamais
révisé n'a pas de point de reprise.

## Lire la mention d'indexation

Les factures du cabinet portent une mention qui résume la vie du loyer. Exemple, sur une facture mensuelle :

```
ILC 2019 T1 : 114,64
Loyer de base : 1 160 € HT
Premier loyer : Décembre 2019
Révision au 01/10/2023 : application du plafonnement de l'ILC, variation de l'indice de 3,5 %.
Révision au 01/12/2025 : l'indice ayant varié de plus de 10 %, l'augmentation du loyer est limitée
à 10 % du loyer antérieur, soit 1 200,41 × 1,1 = 1 320,66 € HT.
Prochaine ré-indexation triennale du loyer au 01/12/2028.
```

Ce qu'on en tire :

| Colonne | Valeur | Origine |
|---|---|---|
| Indice | ILC | lu |
| Trimestre de départ | 2019-T1 | lu |
| Loyer initial annuel HT | 13 920,00 | calculé : 1 160 × 12 |
| Prise d'effet | 01/12/2019 | déduit de « Premier loyer : décembre 2019 », jour à confirmer |
| Révision tous les (ans) | 3 | lu : « triennale » |
| Plafond par révision (%) | 10 | lu : règle appliquée à la révision de 2025 |
| Reprise : date de la dernière révision | 01/12/2025 | lu |
| Reprise : loyer annuel HT à cette date | 15 847,92 | calculé : 1 320,66 × 12, à recouper avec la dernière facture |
| Reprise : trimestre de l'indice appliqué | — | absent de la mention : à confirmer |
| Reprise : historique | les deux lignes « Révision au … » | lu |

Points d'attention :

- **Les montants de la mention sont par échéance**, comme sur la facture. Les colonnes du fichier sont
  annuelles : multiplier par 12, 4, 2 ou 1 selon la facturation, et montrer le calcul.
- **L'historique ne reprend que les lignes de révision.** La console écrit elle-même l'indice de départ, le
  loyer de base, le premier loyer, puis la date de la prochaine réindexation : les recopier ferait doublon.
- **Un plafonnement passé n'est pas un plafond du bail.** « Application du plafonnement de l'ILC, variation
  de 3,5 % » décrit ce qui s'est passé à une révision ; cela reste dans l'historique et dans les notes, pas
  dans la colonne « Plafond ». Le point de reprise absorbe ce passé. Ne pas qualifier juridiquement ce
  plafonnement : recopier ce que dit la facture.
- **Le trimestre de l'indice appliqué à la dernière révision** est la donnée la plus délicate, parce qu'elle
  commande toutes les révisions futures et qu'elle figure rarement sur la facture. Proposer un candidat avec
  son raisonnement — en général le même trimestre que l'indice de départ, pour l'année de la révision ou la
  précédente selon ce qui était publié — et le marquer « à confirmer ». Si l'utilisateur fournit les valeurs
  de l'indice, ou si elles peuvent être lues à la source, vérifier le candidat sur une révision non plafonnée :
  nouveau loyer ÷ ancien loyer doit égaler indice nouveau ÷ indice ancien. Sans confirmation, ne pas remplir
  les colonnes « Reprise » et le dire : un point de reprise faux est pire qu'un point de reprise absent.
- **Une date de révision irrégulière** (octobre 2023 puis décembre 2025 dans l'exemple) est normale sur un
  bail ancien. Ne pas la « corriger » : c'est précisément ce que la reprise sert à absorber.
- **Pas de mention sur la facture** : le loyer actuel et la facturation se lisent quand même. Demander le bail
  ou la dernière lettre de révision pour l'indice, le trimestre et la périodicité de révision.

## Ce qu'une facture ne dit pas

À demander à l'utilisateur, en une fois, en disant pour chaque point ce que la console fera sans réponse :

| Donnée | Sans réponse |
|---|---|
| Code dossier de la société | Proposition tirée de la raison sociale |
| Jour exact de prise d'effet, durée, terme | 1er du mois du premier loyer ; durée et terme vides |
| Type de bail | Commercial par défaut |
| Méthode (chaînée ou base fixe) | Chaînée par défaut |
| Trimestre de l'indice appliqué à la dernière révision | Colonnes « Reprise » vides : la console recalculerait alors depuis l'origine, ce qui est faux pour un bail plafonné ou renégocié — à éviter |
| Plafond prévu au bail | Aucun plafond |
| Dépôt de garantie : nombre de mois, réajustement, montant détenu | Colonnes vides : la console n'en suivra rien |

## La feuille « Contrôle »

Une ligne par valeur non évidente de chaque bail, au minimum pour : prise d'effet, loyer initial, indice,
trimestre de départ, périodicité de révision, plafond, les trois colonnes de reprise, TVA.

| Champ | Contenu |
|---|---|
| Bail | Locataire et local, en court |
| Colonne | Titre exact de la colonne concernée |
| Valeur | La valeur portée dans « Baux », ou vide |
| Origine | `lu`, `calculé`, `déduit`, `à confirmer` ou `absent` — ces cinq mots, tels quels |
| Source | Pièce et endroit : « Facture F-2025-118 du 01/12/2025, mention » |
| Commentaire | Le calcul montré, ou la raison du doute |

`lu` : la valeur figure en toutes lettres sur une pièce. `calculé` : opération sur des valeurs lues. `déduit` :
raisonnement plausible mais non écrit. `à confirmer` : proposition qui demande l'accord de l'utilisateur.
`absent` : rien sur les pièces, colonne laissée vide.

## Format de `lignes.json`

```json
{
  "baux": [
    {"Code dossier": "HALLES", "Raison sociale": "SCI des Halles", "Forme": "SCI", "SIREN": "123456789",
     "Locataire": "Boulangerie Martin", "Local": "12 rue des Halles, Tours – local RDC",
     "Prise d'effet": "01/12/2019", "Loyer initial annuel HT": 13920, "Charges annuelles HT": 1200,
     "TVA (%)": 20, "Facturation": "Mensuelle", "Indice": "ILC", "Trimestre de départ": "2019-T1",
     "Révision tous les (ans)": 3, "Plafond par révision (%)": 10,
     "Reprise : date de la dernière révision": "01/12/2025",
     "Reprise : loyer annuel HT à cette date": 15847.92,
     "Reprise : trimestre de l'indice appliqué": "2025-T1",
     "Reprise : historique à porter sur les factures": "Révision au 01/10/2023 : …\nRévision au 01/12/2025 : …",
     "Dépôt de garantie (mois de loyer)": 3, "Dépôt de garantie : réajustement": "Hausse",
     "Notes": "Prise d'effet déduite du premier loyer ; trimestre de reprise confirmé par M. X le 09/12/2026."}
  ],
  "controle": [
    {"Bail": "Boulangerie Martin – RDC", "Colonne": "Loyer initial annuel HT", "Valeur": "13 920,00",
     "Origine": "calculé", "Source": "Facture F-2025-118, mention", "Commentaire": "1 160 € × 12"}
  ]
}
```

Seuls les titres du tableau des colonnes sont admis. Une colonne sans valeur s'omet.

## Compte rendu dans la conversation

Thèse d'abord : combien de baux repris, combien prêts à l'import, combien en attente d'une confirmation.
Puis :

1. Un tableau, une ligne par bail : locataire, local, loyer annuel en vigueur, indice et trimestre, dernière
   révision, prochaine révision annoncée par la mention, état (prêt / à confirmer).
2. Les points à confirmer, groupés par bail, chacun avec ce qui est proposé et pourquoi.
3. Les pièces écartées ou illisibles.
4. La suite, en deux lignes : déposer le fichier dans la console (« Réglages », « Importer sociétés et baux »),
   lire l'aperçu, confirmer. L'import ne fait que créer — il ne modifie jamais un bail existant — et il est
   tout ou rien : une seule ligne en erreur et rien n'entre. Après l'import, comparer pour chaque bail le
   « loyer en vigueur » affiché par la console au montant de la dernière facture : c'est le contrôle final.

## Confidentialité

Les factures portent des données de locataires et de bailleurs. Ne les reprendre que dans le fichier et la
synthèse demandés ; ne rien envoyer vers un service extérieur pour « vérifier » une société ou une adresse.
