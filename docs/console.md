# Console de pilotage des loyers facturés

**Thèse.** Les baux vivent dans la console : elle calcule ce que le loyer doit être, Pennylane dit ce qui est
facturé. La console compare les deux sur tous les dossiers et ne montre que ce qui demande une décision : révision
non répercutée, abonnement arrivé à terme, bail sans abonnement, échéance non facturée, facture restée en
brouillon. Le règlement des factures n'est pas suivi : il se lit dans Pennylane. Il n'y a plus de classeur Excel dans le circuit.

```
  Baux saisis dans la console ─┐
  Indices INSEE relevés chaque ├─calcul─►  loyer en vigueur, révisions, loyer de la période suivante
  semaine (ILC, ILAT, ICC, IRL)┘
  Pennylane (API v2)  ──collecte, lecture seule──►  abonnements et factures
                                   │
                              base SQLite
                                   │
              rapprochement : écarts gradués, échéancier, abonnement proposé
                                   │
     console web : baux par société, indices, dossier, bail, pièces, courriers
```

## Les baux dans la console

| Besoin | Où |
|---|---|
| Créer une société bailleresse | Tableau de bord, « Nouveau dossier » |
| Créer plusieurs sociétés et baux d'un coup, depuis Excel ou CSV | Tableau de bord, « Importer un fichier Excel ou CSV » |
| Saisir un bail : loyer initial, date d'effet, indice, trimestre de départ, périodicité, méthode, plafond | Page du dossier, « Nouveau bail » |
| Voir les révisions calculées, de la première aux deux prochaines | Page du bail, tableau « Révisions » |
| Geler une révision, avec ou sans rattrapage, et noter pourquoi | Même tableau : décision, commentaire, date d'envoi du courrier |
| Éditer le courrier d'information au locataire | Même tableau, lien « PDF » : application, gel ou attente d'indice |
| Joindre le bail signé, un avenant, un courrier | Page du bail, « Pièces jointes » |
| Savoir qui a changé quoi | Page du bail, « Historique » |
| Voir les indices relevés et les révisions qui en dépendent | Page « Indices » |

Trois règles de gestion à connaître.

- **Le loyer n'est pas figé en base.** Il est recalculé à chaque affichage à partir des paramètres du bail, des
  indices relevés et des décisions de gel. Corriger un paramètre corrige toute la chaîne.
- **Les révisions continuent après le terme contractuel**, tant qu'aucune date de sortie du locataire n'est saisie.
  Le terme reste signalé. Un renouvellement qui refixe le loyer se traite par un nouveau bail. C'est un choix de
  gestion de l'outil, pas une lecture juridique du bail.
- **Rien ne se supprime.** Un bail se clôt par sa date de sortie ; une pièce jointe ne se retire pas.

Le moteur de calcul est celui du paquet `indexation_loyer`, déjà contrôlé cellule à cellule contre les formules
de l'ancien classeur. Un test vérifie que la console retrouve, bail par bail, les loyers que le classeur calculait.

### Éditions

| Édition | Où | Contenu |
|---|---|---|
| Courrier d'une révision | Page du bail, tableau « Révisions » | Un PDF : application, gel ou attente d'indice. Il s'ouvre sur un encadré marine, « Montant à mettre en paiement » : le TTC par échéance, et lui seul. Puis la demande d'ajuster le virement permanent si le montant change. Les montants hors taxes viennent ensuite, en gris, sous « Détail du calcul, pour information » : indices, loyer annuel, loyer, provision et TVA par échéance, jusqu'au TTC repris sur fond marine. L'ancien TTC n'est jamais cité |
| Courriers en lot | « À faire », bouton « Courriers en lot » | Un ZIP d'un PDF par locataire, pour toutes les révisions validées par le bailleur ; puis la date d'envoi, posée d'un geste sur les courriers cochés |
| Loyers des douze prochains mois | Onglet « États » de la société ; « États du portefeuille » depuis « Sociétés » | Par société ou pour le portefeuille, en PDF et en Excel : loyer en vigueur, réindexation de la période, loyer en fin de période, loyers de la période, apport des réindexations en € et en %, écart de facturation Pennylane ; l'Excel ajoute les douze mois en colonnes. Voir plus bas |
| Situation des loyers à ce jour | Onglet « États » de la société (PDF et Excel) | Un PDF d'information pour le gérant, chaque ligne datée par sa date de réindexation : loyers réindexés sur douze mois (ancien et nouveau loyer, écart annuel), réindexations à venir avec indice publié, réindexations dont l'indice n'est pas publié, autres baux |
| État annuel des révisions | Onglet « États » de la société (PDF et Excel) | Un PDF par société et par année, avec la date de validation du bailleur ; un Excel par société ou pour le portefeuille, qui ajoute l'utilisateur et le commentaire de validation : pour chaque bail la révision de l'année, les indices, le coefficient, le loyer avant et après, la suite donnée, et le total |

La console édite ; elle n'envoie rien. La date d'envoi d'un courrier est celle que vous posez.

**Loyers des douze prochains mois.** Douze mois civils, à partir du mois suivant par défaut (le premier mois se
choisit sur la page). Loyers hors taxes et hors charges. Un mois compte pour un douzième du loyer annuel, au prorata
des jours quand le loyer change ou que le locataire sort en cours de mois. « Apport des réindexations » : les loyers
de la période, moins la même période au loyer en vigueur aujourd'hui. **Hypothèse unique, écrite sur chaque état :
une réindexation dont l'indice n'est pas encore publié est comptée sans hausse.** Aucune variation d'indice n'est
anticipée ; le chiffre est un plancher, pas une prévision. « Écart Pennylane » : attendu moins facturé annualisé,
charges comprises, d'après la dernière lecture (le détail est sur la page « Contrôle Pennylane »).

### Bail à loyer fixe, sans indexation

Le champ « Indice » d'un bail accepte « Sans indexation » : le bail ne prévoit aucune révision.

| Sujet | Traitement |
|---|---|
| Loyer en vigueur | Le loyer initial, inchangé |
| Réindexations, courriers | Aucun : le bail n'apparaît ni dans les indices attendus ni dans les courriers à envoyer |
| Listes | Pastille « Loyer fixe » dans la colonne « Prochaine réindexation » ; filtre « Indice », « Sans indexation (loyer fixe) » |
| Abonnement Pennylane | Proposé pour douze mois, au même loyer, à renouveler chaque année : c'est le point de contrôle annuel. Il apparaît dans « À faire » et dans l'onglet « Abonnements » de la société, à la ligne « Renouvellement, sans réindexation » |
| Contrôles | Inchangés : montant facturé, TVA, périodicité, terme de l'abonnement, produits |
| Mention sur la facture | « Loyer fixe, sans clause d'indexation », puis le loyer de base et le premier loyer |

Trimestre de départ, périodicité de révision, méthode et plafond sont sans effet sur un tel bail. Pour un bail
fixe repris en cours, porter le loyer actuel dans « Loyer initial annuel HT » et laisser la reprise vide. Un
abonnement existant sans terme n'est pas signalé pour un bail à loyer fixe : il n'a pas de date de révision à
dépasser.

### Loyer convenu : pas de bail, ou un bail qui ne correspond pas

Quand le loyer facturé n'est pas celui du bail, ou qu'aucun bail n'est écrit, le cabinet peut **retenir le loyer
facturé** comme référence. Les paramètres du bail ne sont pas modifiés : le loyer convenu les recouvre, et y mettre fin
suffit à les retrouver.

| Situation | Où |
|---|---|
| Abonnement sans bail | « Suivre sans bail », sur l'écart « Abonnement sans bail » ou l'onglet « Baux » de la société. La fiche est créée depuis l'abonnement ; la TVA est à choisir si ses lignes n'ont pas été lues |
| Bail sans rapport avec le facturé, ou pas à jour | « Retenir le loyer facturé », sur l'écart de montant ou la carte « Loyer convenu » de la fiche du bail |

Un motif est obligatoire : pas de bail écrit, bail à mettre à jour, accord différent avec le bailleur. La date et
l'utilisateur sont enregistrés, et l'historique complet reste dans le journal de la société.

| Contrôle | Avec un loyer convenu |
|---|---|
| Révision non répercutée, rappel, indice attendu, courrier de révision, bornage à la révision | Suspendus |
| Montant facturé, contre le loyer convenu ; échéance non facturée, doublon, abonnement terminé, sortie, TVA | Actifs |
| Écart avec le loyer du bail | Information, sans alerte : tableau « Loyers convenus, hors bail » du contrôle Pennylane, feuille « Loyers convenus » de l'Excel « Situation des loyers » |

