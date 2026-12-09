# Installer et ouvrir la console sur un poste Windows

**Ce que l'on obtient.** La console tourne sur ce poste et s'ouvre dans le navigateur de ce même poste, à l'adresse
`http://127.0.0.1:8000`, avec un identifiant et un mot de passe. Elle n'est pas joignable depuis un autre
ordinateur : c'est voulu à ce stade.

> Cette notice et le fichier `lancer_console.bat` ont été écrits sans pouvoir être essayés sur Windows. Les
> commandes Python, elles, sont testées. Si une étape accroche, le message affiché suffit en général à corriger.

## 1. Vérifier si Python est installé

Ouvrir le menu Démarrer, taper `PowerShell`, valider, puis saisir :

```
py --version
```

- Une réponse du type `Python 3.11.x` ou plus récent : passer à l'étape 2.
- Un message d'erreur : installer Python depuis <https://www.python.org/downloads/>. Dans la première fenêtre de
  l'installateur, cocher **« Add python.exe to PATH »**, puis « Install Now ». Fermer et rouvrir PowerShell,
  et refaire la vérification.

## 2. Récupérer le code

Sur la page GitHub du dépôt `INDEXATION_LOYER` :

1. choisir la branche `production` dans le sélecteur de branche : c'est la version validée par le cabinet ;
2. bouton vert « Code », puis « Download ZIP » ;
3. extraire le ZIP dans un dossier stable, par exemple `Documents\console-loyers`. Éviter un dossier
   synchronisé (OneDrive, SharePoint) : la base y serait copiée hors du poste.

Avec Git installé, l'équivalent est `git clone` puis `git checkout production`.

## 3. Lancer

Double-cliquer sur **`lancer_console.bat`**, dans le dossier extrait.

- La première fois, il prépare l'environnement (quelques minutes, il faut Internet), puis demande de créer le
  premier compte : identifiant, nom affiché, mot de passe saisi deux fois. **La saisie du mot de passe ne
  s'affiche pas à l'écran**, c'est normal. Ce premier compte est administrateur.
- Ensuite il ouvre le navigateur sur la page de connexion.
- La fenêtre noire doit rester ouverte : la fermer arrête la console.

Windows peut afficher un avertissement à l'ouverture d'un fichier `.bat` téléchargé : « Informations
complémentaires », puis « Exécuter quand même ».

### Sans le fichier .bat

Dans PowerShell, depuis le dossier extrait :

```
py -3 -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r requirements.txt
.venv\Scripts\python -m console --base data\cabinet.sqlite utilisateur creer
.venv\Scripts\python -m console --base data\cabinet.sqlite serve
```

Puis ouvrir `http://127.0.0.1:8000` dans le navigateur.

## Installer avec Git : les mises à jour en un double-clic

Avec le ZIP, chaque mise à jour demande un téléchargement et un copier-coller. Avec Git, c'est un double-clic
sur `mettre_a_jour.bat`, qui rapporte aussi les derniers indices INSEE. Le passage se fait une fois.

1. **Installer Git** depuis <https://git-scm.com/download/win>, en laissant les options proposées.
2. **Arrêter la console** : fermer la fenêtre noire.
3. **Récupérer le code avec Git.** Ouvrir PowerShell et saisir, ligne par ligne :

   ```
   cd $HOME\Documents
   git clone -b production https://github.com/Compta-fin-ops/INDEXATION_LOYER.git console-loyers-git
   ```

   Le dépôt étant privé, une fenêtre s'ouvre la première fois pour s'identifier sur GitHub.
4. **Reprendre vos données.** Depuis le dossier `data` de l'ancienne installation, copier vers le dossier `data`
   de la nouvelle (`Documents\console-loyers-git\data`) :
   - le fichier `cabinet.sqlite` ;
   - le dossier `pieces` ;
   - le dossier `sauvegardes`, s'il existe.

   **Ne pas copier le dossier `indices`** : celui de la nouvelle installation est plus récent, et l'écraser
   bloquerait les mises à jour.
5. **Lancer** par un double-clic sur `lancer_console.bat` dans le nouveau dossier. Il prépare de nouveau
   l'environnement, quelques minutes. Les comptes sont dans la base : même identifiant, même mot de passe.