Le PDF remis au gérant écrit « loyer convenu, hors indexation », sans l'écart en euros. Le réajustement du dépôt de
garantie est suspendu lui aussi.

**Le point annuel.** À chaque loyer convenu, une date de point, douze mois plus tard par défaut (36 au plus). La ligne
« Faire le point » apparaît dans « À faire » 45 jours avant, en orange :

- **Reconduire** : même montant, point repoussé d'un an.
- **Nouveau montant** : loyer et charges par échéance, à compter d'une date. Jusque-là, l'ancien montant reste la référence.
- **Revenir au bail**, depuis la fiche : le bail repart d'un loyer et d'un indice donnés, sans réclamer le passé ; ou du
  loyer calculé du bail, avec les révisions passées et leur rappel.

L'abonnement proposé est de douze mois, avec les lignes et la mention de l'abonnement existant. Une période qui commence
à la date du point, ou après, attend que ce point soit fait. Si la mention reprise parle d'indexation, la page de création
le signale. Un abonnement sans terme n'est pas signalé : pour passer à un abonnement annuel, l'arrêter dans Pennylane, que
la console ne modifie jamais. La console ne dit rien de la portée juridique d'un loyer convenu.

### Dépôt de garantie

Quatre champs facultatifs sur le bail, carte « Dépôt de garantie » du formulaire :

| Champ | Contenu |
|---|---|
| Nombre de mois de loyer | Mois de loyer hors taxes et hors charges que prévoit le bail (3, 1,5…) |
| Réajustement | Montant fixe ; réajusté à la hausse seulement ; réajusté à la hausse comme à la baisse |
| Montant détenu, détenu au | Ce que le bailleur a réellement reçu, et la date du constat |

Ce que la console en fait :

- **Fiche du bail** : dépôt prévu, dû au loyer en vigueur, détenu, et le complément à appeler ou la somme à
  restituer. Si la prochaine révision est chiffrée, ce qu'elle changera au dépôt.
- **Constater un versement ou une restitution**, sur la fiche : le montant détenu est mis à jour et le
  mouvement porté à l'historique du bail. Date future et restitution supérieure au détenu sont refusées.
- **Courrier de réindexation** : pour un dépôt réajusté, un paragraphe donne le nouveau dépôt et le complément à
  verser (ou la somme restituée). L'ancien dépôt n'y est pas cité. Le dépôt de départ est le montant détenu
  s'il a été constaté avant la révision, à défaut le nombre de mois de l'ancien loyer : un complément oublié
  aux révisions précédentes est donc rattrapé.
- **« À faire » et onglet « Révisions »** : sous le loyer révisé, « dépôt +… » quand la révision appelle un complément.
- **Page de la société** : carte « Dépôts de garantie » (détenu, dû, compléments à appeler, sommes à
  restituer, montants détenus non renseignés). **Situation des loyers** en PDF : section 5, bail par bail.
- **Écart « Dépôt de garantie »** sur le bail : complément à appeler ou somme à restituer (à traiter), montant
  détenu inconnu pour un dépôt réajusté (information). Il ne colore pas la liste des baux, réservée à la
  facturation.

Règles de calcul : le dépôt réajusté vaut nombre de mois × loyer annuel en vigueur ÷ 12, au centime ; « à la
hausse seulement » ne le fait jamais baisser ; un écart de moins d'un euro est ignoré. Le dépôt fixe ne bouge
pas ; sans montant détenu, la console affiche le nombre de mois du loyer initial.

Garde-fous de saisie : un dépôt réajusté suppose un nombre de mois et un bail indexé ; il est refusé pour un
bail d'habitation, la loi du 6 juillet 1989 (article 22) excluant la révision du dépôt en cours de bail.

Pour un bail commercial dont le dépôt dépasse deux termes de loyer, la fiche rappelle l'article L.145-40 du code
de commerce (intérêts dus au locataire sur les loyers payés d'avance au-delà de deux termes). La console ne
calcule pas ces intérêts.

Rien n'est créé dans Pennylane pour le dépôt : ni facture, ni appel de fonds.

### Produits de facturation

À chaque collecte, la console lit le produit porté par chaque ligne des abonnements. L'onglet « Baux » d'une
société affiche, dans « Produits de facturation », les produits utilisés pour le loyer et pour les charges, avec
le nombre de baux qui les portent.

| Constat sur l'abonnement en cours d'un bail | Gravité |
|---|---|
| Ligne de loyer ou de charges sans produit | À traiter |
| Loyer et charges sur le même produit | À traiter |
| Produit différent de celui que porte la majorité des baux de la société | Information |

Une ligne est dite « de charges » si son libellé parle de charges ou de provision, « de loyer » sinon. La
console ne lit pas le catalogue des produits de Pennylane : elle connaît leur numéro, pas leur libellé ni leur
compte comptable. Les lignes des factures émises hors abonnement ne sont pas contrôlées.

### Archiver ou supprimer un bail

| Geste | Quand | Ce qui se passe | Qui |
|---|---|---|---|
| Renseigner « Sortie du locataire » | Le locataire est parti, le bail reste à consulter dans les listes | Les révisions s'arrêtent à cette date ; le bail reste suivi | Gestion |
| Archiver | Le bail ne doit plus être suivi : locataire parti de longue date, doublon, erreur | Il sort des listes, des réindexations, des contrôles et des créations. Rien n'est effacé ; réversible | Validation |
| Supprimer | Le bail n'aurait jamais dû exister | La fiche, ses décisions de révision et ses pièces sont effacées, après sauvegarde de la base | Administrateur |

L'archivage demande un motif, tracé dans l'historique. Un bail archivé se consulte encore depuis l'onglet « Baux »
de sa société ; il ne se modifie plus et ne reçoit plus de création tant qu'il n'est pas désarchivé. Son code
reste pris. Si son abonnement Pennylane tourne encore, la société le signale : « Abonnement n° … encore actif
pour le bail archivé … ». La console n'arrête pas l'abonnement : c'est à faire dans Pennylane.

La suppression n'est offerte que pour un bail déjà archivé, sur saisie de son code. Elle est refusée dès que le
bail a une trace dans Pennylane : un envoi réel au journal, ou une facture portant sa référence. Dans ce cas le
bail reste archivé, ce qui conserve le lien entre la console et ce qui a été créé. L'historique et le journal
des envois ne sont jamais purgés ; ils gardent le code et le locataire du bail supprimé.

### Archiver ou supprimer une société

Même principe que pour un bail, un cran au-dessus, et réservé à un administrateur.

| Geste | Effet |
|---|---|
| Archiver (onglet « Société », motif obligatoire) | La société sort des listes, des réindexations, des éditions et des créations ; « Actualiser » ne lit plus Pennylane pour elle ; ses deux jetons sont retirés du coffre du poste. Ses baux, l'historique et le journal restent. Elle se retrouve dans « Réglages », sous la liste des sociétés |
| Désarchiver | Elle est de nouveau suivie. Les jetons sont à redéposer |
| Supprimer | Efface la fiche et ce qui avait été lu dans Pennylane pour elle (abonnements, factures, clients), après sauvegarde de la base |

Une société archivée, et chacun de ses baux, passent en lecture seule : toute modification est refusée tant
qu'elle n'est pas désarchivée. Un import ne peut pas y ajouter de baux, et son code reste pris.

La suppression est refusée tant qu'il reste un bail à la société, même archivé, ou qu'un envoi réel vers
Pennylane figure au journal pour elle. Pour supprimer les baux d'une société archivée, la désarchiver, supprimer
ses baux un par un, puis l'archiver de nouveau. Un jeton fourni par une variable d'environnement ne peut pas être
retiré par la console : le message le signale. Dans tous les cas, révoquer les jetons dans Pennylane.

### Mise en forme des éditions

Les quatre éditions PDF suivent la charte graphique du cabinet, reprise dans `indexation_loyer/charte.py` :
marine pour les titres et les en-têtes de tableau, vert-de-gris pour l'accent, neutres sans teinte, police
DM Sans (fichiers dans `indexation_loyer/polices/`, repli sur Helvetica s'ils manquent), angles vifs.

| Élément | Règle appliquée |
|---|---|
| Ouverture | Encadré de synthèse sur fond papier, filet marine en tête, trois cases : le lecteur y lit la réponse avant le détail |
| Tableaux | En-tête marine à texte blanc, un filet sous chaque ligne, ni quadrillage vertical ni lignes alternées ; total sous un filet marine, sans fond |
| Montants | Chiffres de chasse égale, alignés à droite |
| Écarts de la situation des loyers | Hausse de loyer, favorable au bailleur : vert-de-gris gras. Baisse : vermillon gras précédé d'un petit carré. Le signe est toujours écrit |
| Courrier au locataire | Aucune couleur d'écart : une hausse n'y est pas présentée comme favorable |
| Courrier au locataire, mise en page | Une seule page : s'il déborde, il est recomposé un peu plus petit, sans descendre sous 8 points. Le tableau ne donne que les montants qui s'appliquent ; l'ancien montant à régler n'est cité nulle part, pour ne pas être repris par erreur dans un virement |

Le logo du cabinet figure sur les documents que le cabinet remet à son client : situation des loyers et état
annuel des révisions (logo complet en première page, symbole seul sur les suivantes). Il ne figure pas sur les
courriers de révision adressés au locataire, qui partent au nom du bailleur. Les fichiers du
logo sont ceux de la charte, copiés tels quels dans `indexation_loyer/logos/`.

### Reprendre un bail en cours, avec son historique

| Situation | Comment la saisir |
|---|---|
| Toutes les révisions ont été appliquées selon la clause | Loyer initial, date d'effet, trimestre de départ. La console recalcule toute la chaîne ; le loyer en vigueur doit retomber sur le loyer facturé |
| Une révision passée a été gelée, le reste est conforme | Même saisie, puis sur la page du bail, tableau « Révisions » : décision « Geler » sur l'année concernée, avec le commentaire |
| L'historique ne se recalcule pas : loyer renégocié, avenant, révision oubliée, gel mal documenté | Point de reprise : date de la dernière révision appliquée, loyer en vigueur à cette date, trimestre de l'indice appliqué. La console ne recalcule rien avant |

Le point de reprise se saisit dans le formulaire du bail, ou par les trois colonnes « Reprise » du fichier
d'import. Trois règles :

- le trimestre de reprise est celui appliqué à la révision de reprise ; la révision suivante prend le même
  trimestre, une période plus tard ;
- un gel postérieur à la reprise se saisit dans le tableau des révisions, pas dans la reprise ;
- les dates anniversaires des révisions deviennent celles de la date de reprise. C'est aussi le moyen de
  traiter un bail révisé à une date qui n'est pas l'anniversaire de sa prise d'effet.

La date d'effet et le loyer d'origine restent sur la fiche et dans les courriers. Une fois un gel saisi, la
console refuse de modifier la date d'effet, la périodicité de révision ou la date de reprise : les gels ne
viseraient plus la bonne année.

### Importer en lot depuis Excel ou CSV

1. Page « Importer » : télécharger le modèle Excel. Il contient la feuille « Baux » à remplir, un exemple et la
   notice des colonnes. Une ligne par bail ; les colonnes de la société se répètent sur chacun de ses baux.
2. Déposer le fichier : la console l'analyse **sans rien créer** et affiche chaque ligne avec son sort (à créer,
   déjà présent, en erreur) et le loyer en vigueur qu'elle calcule.
3. Confirmer : les sociétés et les baux sont créés d'un bloc.

| Règle | Effet |
|---|---|
| Création seulement | Une société ou un bail déjà présent n'est jamais modifié : la ligne est ignorée |
| Tout ou rien | Une seule ligne en erreur et rien n'entre : corriger le fichier et le redéposer |
| Aperçu obligatoire | Si la situation change entre l'aperçu et la confirmation, la confirmation est refusée |
| CSV | Mêmes titres de colonnes ; point-virgule et encodage d'Excel sous Windows acceptés |

Le loyer en vigueur calculé dans l'aperçu est le contrôle à faire avant de confirmer : s'il diffère du loyer
facturé aujourd'hui, le trimestre de départ ou la méthode du fichier est à revoir.

### Préparer le fichier d'import à partir de factures

Le dossier `skills/reprise-baux-depuis-factures/` contient une procédure pour Claude (`SKILL.md`), utilisable
dans une conversation hors de ce dépôt : on lui fournit les factures de loyer d'un dossier, elle rend le
classeur d'import, feuille « Baux », et une feuille « Contrôle » qui dit pour chaque valeur si elle a été lue,
calculée, déduite ou reste à confirmer. Son script contrôle le fichier avec les règles de l'import ; un test du
dépôt vérifie que ses colonnes restent celles de la console.

La colonne « Reprise : historique à porter sur les factures » reçoit les lignes de révision de la mention
des anciennes factures, une par ligne. La console écrit elle-même l'indice et le loyer de départ, puis les
révisions qu'elle calcule.

### Reprendre un ancien classeur

```bash
python -m console importer suivi/SCI_DES_HALLES_indexation_loyers.xlsx --dossier HALLES --variable-jeton PENNYLANE_TOKEN_HALLES
```

Opération de migration, une fois par société : les baux, leurs paramètres, les gels et leurs commentaires passent
dans la console. Le classeur n'est plus relu ensuite.

### Production et test

Une base porte sa nature, production ou test. La base de test se crée par copie de la production
(`python -m console copier-vers-test`, ou `lancer_console_test.bat` sur Windows), s'affiche avec un ruban sur
toutes les pages, a ses propres sessions, et simule toute création d'abonnement : aucune écriture ne part vers
Pennylane depuis une base de test, même écriture activée et jeton présent. Détail dans
[installation.md](installation.md).

### Mettre à jour les indices INSEE

Deux voies, qui se complètent :

| Voie | Quand | Où vont les valeurs |
|---|---|---|
| Relevé hebdomadaire du dépôt | Chaque lundi, sans intervention ; le poste le reçoit par « Fetch origin » puis « Pull » | `data/indices/indices_insee.csv`, suivi par Git, sur la branche de travail et sur `production` |
| Bouton « Actualiser » | À la demande : après avoir relu Pennylane, la console interroge l'INSEE (vingt secondes d'attente au plus) | `data/indices/indices_insee_local.csv`, propre au poste, ignoré par Git |

« Actualiser » ne touche jamais au fichier suivi : GitHub Desktop ne voit aucune modification locale et le « Pull »
suivant passe sans conflit. La console lit les deux fichiers et retient, pour chaque trimestre, la valeur relevée
le plus récemment. Seules les valeurs nouvelles ou révisées par l'INSEE sont écrites ; un relevé sans nouveauté
n'écrit rien. Si l'INSEE ne répond pas, les indices connus restent en place et « À faire » le signale. L'issue du
dernier relevé se lit sur la page « Indices » du paramétrage ; chaque valeur nouvelle est tracée dans l'historique.

Dès qu'un indice attendu arrive, par l'une ou l'autre voie, les loyers révisés sont calculés et les lignes
concernées passent de « Indice attendu » à « À valider ».

### Sauvegarder

La base est désormais la source de vérité. `python -m console sauvegarder` en fait une copie horodatée dans
`data/sauvegardes`. Les pièces jointes sont des fichiers à part, dans le dossier `pieces` à côté de la base :
les deux sont à sauvegarder, et aucun n'est versionné.

## Se repérer dans la console

La navigation suit le parcours : je vois, j'agis, je contrôle. Le paramétrage, fait une fois par société, est à part.

```
 À faire │ Sociétés │ Contrôle Pennylane │ Paramétrage
    │         │
    │         └─ une carte par société ─► accès direct : Révisions · Abonnements · Journal · États
    │              └─ fiche société : Baux · Révisions · Abonnements · Journal · États · Paramétrage
    │                   └─ fiche du bail (cycle, révisions, factures, pièces)
    └─ toutes les réindexations, par date d'effet : une ligne, une action
```