6. Vérifier que les dossiers et les baux sont là, puis supprimer l'ancien dossier d'installation.

**Ensuite, pour chaque mise à jour** : fermer la console, double-cliquer sur `mettre_a_jour.bat`, relancer.
Le script sauvegarde la base avant de commencer et refuse d'agir en cas de doute : il ne supprime jamais rien.

> Comme le lanceur, `mettre_a_jour.bat` n'a pas pu être essayé sur Windows.

### Trois façons d'obtenir Git

| Voie | Pour qui | Mise à jour ensuite |
|---|---|---|
| Installateur de git-scm.com | Voie décrite ci-dessus | Double-clic sur `mettre_a_jour.bat` |
| Une commande dans PowerShell : `winget install --id Git.Git -e` | Évite le site et l'assistant d'installation ; demande Windows 10 ou 11 à jour | Double-clic sur `mettre_a_jour.bat` |
| GitHub Desktop, depuis <https://desktop.github.com> | Aucune ligne de commande, tout à la souris | Dans l'application : « Fetch origin », puis « Pull origin » |

Avec GitHub Desktop : se connecter avec son compte GitHub, menu « File », « Clone repository », choisir
`INDEXATION_LOYER` et un dossier dans `Documents`, puis sélectionner la branche
`production` dans « Current Branch ». Reprendre ensuite les données comme à
l'étape 4 ci-dessus. `mettre_a_jour.bat` ne fonctionne pas avec cette voie : GitHub Desktop garde son propre Git.

**Avec GitHub Desktop, ne jamais cliquer sur « Commit » ni sur « Push ».** L'application sert ici à recevoir
les mises à jour, pas à en envoyer. Si l'onglet « Changes » liste des fichiers modifiés, c'est qu'un fichier du
programme a été changé sur le poste par mégarde : clic droit sur le fichier, « Discard changes ». Vos données
(`data\cabinet.sqlite`, `data\pieces`, `data\test`) n'apparaissent jamais dans cette liste : elles ne partent
pas vers GitHub.

Quelle que soit la voie, `lancer_console.bat` installe de lui-même les composants qu'une nouvelle version
réclamerait : après une mise à jour, il suffit de le relancer.

## 4. Se connecter, puis créer les autres comptes

1. Saisir l'identifiant et le mot de passe créés à l'étape 3.
2. Menu « Comptes » : créer un compte par personne, avec un mot de passe provisoire à transmettre de vive
   voix. Il devra être changé à la première connexion.

| Rôle | Ce qu'il permet |
|---|---|
| Lecture | Consulter tout, ne rien modifier |
| Gestion | Saisir les baux, geler une révision, joindre des pièces, éditer les courriers |
| Validation | Gestion, plus la création d'abonnements dans Pennylane |
| Administrateur | Validation, plus la gestion des comptes |

Tant que la console tourne sur un seul poste, ces comptes servent à s'exercer et à préparer la suite : seules
les personnes assises à ce poste peuvent s'y connecter.

## Base de production et base de test

Deux bases, deux lanceurs, deux adresses. Elles peuvent tourner en même temps sur le poste.

| | Production | Test |
|---|---|---|
| Lanceur | `lancer_console.bat` | `lancer_console_test.bat` |
| Adresse | `http://127.0.0.1:8000` | `http://127.0.0.1:8001` |
| Fichier | `data\cabinet.sqlite` | `data\test\test.sqlite` |
| Pièces jointes | `data\pieces` | `data\test\pieces` |
| À l'écran | Mention « base de production » en pied de page | Ruban violet « Base de test » sur toutes les pages, y compris la connexion |
| Création d'abonnement | Réelle, verrous levés | Toujours simulée : aucun appel d'écriture vers Pennylane |

Au premier lancement de `lancer_console_test.bat`, la base de test est créée par copie de la production :
sociétés, baux, gels, pièces jointes et comptes. On s'y connecte avec le même identifiant et le même mot de passe.

Pour repartir d'une copie fraîche de la production : fermer la console de test, puis double-cliquer sur
`rafraichir_test.bat`. Il demande de taper OUI, car tout ce qui a été saisi dans le test est alors perdu.

Trois protections :