| Écran | Question | Ce qu'on y fait |
|---|---|---|
| À faire (accueil) | Quelle est la prochaine action ? | Toutes les réindexations à venir, toutes sociétés, triées par date d'effet : société, locataire, indice et son statut, loyer actuel, loyer révisé, avancement, et une seule action. Cinq compteurs filtrent la liste (à valider, courriers, à créer, bloquées, indice attendu). Les écarts du contrôle Pennylane y remontent en bandeau. Les révisions passées restant à répercuter sont dans un second tableau |
| Sociétés | Où en est chaque société ? | Une carte par société : ce qui l'attend, et les liens directs vers ses révisions, abonnements, journal et états. Recherche d'un bail. États du portefeuille |
| Fiche société · Baux | Quels baux ? | Le tableau des baux, « Nouveau bail », la synthèse des dépôts de garantie |
| Fiche société · Révisions | Que faire sur cette société ? | Le même tableau qu'« À faire », pour elle seule, sur douze mois par défaut |
| Fiche société · Abonnements | Que facture Pennylane, que faut-il créer ? | Les abonnements lus dans Pennylane (en cours, programmés, terminés, sans bail), puis ce qui est à créer : prêts, bloqués, pas encore créables, à jour ; produits de facturation et paiement |
| Fiche société · Journal | Que s'est-il passé ? | Le suivi des révisions (ancien loyer, indice, nouveau loyer, date d'effet, validation : date, commentaire, utilisateur ; courrier ; création), les envois à Pennylane, les dernières actions. Ce n'est pas un journal comptable |
| Fiche société · États | Que remettre au gérant ? | Loyers des douze prochains mois, situation des loyers, réindexations de l'année ; PDF pour le client, Excel pour le cabinet |
| Fiche société · Paramétrage | Le préalable | Connexion Pennylane, rattachement des baux aux clients, coordonnées |
| Contrôle Pennylane | Tout est-il cohérent ? | Inchangé : un statut par société, puis les écarts regroupés par nature |
| Paramétrage | Ce qui se fait une fois | Sociétés et état de leur connexion, import, indices INSEE, comptes, journal technique des envois |

**Une seule action par ligne**, dans cet ordre : rattacher le client ; attendre l'indice (aucune action) ; valider ;
envoyer le courrier ; créer l'abonnement au nouveau loyer ; facturer le rappel ; lever un blocage. « Valider » et
« Courrier » s'ouvrent sur place, sans quitter la liste.

**Deux outils de lot**, ouverts depuis « À faire » : « Courriers en lot » (ZIP, puis datage) et « Créations en lot »
(abonnements et rappels prêts, toutes sociétés, confirmés par le nombre de lignes cochées).

**La fiche du bail** s'ouvre sur son cycle : client Pennylane, réindexation, validation du bailleur, courrier au
locataire, abonnement suivant, rappel de loyer, dépôt de garantie. Chaque étape a son état et, s'il y a quelque chose
à faire, le bouton qui y mène.

Les anciennes adresses renvoient au bon endroit : `/reindexations` vers « À faire » (ou l'onglet « Révisions » de la
société demandée), `/abonnements?dossier=X` et `/etats?dossier=X` vers les onglets de la société X.

### La validation du bailleur

Quand l'indice est publié, la console calcule le loyer révisé et la révision passe « en attente de validation
bailleur ». Valider, c'est matérialiser la décision du bailleur, d'un seul geste :

| Champ | Règle |
|---|---|
| Décision | Appliquer la réindexation, la geler sans rattrapage, ou la geler avec rattrapage possible |
| Validée le | Obligatoire, pas dans le futur |
| Commentaire | Obligatoire : par qui et par quel canal (« vu avec le gérant par téléphone », « OK par mail du … ») |
| Utilisateur | Celui qui est connecté, enregistré automatiquement |

Pas de signature électronique ni de pièce jointe. **Après validation seulement** : le courrier entre dans le lot
des courriers à envoyer, et la création de l'abonnement ou du rappel passe son contrôle « Révision validée par le
bailleur », bloquant sinon. Avant validation, le PDF du courrier reste consultable comme projet, à montrer au
bailleur.

Trois précisions :

- **Révisions antérieures à la mise en service.** La date de première ouverture de cette version est inscrite dans
  la base. Une révision dont la date d'effet la précède est « réputée validée » : la facturation déjà en place n'est
  pas bloquée. Une décision saisie avant cette version (un gel, par exemple) vaut validation, à sa date et par son
  auteur.
- **Bail aux valeurs importées**, que la console ne calcule pas : la validation s'enregistre sur la date de la
  révision, et seule la décision « Appliquer » est proposée. Un gel suppose de compléter les paramètres du bail.
- **Modifier une validation** : depuis le tableau des révisions de la fiche du bail. Chaque changement est tracé dans
  l'historique.

### Rattacher les baux à leurs clients Pennylane

À chaque « Actualiser », la console relit la liste des clients de la société dans Pennylane et la conserve. Le
client d'un bail se choisit alors par son nom, jamais par son numéro :

- dans le formulaire du bail, liste « Client Pennylane » ; la liste « Abonnement Pennylane » ne sert que si un
  même client porte plusieurs baux ;
- dans l'onglet « Clients Pennylane » de la société, tous les baux d'un coup : chaque bail a sa liste, la
  console présélectionne le client dont le nom ressemble à celui du locataire (« Suggestion », à confirmer en
  enregistrant). Rien n'est rattaché sans cet enregistrement, et chaque changement est tracé à l'historique.

Le même onglet liste les clients Pennylane sans bail, avec « Créer le bail » : le formulaire reprend le nom du
client et, s'il a un abonnement actif, la périodicité, le loyer et les charges ventilés d'après ses lignes.

Un client dont le nom n'a pas pu être lu (droit de lecture des clients absent du jeton) reste proposé sous le
libellé de son abonnement. Le format de la liste des clients renvoyée par Pennylane n'a pas été vérifié sur une
réponse réelle : la lecture du nom est tolérante.

## La liste « Tous les baux » (recherche depuis « Sociétés »)

La colonne « État » de cette liste dit si la facturation suit le bail. Le règlement des factures n'est pas suivi
par la console : ni écart d'impayé, ni relevé, ni courrier de régularisation. La fiche du bail liste les factures
(date, numéro, origine, montants, brouillon ou émise) pour montrer d'où vient chacune.

La console s'ouvre sur la liste de tous les baux, regroupés par société. Chaque société se déplie d'un clic,
ou toutes à la fois. Aucun total de loyers ni de chiffre d'affaires : seulement ce qui est à corriger et les
réindexations à piloter.

| Filtre | Effet |
|---|---|
| Les quatre tuiles | À corriger, à régulariser, réindexations à préparer (indice publié, sous 90 jours), en attente d'indice. Un clic filtre, un second retire le filtre |
| Réindexation | Mois en cours, mois prochain, trimestre à venir (trois prochains mois), année civile en cours ou suivante, période personnalisée. Ne garde que les baux qui ont une réindexation dans la période, triés par date |
| Indice | Publié, ou pas encore publié, pour la réindexation affichée |
| Recherche | Société, code du bail, locataire, local |

Les filtres se combinent, et les tuiles conservent les autres. Pour chaque bail, la colonne de réindexation
donne la date, l'indice attendu, s'il est publié, le nouveau loyer et la variation, le courrier (à éditer ou
envoyé le) et l'abonnement suivant (créé, ou à créer). Chaque société porte ses liens (ouvrir la société,
clients Pennylane, nouveau bail, situation PDF), chaque bail les siens (voir, modifier, abonnement, rappel).
Un bail sans client Pennylane le signale par un lien « Client Pennylane à rattacher ».

Une réindexation passe par quatre états : « attendre l'indice », « indice attendu » si la date est dépassée,
« à préparer » dès que l'indice est publié ou qu'un gel est décidé, « prête » quand le courrier est daté comme
envoyé et que l'abonnement suivant existe dans Pennylane.

### Créer un bail à partir d'un abonnement Pennylane

Un abonnement sans bail apparaît sur l'accueil, dans sa société (filtre « À régulariser »), avec le lien
« Créer le bail à partir de cet abonnement ». Le formulaire reprend le client, la périodicité, le lien vers
l'abonnement, et ventile ses lignes : celles qui parlent de charges ou de provision forment la provision sur
charges, celles qui parlent de loyer forment le loyer, la TVA de la ligne de loyer donne le taux. Le loyer
pré-rempli est celui facturé aujourd'hui : si le bail a déjà été révisé, saisir le loyer d'origine ou la reprise.
La date d'effet et l'indice restent à saisir d'après le bail.

## Le principe de facturation : un abonnement par période d'indexation