- une base de production n'est jamais écrasée par une copie, quelle que soit la commande ;
- une base de test ne peut pas redevenir une base de production ;
- la nature de la base est inscrite dans la base elle-même : elle la suit si le fichier est déplacé ou renommé.

La lecture de Pennylane reste possible depuis la base de test si un jeton est déclaré : elle ne modifie rien.

## 5. S'exercer sans risque : le portefeuille fictif

Dans une base séparée, pour ne jamais mélanger avec les vrais dossiers :

```
.venv\Scripts\python -m console --base data\demo.sqlite demo
.venv\Scripts\python -m console --base data\demo.sqlite utilisateur creer
.venv\Scripts\python -m console --base data\demo.sqlite serve
```

## 6. Au quotidien

| Besoin | Geste |
|---|---|
| Ouvrir la console | Double-clic sur `lancer_console.bat` |
| L'arrêter | Fermer la fenêtre noire |
| Mot de passe oublié par un collaborateur | Menu « Comptes » : nouveau mot de passe provisoire |
| Mot de passe oublié par le seul administrateur | `.venv\Scripts\python -m console --base data\cabinet.sqlite utilisateur mot-de-passe IDENTIFIANT` |
| Sauvegarder | `.venv\Scripts\python -m console --base data\cabinet.sqlite sauvegarder`, et copier le dossier `data\pieces` |
| Mettre à jour la console | Installation Git : double-clic sur `mettre_a_jour.bat`. Installation ZIP : télécharger le nouveau ZIP et copier ses fichiers par-dessus ; le dossier `data` est fusionné, rien n'y est supprimé |

Le dossier `data` contient tout ce qui vous appartient : la base (`cabinet.sqlite`), les pièces jointes
(`pieces`) et les sauvegardes. Rien d'autre n'est à conserver.

## Ce que cette installation ne fait pas

- **Pas d'accès depuis un autre poste.** Il faudra un serveur et une connexion chiffrée (HTTPS) : sans elle,
  les mots de passe circuleraient en clair sur le réseau. C'est l'étape d'hébergement.
- **Pas de connexion à Pennylane** tant qu'aucun jeton n'est déclaré sur le poste. La console fonctionne sans :
  baux, révisions, courriers et pièces jointes n'en dépendent pas.

## Branche de production et dépendances figées

| Branche | Ce qu'elle porte | Qui la suit |
|---|---|---|
| `production` | La dernière version validée par le cabinet. Elle n'avance que sur décision explicite | Le poste où tournent les dossiers réels |
| `claude/suivi-reindexations-loyers-ag5rbc` | Les développements en cours, et les indices INSEE relevés chaque lundi | Un second dossier d'essai, si l'on veut regarder une version avant de la valider |

**Passer un poste existant sur `production`.** Dans GitHub Desktop : « Fetch origin », puis choisir `production`
dans « Current Branch ». Avec `mettre_a_jour.bat` : il le propose lui-même au prochain lancement. La base, les
pièces et les sauvegardes ne bougent pas : elles sont hors du dépôt.

**Promouvoir une version.** Quand une version de la branche de travail est validée, elle est fusionnée dans
`production`. Le poste la reçoit à la mise à jour suivante. Les indices INSEE, eux, sont reportés sur
`production` chaque lundi par le relevé automatique, sans attendre une promotion.

**Dépendances.** `requirements.txt` fige la version exacte et l'empreinte de chaque composant, pour Windows comme
pour Linux ; l'installation se fait avec `--require-hashes`, et pip refuse tout fichier qui ne correspond pas.
Il est tiré de `requirements.in`, seul fichier à modifier à la main :

```
uv pip compile requirements.in --universal --generate-hashes --python-version 3.11 --exclude-newer AAAA-MM-JJ -o requirements.txt
uv pip compile requirements-dev.in --universal --generate-hashes --python-version 3.11 --exclude-newer AAAA-MM-JJ -o requirements-dev.txt
```

`--exclude-newer` écarte ce qui a été publié depuis moins de deux semaines : une version toute récente d'un
composant n'entre pas en production le jour de sa sortie. `requirements-dev.txt` ajoute les outils de test,
inutiles sur le poste de production. Refaire ce verrouillage de temps en temps, pour recevoir les correctifs de
sécurité des composants, puis relancer les tests avant de promouvoir.