**Quand l'abonnement suivant est-il proposé ?** Dès que le loyer révisé est connu (indice publié) et que la période
suivante est bien celle de la révision, quelle que soit l'échéance : l'abonnement démarre de toute façon à sa date ;
sinon, 45 jours avant le terme de l'abonnement en cours. La période suivante commence à la première échéance qui suit ce terme, calculée d'après le
début et la périodicité de l'abonnement en cours : un abonnement facturé le 1er et clos le 31/12 se poursuit le
01/01. Avant ce délai, « Préparer dès maintenant », dans l'onglet « Abonnements » de la société, ouvre la même
préparation, avec les mêmes contrôles.

**Où voir et créer les abonnements d'une société ?** Dans sa fiche, onglet « Abonnements » : en haut ceux lus dans
Pennylane, en dessous ce qui est à créer, en lot ou un à un par « Voir et créer ». L'onglet dit aussi pourquoi un
abonnement n'est pas encore créable (validation du bailleur, indice attendu, terme de l'abonnement en cours). Depuis
« À faire », le bouton « Créer l'abonnement au nouveau loyer » d'une révision validée mène à la même page de création.
La console ne modifie jamais un abonnement existant : elle crée celui de la période suivante.

La question « comment changer le loyer à la date anniversaire » est réglée par la structure, pas par une
intervention : chaque abonnement est créé avec un nombre d'occurrences (`recurring_rule.count`) qui s'arrête
juste avant la prochaine révision. Il se termine seul. La console voit le terme approcher, calcule le début et
le nombre d'occurrences de la période suivante, et affiche le corps de l'abonnement à créer au loyer révisé.

| Situation | Ce que la console affiche |
|---|---|
| Abonnement en cours au bon loyer, borné à la révision | Conforme |
| Abonnement en cours sans terme, ou qui dépasse la révision | À traiter : le nombre d'échéances facturées à l'ancien loyer après la réindexation, et la date où l'abonnement aurait dû s'arrêter. La création de l'abonnement suivant est bloquée tant qu'il n'est pas raccourci dans Pennylane |
| Dernière occurrence à moins de 45 jours du début de la période suivante | À traiter : préparer la période suivante |
| Révision passée, abonnement resté à l'ancien loyer | Bloquant, avec le rappel de loyer à facturer |
| Abonnement terminé et rien derrière, ou bail sans abonnement | Bloquant : le loyer n'est plus facturé |
| Occurrence passée sans facture | Bloquant |
| Facture en brouillon depuis plus de 7 jours | À traiter |
| Abonnement actif sans bail au référentiel | À traiter |
| Abonnement suivant qui chevauche l'abonnement en cours, ou échéance couverte par aucun des deux | Bloquant |
| Abonnement suivant à un autre montant que le loyer révisé | Bloquant |
| Abonnement facturé à un autre client que celui du bail | Bloquant |
| Abonnement actif après la sortie du locataire | Bloquant |
| TVA des lignes de l'abonnement différente du bail | À traiter |
| Factures de l'abonnement émises sans brouillon | Information |

## Démarrer

```bash
pip install -r requirements.txt
python -m console demo                 # portefeuille fictif : 10 sociétés, 78 baux, anomalies réalistes
python -m console utilisateur creer    # premier compte, administrateur
python -m console serve                # http://127.0.0.1:8000
```

Sur Windows, sans ligne de commande : double-clic sur `lancer_console.bat`, voir [installation.md](installation.md).

## Raccorder un dossier à Pennylane

Société, onglet « Connexion Pennylane ».

1. **Déposer le jeton de lecture** : un administrateur le colle une fois dans la page. Il est rangé dans le coffre
   du système (sous Windows, le Gestionnaire d'identification), protégé par la session de l'utilisateur. Il
   n'entre ni dans la base ni dans les sauvegardes, et la console ne le réaffiche jamais. Aucune variable
   d'environnement à créer sur le poste.
2. **Tester la connexion** : deux lectures, aucune écriture. L'identité du jeton (`GET /me`), puis une page
   d'abonnements. La page affiche le code de chaque réponse, la réponse brute de l'identité, et si elle porte la
   marque d'un environnement de test Pennylane.

Sur un serveur, où il n'y a pas de coffre, le jeton se fournit par une variable d'environnement du nom
`PENNYLANE_TOKEN_CODE`. Quand les deux existent, la variable passe devant.

Pour s'exercer sans enjeu : créer son environnement de test dans Pennylane (« Mon compte », « Environnements de
test »), y générer un jeton (« Paramètres entreprise », « Connectivité », onglet « Développeurs »), puis créer
dans la **base de test** de la console un dossier `SANDBOX` et y déposer ce jeton.

## Passer aux dossiers réels

```bash
# 1. créer le dossier et ses baux dans la console (ou reprendre un ancien classeur, voir plus haut)
python -m console --base data/cabinet.sqlite serve

# 2. jetons : un jeton API Entreprise v2 par dossier, en lecture seule, déposé depuis la page
#    « Connexion Pennylane » de la société (ou, sur un serveur : export PENNYLANE_TOKEN_HALLES=…)

# 3. collecte
python -m console --base data/cabinet.sqlite synchroniser
```

La démonstration et les dossiers réels ne se mélangent pas : `python -m console demo` refuse de s'exécuter sur
une base qui contient un dossier réel, et un dossier fictif ne déclenche jamais d'appel à Pennylane.

Le rapprochement d'un bail avec son abonnement se fait par l'identifiant d'abonnement saisi sur le
bail, à défaut par le client Pennylane ; si un client porte plusieurs baux, l'abonnement va au bail dont le loyer
par échéance est le plus proche.

## Ce qui est vérifié, ce qui ne l'est pas

| Brique | État |
|---|---|
| Règles de rapprochement, rappel de loyer, proposition d'abonnement | Testées |
| Verrous de la création d'abonnement, réponse perdue, refus de Pennylane | Testés contre un faux Pennylane, 9 tests |
| Saisie d'un bail, calcul, gel, courrier PDF, pièces jointes, historique, sauvegarde | Testés, 11 tests |
| Import en lot : modèle, aperçu, confirmation, tout ou rien, fichiers refusés | Testé, et parcours vérifié dans un navigateur |
| Base de test : copie, marquage, sessions distinctes, aucune écriture vers Pennylane | Testé, 4 tests |
| Comptes, rôles, session, blocage après échecs, mot de passe provisoire | Testés, 7 tests, et parcours vérifié dans un navigateur |
| Lanceur `lancer_console.bat` et notice Windows | **Non essayés sur Windows** |
| Reprise d'un ancien classeur | Testée : la console retrouve les loyers du classeur de démonstration |
| Pages web et API JSON | Testées |
| Forme d'un abonnement lu dans Pennylane | Alignée sur l'OpenAPI « Create a billing subscription » fournie par le cabinet |
| Lecture des abonnements : pagination par curseur, champs, valeurs nulles | Conforme à l'OpenAPI « List billing subscriptions » du 2026-05-27, fournie par le cabinet |
| Lecture des factures : pagination, champs, valeurs nulles, filtre sur la date | Conforme à l'OpenAPI « List customer invoices » du 2026-05-27, fournie par le cabinet. Les factures de plus de 36 mois ne sont pas collectées |
| Avoirs, proformas et devis présents dans la liste des factures | Collectés avec leur statut, écartés du rapprochement. **Signe des montants d'un avoir : inconnu** |
| Environnement de test Pennylane (Sandbox) | Existe selon le centre d'aide : un dossier de démonstration par utilisateur, nommé « Sandbox - votre email », avec son propre jeton d'API. La console sait tester la connexion d'un dossier en lecture seule et reconnaître cette marque. **Schéma de la route d'identité non vérifié** ; aucune création n'y a encore été faite |
| Jeton cabinet | La doc indique qu'un jeton cabinet est accepté sur l'API v2 avec l'en-tête `X-Company-Id`. Non exploité : la console utilise un jeton par dossier |
| Appel réel à Pennylane, en lecture | Exécuté le 24/11/2026 sur un environnement de test Pennylane : la liste des abonnements a été lue et rapprochée. La liste des factures a été appelée sans erreur ; son contenu n'a pas encore été observé |
| Facture de rappel en brouillon | Corps conforme à l'OpenAPI « Create a customer invoice » fournie par le cabinet ; parcours testé contre un faux Pennylane, 5 tests |
| Créations en lot, reprise des paramètres de l'abonnement existant, mention de suivi, chaînage des factures | Testés, 10 tests, dont trois contre un faux Pennylane ; parcours vérifié dans un navigateur sur une base de test |
| Lecture des lignes et des sections d'un abonnement | Conforme aux OpenAPI « List invoice lines for a billing subscription » et « List the invoice line sections of a billing subscription » du 2026-05-27, fournies par le cabinet. **Jamais exécutée pour de vrai** |
| Référence externe relue dans la liste des factures | Champ `external_reference` supposé présent dans la réponse de « List customer invoices » : le filtre sur ce champ est documenté, sa présence dans la réponse **reste à constater** |
| Création d'une ligne portant à la fois un produit et un prix | Le schéma l'admet. **À constater sur un dossier d'essai** que Pennylane garde le prix envoyé : la console compare le montant de la réponse au montant envoyé et signale tout écart au journal |
| Appel réel à Pennylane, en écriture | **Jamais exécuté** |

Tout ce qui parle à Pennylane en lecture est isolé dans `console/pennylane_api.py`, fonctions
`normaliser_abonnement`, `normaliser_facture` et `_pages`. C'est le seul fichier à ajuster au premier essai réel.

## Ce que la console écrit dans Pennylane

Deux créations, et rien d'autre. Par défaut, ce qui est créé reste à valider dans Pennylane ; le mode de
finalisation des factures d'un abonnement se règle société par société (voir plus bas).

| Création | Quand | Ce qui naît dans Pennylane |
|---|---|---|
| Abonnement de la période suivante | Terme de l'abonnement en cours, ou révision à répercuter | Un abonnement dont les factures naissent selon le mode de finalisation de la société : en brouillon par défaut |
| Facture de rappel | Révision non répercutée : l'abonnement est resté à l'ancien loyer | Une facture en brouillon, toujours, du montant dû depuis la date de révision |

La facture de rappel couvre toutes les échéances de l'abonnement resté à l'ancien loyer, de la date de révision
à son terme. Elle exige donc que cet abonnement soit borné : sinon il continuerait à l'ancien loyer et le rappel
serait incomplet. Un seul rappel par bail et par révision. Elle porte une référence externe,
`console-DOSSIER-BAIL-rappel-DATE`, que la console recherche dans Pennylane avant de créer : une facture déjà
présente sous cette référence bloque l'envoi. Un rappel négatif, quand le loyer baisse, est refusé : c'est un
avoir, à établir à la main.

Les verrous sont les mêmes pour les deux créations, décrits ci-dessous.

### Le mode de finalisation

Les trois modes de l'écran « Mode de finalisation » de Pennylane, réglés société par société dans l'onglet
« Connexion Pennylane », par un administrateur.

| Mode | Valeur envoyée | Effet sur chaque facture de l'abonnement |
|---|---|---|
| Un brouillon de facture (défaut) | `awaiting_validation` | Naît en brouillon : relue et validée dans Pennylane avant tout envoi |
| Une facture finalisée | `finalized` | Finalisée à sa date, sans relecture ; non envoyée par Pennylane |
| Une facture finalisée et envoyée | `email`, avec `email_settings` | Finalisée et envoyée par courriel au locataire, sans relecture |

Hors brouillon, plus personne ne relit la facture avant qu'elle parte. La console compense par la visibilité :

- le choix d'un mode sans relecture se confirme par une case, et la modification est tracée ;
- le mode s'affiche en bandeau sur la page de préparation de l'abonnement, en pastille rouge « sans relecture »
  sur chaque ligne à créer, dans la confirmation du lot et sur la fiche de l'envoi ;
- un mode différent de celui de l'abonnement en cours est signalé par un avertissement ;
- le corps envoyé doit porter le mode réglé pour la société, sinon l'envoi est refusé ;
- le mode que Pennylane renvoie est comparé au mode demandé, comme le montant : un écart est inscrit au journal.

L'abonnement commence toujours après la date du jour : un écart constaté à la création se corrige dans
Pennylane avant la première occurrence.

Destinataires du mode « finalisée et envoyée » : ceux de l'abonnement existant sont repris ; à défaut, la
console n'en envoie aucun et Pennylane utilise ceux de la fiche du client (c'est ce que dit le schéma de
« Create a billing subscription »). Le même schéma exige qu'un modèle de courriel soit configuré dans les
paramètres de la société. Le modèle de courriel de l'abonnement existant ne peut pas être repris : le schéma
de création ne le prévoit pas. Rien de cela n'a encore été exécuté contre Pennylane.

### Ce qui est repris de l'abonnement existant

La création ne réinvente rien de ce que l'abonnement en place porte déjà. À chaque collecte, la console lit
les paramètres de l'abonnement en cours (à défaut du dernier terminé) et ses lignes de facture.

| Élément | Nouvel abonnement | Facture de rappel |
|---|---|---|
| Conditions et moyen de paiement | Repris, modifiables sur la page de création | Conditions reprises : elles fixent l'échéance |
| Modèle de facture, langue, devise, texte libre | Repris | Repris |
| Libellé, objet, description | Repris | Propres au rappel |
| Lignes | Recopiées à l'identique, produit compris ; seul le prix de la ligne de loyer change | Une ligne, avec l'unité, la TVA et le produit de la ligne de loyer |
| Mention spéciale | Remplacée par le suivi des révisions ; ses lignes bancaires (IBAN, BIC) sont reportées à la fin | Phrase du rappel, puis suivi des révisions, puis les mêmes lignes bancaires |
| Mode de finalisation | Celui réglé pour la société, brouillon par défaut ; un mode différent de l'abonnement existant est signalé | Toujours brouillon |
| Destinataires du courriel | Repris, en mode « finalisée et envoyée » | Sans objet |

La ligne de loyer est reconnue ainsi : la ligne dont le montant est la provision sur charges du bail est la
ligne de charges ; la plus forte des autres est le loyer ; toute autre ligne est recopiée telle quelle et
signalée. Quand la console ne peut pas désigner la ligne de loyer avec certitude (lignes non lues, aucune
ligne égale à la provision du bail, remise, quantité différente de 1), elle ne recopie pas les lignes : elle
construit les siennes d'après le bail et l'écrit dans les contrôles. Une remise n'est jamais reconduite.

### Conditions et moyen de paiement

L'abonnement Pennylane accepte deux réglages de paiement, et deux seulement :

| Champ | Valeurs possibles |
|---|---|
| Conditions de paiement (`payment_conditions`) | à réception, 7, 15, 30 jours, 30 jours fin de mois, 45 jours, 45 jours fin de mois, 60 jours |
| Moyen de paiement (`payment_method`) | hors prélèvement (`offline` : le locataire paie de lui-même), prélèvement GoCardless, prélèvement SEPA du compte pro Pennylane |

Par défaut, la création reprend ceux de l'abonnement existant du locataire. La carte « Conditions et moyen de
paiement » de la page de création permet d'en choisir d'autres pour cet abonnement ; le choix fait partie du
corps affiché et de son empreinte, et se reconduit de lui-même aux périodes suivantes puisque l'abonnement
créé devient le modèle. Un choix différent de l'abonnement existant est signalé dans les contrôles, sans
bloquer. Pour un prélèvement, les contrôles rappellent ce que dit le schéma : le prélèvement SEPA du compte
pro suppose une adresse électronique du client, sauf mandat SEPA Core déjà actif ou demandé. La console ne
lit pas les mandats. La création en lot reprend toujours l'abonnement existant.

Après la création, le journal signale un écart si Pennylane a retenu d'autres conditions ou un autre moyen que
ceux envoyés.

### Les coordonnées bancaires et le modèle de facture

Les coordonnées bancaires imprimées sur les factures viennent du **pied de page du modèle de facture** de Pennylane.
L'abonnement ne désigne ce modèle que par son numéro. La console ne contrôle donc pas l'IBAN : aucun écart, aucune
ligne de contrôle à la création.

| Ce que la console fait | Où |
|---|---|
| Reconduire le numéro du modèle de facture de l'abonnement existant | Création : visible dans « Paramètres repris » et dans le corps exact |
| Vérifier que Pennylane a retenu le modèle demandé | Journal, après la création |
| Montrer le modèle utilisé par les abonnements en cours | Onglet « Abonnements » de la société, carte « Modèle de facture et paiement » ; page « Contrôle Pennylane », tableau « Modèles de facture utilisés », tout en bas, pour information |

La console lit le **numéro** du modèle, pas son contenu : elle n'affiche pas le texte du pied de page. Un même
numéro de modèle, c'est un même pied de page. Le tableau signale, sans en faire un écart, une société dont les
abonnements désignent plusieurs modèles, ou dont certains n'en désignent aucun (Pennylane applique alors le modèle
par défaut). Il montre aussi le « texte libre » des abonnements quand il y en a un.

Garde-fou conservé, silencieux : si un IBAN est écrit en toutes lettres dans un texte de l'abonnement existant
(mention spéciale, texte libre, ligne), il est reporté dans ce qui est créé. La création n'est bloquée que s'il ne
pouvait pas l'être ; tant que rien ne se perd, rien ne s'affiche. La console ne lit ni les mandats de prélèvement,
ni les comptes bancaires de Pennylane.

### Le nom de l'abonnement

L'abonnement créé ne reprend pas le nom de l'abonnement existant, souvent « Facture » suivi du nom du client. Il
reçoit un nom qui le fait reconnaître dans la liste de Pennylane sans l'ouvrir : le code du bail, le début de la
désignation du local, la période couverte, et ce qui fixe le loyer de cette période.

| Cas | Nom |
|---|---|
| Période qui suit une révision | `Loyer B04 – Acajou – 01/2027 à 12/2027 – ILC révisé au 01/01/2027` |
| Période avant la prochaine révision | `Loyer B01 – 12 rue des Halles – 01/2027 à 03/2027 – ILC, loyer en vigueur` |
| Bail à loyer fixe | `Loyer B02 – 12 rue des Halles – 12/2026 à 11/2027 – loyer fixe` |

Le nom du client n'y figure pas : Pennylane l'affiche déjà. Le nom est montré sur la page de préparation, avant
la création. L'objet et les lignes de la facture, eux, restent ceux de l'abonnement existant.

### La mention de suivi des révisions

Pour un bail calculé par la console, la mention portée sur les factures est produite par elle :

```
ILC 2019 T1 : 114,64
Loyer de base : 1 160,00 € HT par mois
Premier loyer : décembre 2019
Révision au 01/12/2022 : ILC 2022 T1 : 120,61 contre 2019 T1 : 114,64, soit +5,21 % ; loyer porté à 1 220,41 € HT par mois.
Prochaine ré-indexation triennale du loyer au 01/12/2025.
```

Les montants sont ceux d'une échéance. Une révision plafonnée, gelée ou en attente d'indice est dite comme
telle. Au-delà de quatre révisions, les plus anciennes sont résumées par le loyer qu'elles ont donné. Pour un
bail repris en cours, la console ne connaît pas les révisions d'avant la reprise : elle recopie le texte saisi
dans le champ « Historique à reporter sur les factures » du bail, à défaut le loyer constaté à la reprise. La
mention figure sur la page du bail et sur la page de confirmation, avant tout envoi. Comme un abonnement ne
couvre qu'une période d'indexation, sa mention reste exacte pendant toute sa durée.

### Le lien entre une facture Pennylane et un bail

| Facture | Comment la console sait à quel bail elle appartient |
|---|---|
| Générée par un abonnement | Pennylane inscrit l'abonnement sur la facture ; l'abonnement est rattaché au bail |
| Rappel créé par la console | Référence externe `console-DOSSIER-BAIL-rappel-DATE` inscrite sur la facture, et journal des envois |
| Autre facture du client | Rattachée au client du bail, marquée « Hors abonnement » |

Un abonnement se rattache à un bail dans cet ordre : créé par la console pour ce bail (journal des envois),
identifiant inscrit sur le bail, client Pennylane du bail. Créer l'abonnement de la période suivante ne
demande donc aucune modification du bail. La page du bail affiche l'origine de chaque facture.

### Créer en lot

« Créations en lot », ouvert depuis « À faire », liste tout ce que la console propose de créer, tous dossiers confondus, avec
l'état de ses contrôles. Une ligne prête est cochée d'office, sauf si elle porte un avertissement. La
confirmation consiste à saisir le nombre de lignes cochées. Chaque création passe ensuite par le même chemin
qu'une création unitaire : contrôles rejoués, empreinte du corps, journal. Pennylane est relu une fois par
dossier avant le lot et une fois après. Une ligne dont la situation a changé depuis l'affichage est écartée
sans arrêter le lot ; le lot s'arrête à la première création que Pennylane ne confirme pas.

## Créer un abonnement depuis la console

Règle de construction : **ne rien faire qui puisse mettre des données en danger.** Elle se traduit ainsi.

| Verrou | Effet |
|---|---|
| Aucun code de modification, d'arrêt ni de suppression | La console ne sait que créer un abonnement nouveau. Les données existantes de Pennylane ne sont jamais touchées. Un test vérifie qu'aucun verbe PUT, PATCH ou DELETE n'existe dans le code. |
| Écriture désactivée par défaut, dossier par dossier | Sans jeton d'écriture, un dossier reste en lecture seule. Un administrateur dépose ce jeton dans l'onglet « Connexion Pennylane » de la société, en cochant l'autorisation ; il va au coffre du système, jamais dans la base. |
| Jeton d'écriture distinct et vérifié | Il doit différer du jeton de lecture, porter le droit d'écriture des abonnements ou des factures clients, et ouvrir la même société Pennylane (comparaison de l'identifiant de société renvoyé par la route d'identité). Sinon il est refusé et retiré du coffre. La même comparaison est refaite avant chaque création, au plus toutes les dix minutes. |
| Base de test : Sandbox seulement | Depuis une base de test, une création n'est réelle que pour un dossier qu'un administrateur a déclaré environnement de test Pennylane, déclaration acceptée seulement si Pennylane le confirme (société immatriculée « sandbox-… » ou nommée « Sandbox… »), et revérifiée avant chaque création. Tout le reste est simulé. |
| Factures en brouillon par défaut | Le mode `awaiting_validation` vaut tant qu'un administrateur n'a pas réglé un autre mode pour la société, avec confirmation. Un corps qui ne porte pas le mode réglé pour la société est refusé. La facture de rappel est toujours un brouillon. |
| Relecture de Pennylane juste avant l'envoi | Les contrôles portent sur l'état du moment, pas sur celui de la veille. |
| Contrôles bloquants | Client identifié, début dans le futur, abonnement borné à une période d'indexation du bail (un, deux ou trois ans), loyer de la période connu, aucun chevauchement, aucun envoi antérieur, montant cohérent à 15 % près avec l'abonnement précédent. |
| Ce qui est affiché est ce qui est envoyé | Empreinte du corps exact. Si la situation change entre l'affichage et la confirmation, l'envoi est refusé. |
| Confirmation saisie à la main | Création unitaire : taper le code du bail. Création en lot : taper le nombre de créations cochées. |
| Montant relu | Le montant hors taxes de la réponse de Pennylane est comparé au montant envoyé ; un écart est écrit au journal. |
| Journal écrit avant l'appel | Chaque tentative laisse une trace avec le corps exact, même si la réponse se perd. |
| Réponse perdue | L'envoi est marqué « incertain » et tout nouvel essai pour ce bail est bloqué jusqu'à relecture de Pennylane. |

Deux refus méritent une explication, parce qu'ils sont voulus :

- **Abonnement en cours sans terme.** La console ne l'arrêtera pas à ta place. Il faut le clore dans Pennylane, puis actualiser.
- **Loyer révisé inconnu.** Si la période proposée commence à la date anniversaire et que l'indice n'est pas publié, la console ne crée rien : elle ne facture pas un loyer qu'elle ne connaît pas.

### Ce qui reste à constater sur un dossier d'essai

- L'appel de création **n'a jamais été exécuté pour de vrai**. Le parcours est testé contre un faux Pennylane,
  qui répond à la route d'identité au format constaté le 09/12/2026 sur un environnement de test.
- Le schéma permet d'imposer des **factures** en brouillon. Il ne contient aucun champ demandant que
  l'**abonnement** lui-même naisse en brouillon. Son statut de création est lu dans la réponse et affiché
  dans le journal : c'est le premier point à regarder.
- Le **pied de page** imprimé sur la facture : il dépend du modèle de facture de Pennylane, dont la console ne lit
  que le numéro. À constater sur la première facture d'un abonnement créé par la console.
- Risque résiduel, à connaître : un abonnement créé à tort reste un objet à arrêter à la main dans Pennylane.
  En mode brouillon, ses factures seraient des brouillons ; dans tous les modes, aucune ne naît avant la date
  de début, toujours future.

### Mise en service prudente

1. Dans la Sandbox Pennylane, créer un second jeton, droits « billing_subscriptions » et « customer_invoices » en
   écriture, rien d'autre.
2. Console de test, société de la Sandbox, onglet « Connexion Pennylane » : déposer ce jeton d'écriture, puis
   « Vérifier et déclarer » l'environnement de test.
3. Actualiser, puis créer un abonnement sur un bail d'essai et contrôler dans Pennylane le statut de
   l'abonnement créé, le montant retenu et les factures générées.
4. Seulement ensuite, en production, déposer le jeton d'écriture d'un premier dossier réel.

## Comptes et connexion

Chaque personne a un compte : identifiant et mot de passe. Rien n'est servi sans session, hormis la page de
connexion. Installation pas à pas sur un poste Windows : [installation.md](installation.md).

| Rôle | Ce qu'il permet |
|---|---|
| Lecture | Consulter tout, ne rien modifier |
| Gestion | Saisir les baux, geler une révision, joindre des pièces, éditer les courriers, relancer la collecte |
| Validation | Gestion, plus la création d'abonnements dans Pennylane |
| Administrateur | Validation, plus la gestion des comptes |

```bash
python -m console utilisateur creer                      # le premier compte est administrateur
python -m console utilisateur lister
python -m console utilisateur mot-de-passe IDENTIFIANT   # secours si le seul administrateur a oublié le sien
```

Les autres comptes se créent dans la console, page « Comptes », avec un mot de passe provisoire à changer à la
première connexion. Un compte ne se supprime pas, il se désactive : l'historique garde son nom.

## Sécurité

| Sujet | Ce qui est en place |
|---|---|
| Mots de passe | 12 caractères au moins. La base ne garde qu'une empreinte scrypt salée (N = 2^17), jamais le mot de passe ; une empreinte plus ancienne est recalculée à la connexion |
| Essais répétés | Compte bloqué 15 minutes après 5 échecs, blocage tracé dans l'historique. Le message est le même pour un identifiant inconnu, un mot de passe faux et un compte bloqué |
| Session | 12 heures. Témoin inaccessible aux scripts de la page ; la base ne garde que l'empreinte du jeton |
| Changement de rôle, désactivation, nouveau mot de passe | Les sessions du compte sont fermées à l'instant |
| Formulaire posté depuis un autre site | Refusé : l'en-tête `Origin`, à défaut `Referer`, doit désigner la console |
| Traçabilité | L'historique des baux et le journal des envois portent l'identifiant de l'auteur |
| Écritures simultanées | Une requête à la fois sur la base |
| Jetons Pennylane | Ni dans la base ni dans le dépôt : ils vivent dans le coffre du système ou dans une variable d'environnement, et la base ne retient que leur nom technique. Dépôt réservé à un administrateur ; un jeton n'est jamais réaffiché. Le jeton d'écriture reste, à ce stade, une variable d'environnement |
| Pièces jointes | Extension et contenu concordants (PDF, PNG, JPEG, Word), 25 Mo au plus, rangées sous leur empreinte, servies en téléchargement |
| Données | La base et les pièces sont exclues du dépôt, où qu'elles soient posées (`*.sqlite`, `*.db`, `.env`) |
| Nom du jeton d'une société | Posé et modifié par un administrateur seulement ; jamais celui d'une autre société ni d'un jeton d'écriture. Au dépôt du jeton d'écriture, la console retient le numéro de la société Pennylane : toute écriture vers une autre société est refusée |
| Envoi resté sans réponse de Pennylane | Bloque toute nouvelle création pour ce bail et cette période jusqu'à ce qu'un administrateur l'acquitte, après vérification dans Pennylane. Une simple relecture ne lève pas le blocage |
| Abonnement ou facture créés par la console, puis supprimés à la main dans Pennylane | L'envoi reste au journal et bloque une nouvelle création pour ce bail et cette période. Après « Actualiser », si Pennylane relu ne contient plus l'objet (lecture faite au moins cinq minutes après l'envoi), un administrateur lève le blocage depuis la page de création elle-même, qui nomme l'envoi en cause et dit ce que Pennylane en sait, ou depuis la fiche de l'envoi |
| Requêtes | 30 Mo au plus, lues en entier avant d'occuper la console. En-têtes posés sur toutes les réponses : pas d'affichage dans un cadre, pas de devinette du type de fichier, politique de contenu limitée à la console |
| PDF | Les noms et adresses saisis, et les textes lus dans Pennylane, sont neutralisés avant mise en page : aucun balisage ni lien n'y est interprété |
| Import Excel | Lecture bornée en lignes et en colonnes ; analyse XML durcie (`defusedxml`) |
| Documentation d'API | Plus servie par la console |

**Ouvrir la console à d'autres postes.** Elle écoute sur `127.0.0.1`, c'est-à-dire sur le poste où elle tourne
et lui seul. Sans connexion chiffrée (HTTPS), mots de passe, sessions et jetons Pennylane saisis circuleraient en
clair sur le réseau : la console refuse donc de démarrer sur une autre adresse sans `--certificat` et `--cle`
(elle se sert alors en HTTPS), ou sans `--proxy-tls` si un serveur placé devant elle chiffre déjà l'accès.
`--nom` déclare le nom sous lequel les postes l'appellent ; tout autre nom d'hôte est refusé. Il n'y a pas de
double authentification : ne pas l'exposer à Internet.

**Ce que la console ne protège pas, et qui relève du poste.** La base, les pièces et les sauvegardes sont en
clair sur le disque, sans droits particuliers : chiffrer le disque (BitLocker), ne pas placer le dossier de la
console dans un espace synchronisé (OneDrive, Dropbox), copier les sauvegardes sur un autre support. La base de
test recopie les comptes et les pièces : elle demande les mêmes précautions. Les mises à jour suivent une
branche du dépôt et des dépendances non figées : ne mettre à jour la production qu'après lecture de ce qui a
changé.

## Limites connues

- **Révision en cours de mois.** Un bail dont la date anniversaire n'est pas le premier du mois est facturé au
  loyer révisé à partir de l'échéance qui suit ; le prorata du mois de révision n'est pas calculé.
- **Indice publié après la date anniversaire.** La console signale la révision échue sans indice et refuse de
  créer un abonnement à un loyer inconnu. La période provisoire à l'ancien loyer, puis le rappel, restent manuels.
- **Plafond de hausse.** Le plafond saisi sur un bail s'applique à chaque révision, quelle que soit sa périodicité :
  le loyer retenu ne dépasse pas le loyer antérieur augmenté de ce pourcentage. Une révision qui rattrape un gel
  n'est plafonnée qu'une fois. Un plafond composé année par année n'est pas modélisé.
- **Plafonnement légal temporaire de l'ILC.** Non modélisé. Une révision concernée se saisit par le point de reprise.
- **Bornage d'un abonnement sans terme.** La console ne modifie pas un abonnement existant. Un abonnement repris
  sans terme se borne une fois, à la main, dans Pennylane ; les suivants, créés par la console, sont bornés.
- **Envoi d'une facture.** La console ne finalise ni n'envoie elle-même aucune facture. Les factures d'un abonnement suivent le mode de finalisation réglé pour la société : brouillon par défaut.
- **Envoi du courrier.** Le PDF est produit par la console ; il n'est ni envoyé ni déposé dans Pennylane.
  L'API d'envoi par courriel de Pennylane porte sur les factures et les documents commerciaux, avec un modèle
  de courriel choisi dans Pennylane : elle n'envoie pas une lettre libre. Une facture expose une liste
  d'annexes en lecture ; la route d'ajout d'une annexe n'a pas été vérifiée.

## Suite envisagée

1. Essai réel en lecture sur un dossier.
2. File « à valider » : dès que l'indice d'une révision est publié, abonnement de la période et courrier préparés.
3. Première création réelle sur un dossier d'essai, pour constater le statut de l'abonnement créé.
4. Hébergement avec accès chiffré, pour un usage depuis les autres postes ; connexion par le compte Microsoft
   du cabinet en complément du mot de passe.
5. Période provisoire à l'ancien loyer quand l'indice tarde, avec rappel à la publication.
6. Collecte planifiée chaque nuit et courriel des écarts bloquants.
7. Mandats de prélèvement : à instruire sur la documentation de Pennylane, rien n'est vérifié à ce jour.
