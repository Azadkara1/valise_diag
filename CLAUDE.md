# Valise de diagnostic OBD-II — notes de projet

Outil Python 3.11+ (Windows, VS Code) pour lire et effacer les codes défaut (DTC) via un dongle ELM327 USB
(puce CH340). Le dongle est désormais à disposition mais **rien n'a encore été essayé sur un véhicule** :
tout ce qui est décrit ici est vérifié en simulation (`--sim`) uniquement.
Deux interfaces sur le même cœur : la **CLI** (`valise.cli`) et l'**interface graphique PySide6** (`valise.gui`).

## Périmètre (à respecter)

- Partie OBD-II standard (CLI, pages Défauts / Live / Historique) : lecture + **effacement des DTC (mode 04)
  uniquement**. Aucune autre écriture.
- Le module **constructeur** (`valise/ecu/`, page « Fonctions constructeur ») est EXPÉRIMENTAL, piloté par des
  recettes JSON, et soumis aux règles de la section dédiée plus bas. En dehors de lui : pas de codage.
- **N'invente JAMAIS** d'adresse de calculateur, d'identifiant (DID), d'octet, de valeur ou de paramètre de
  codage : tout cela vient des recettes, remplies par l'utilisateur depuis une source vérifiée.
- Pas de causes probables pour l'instant (prévu plus tard).
- Ne **jamais** inventer de libellé pour un code constructeur (P1xxx…). Il n'est repris que s'il figure
  dans `data/dtc_constructeur/<marque>.json`, fichier rempli par l'utilisateur depuis une source vérifiée
  (livré VIDE) ; sinon « code constructeur <marque>, libellé inconnu ».
- Les marques prises en charge ne sont que des **profils** (`profiles/*.json`) : aucune n'a de code
  spécifique. Ajouter une marque = ajouter un profil, et au besoin sa table de libellés constructeur.

## Commandes

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest                                                    # 336 tests, sans dongle ni écran
python -m valise.cli --profile clio3 --sim "P0420" scan   # options globales AVANT la commande
python -m valise.cli --profile peugeot --sim "P1435" scan # profil générique Peugeot
python -m valise.cli --profile clio3 --sim "P0420" clear  # demande de taper EFFACER
python -m valise.cli --profile clio3 --sim "P0420" history
python -m valise.cli                                      # menu interactif

python -m valise.gui --sim "P0420" --profile clio3        # interface graphique (options : --sim-reset, --port, --data-dir)
```

Commandes : `scan`, `freeze`, `clear`, `history`, `live`, `ports` (diagnostic du PC : liste les ports série
et l'adaptateur détecté, sans `--profile` ni accès au véhicule ; sortie 3 si aucun CH340).
Options : `--profile/-p`, `--sim`, `--sim-reset`,
`--port`, `--data-dir`, `--debug`. Scénarios : `"aucun défaut"`, `"P0420"`, `"P0171 + P0300"`.

## Arborescence

```
valise/connection.py   Backend (interface), ObdBackend (réel), SimBackend, requêtes brutes mode 02 / 0A
valise/ports.py        détection ports COM, VID 1A86 = CH340
valise/dtc.py          libellés FR, tables constructeur par marque, scan(), record_scan(), clear(),
                       clear_with_backup(), règles constructeur
valise/db.py           SQLite : vehicles (avec vin), sessions, dtc_events, freeze_frames, clear_events + migration
valise/profiles.py     chargement des profils
valise/vin.py          logique VIN sans Qt : format, clé de contrôle (informative), fabricant, année (indicative)
valise/cli.py          menu rich + sous-commandes, gestion d'erreurs sans traceback
valise/ecu/            module constructeur EXPÉRIMENTAL (UDS) : transport.py, protocol.py, recipe.py,
                       safety.py, session.py, sim_ecu.py ; recipes/ = 4 MODÈLES à compléter (A_RENSEIGNER)
valise/gui/            app.py (fenêtre, point d'entrée), state.py (état partagé), workers.py (threads),
                       theme.py (QSS sombre), pages/ (accueil, defauts, live, historique, constructeur),
                       widgets/ (cartes, bandeau, badge)
profiles/              clio3 (2011), a3_2014, q3_2021 (diesel) ; peugeot = générique (modèle/année/
                       carburant à null, valable pour tout Peugeot)
data/dtc_fr.json       235 libellés FR de codes génériques
data/dtc_constructeur/ <marque>.json = libellés de codes constructeur, livrés VIDES (peugeot.json)
tests/                 pytest, simulation uniquement (ecu_support.py = banc d'essai du module constructeur)
var/                   créé à l'exécution (bases SQLite, état de simulation, backups/) — ignoré par git
```

## Décisions de conception

- **État de simulation persistant** (`var/sim_state.json`) : chaque commande est un processus distinct ;
  sans cela `clear` puis `scan` ne pourraient pas montrer une liste vide. `--sim-reset` restaure le scénario.
- **Deux bases** : `var/valise.db` (réel) et `var/valise_sim.db` (simulation), pour ne pas polluer
  l'historique d'un vrai véhicule.
- **Libellés constructeur par marque** : `dtc.load_manufacturer_labels(marque)` lit
  `data/dtc_constructeur/<slug de la marque>.json` (minuscules, sans accent : `citroen.json`) ;
  fichier absent = `{}`, ce n'est pas une erreur. `describe()`/`scan()` reçoivent `marque=` (celle du
  profil) : la CLI et le GUI la passent toujours. Une table de marque ne peut **jamais** changer le
  libellé d'un code générique (P0xxx…), et la table FR ne peut jamais nommer un code constructeur.
- **Libellés** : constructeur → « code constructeur <marque>, libellé inconnu » ; générique traduit → FR ;
  générique non traduit mais dans python-obd → EN + « (non traduit) » ; sinon « libellé inconnu ».
  La table EN de python-obd ne contient **aucun** code constructeur et omet banque/capteur
  (P0130 et P0136 identiques) : les libellés FR suivent les titres SAE, avec banque/capteur.
- **Freeze frame** : seule la trame 0 est lue, donc un seul DTC (le déclencheur) en a une.
- **Détection** : seuls les ports CH340 sont ouverts automatiquement ; les autres (Bluetooth…) exigent `--port`.
- **Clear** : sauvegarde DTC + freeze frame en base *avant* l'effacement (si la sauvegarde échoue, on
  n'efface pas), puis relecture de contrôle. Annulation = aucune écriture en base, code de sortie 1.
  Si rien à effacer (ni stocké ni en attente) : rien n'est demandé.
- `scan` et `clear` créent une session ; `freeze` et `live` sont en affichage seul.
- Codes de sortie : 0 OK, 1 échec/annulation, 2 usage, 3 aucun adaptateur.
- Champs de profil en ASCII (`modele`, `annee`).

## Interface graphique (PySide6)

- **Aucun appel dongle dans le thread UI** : `workers.BackendExecutor` = `QThreadPool` à **1 fil** (une
  liaison série = une conversation à la fois). Les résultats reviennent par un signal d'un `QObject` du
  thread UI (`_Bridge`) ; ne pas connecter les signaux des tâches à des lambdas (risque d'exécution dans le
  thread de travail). Chaque opération ouvre **sa propre** connexion SQLite (sqlite3 est lié au thread).
- `state.AppState` porte connexion / profil / VIN saisi / VIN lu ; les pages s'y abonnent par signaux.
  Les messages passent par `state.message(niveau, texte)` -> `MessageBar` (error | warn | info | ok) ;
  les exceptions des workers deviennent des messages lisibles, jamais un traceback.
- Le GUI réutilise le cœur : `dtc.scan`, `dtc.record_scan`, `dtc.clear_with_backup` (sauvegarde AVANT
  effacement + relecture), `Database`. La CLI utilise les mêmes fonctions.
- **VIN** : `vehicles.vin` = VIN saisi/enregistré par l'utilisateur ; `sessions.vin` = VIN lu dans la voiture.
  Un VIN lu différent du VIN saisi déclenche un avertissement (la saisie n'est jamais écrasée). Seul le
  FORMAT (17 car., sans I/O/Q) est bloquant ; la clé de contrôle n'est qu'informative.
- Live : une seule requête en vol (`_inflight`), arrêt automatique en quittant la page ou en se déconnectant ;
  seuls les PID retournés par `Backend.supported_pids()` sont affichés.
- Base de simulation séparée (`valise_sim.db`) selon la source choisie, comme la CLI.
- Page « Fonctions constructeur » : affiche seulement les métadonnées des `valise/ecu/recipes/*.json`
  (format PROVISOIRE : `nom` obligatoire, `id`, `description`, `statut` = `non_verifie` par défaut | `valide`).
  Aucune recette n'est exécutée : le branchement est prévu à l'étape suivante.
- `theme.apply_theme` n'applique le QSS **qu'une fois par QApplication** (le ré-appliquer re-polisse tous
  les widgets existants : tests 10x plus lents). Après un changement de propriété dynamique utilisée par le
  QSS, passer par `theme.set_property` (unpolish/polish).
- Tests GUI : `QT_QPA_PLATFORM=offscreen` (défini dans `tests/conftest.py`) ; le rendu offscreen n'a pas de
  polices système (carrés au lieu des lettres dans les captures) -> charger `C:/Windows/Fonts/segoeui.ttf`
  via `QFontDatabase.addApplicationFont` pour des captures lisibles. Pas de pytest-qt : boucle
  `processEvents` (helper `wait_until`).

## Module constructeur EXPÉRIMENTAL (`valise/ecu/`)

**But** : lire/effacer les défauts d'autres calculateurs et modifier UN paramètre à la fois, via des recettes
JSON. **Aucune adresse, aucun DID, aucun octet, aucune valeur dans le code** : seulement des services standard
ISO 14229 (UDS) : 0x10, 0x14, 0x19, 0x22, 0x2E, 0x3E. **KWP2000 n'est PAS implémenté** (formats de réponse non
connus avec certitude). Cela peut concerner les calculateurs anciens (voir « À valider »).

- `transport.py` : `IsoTpLink` (interface), `Elm327Link` (pyserial direct : ATSP/ATSH/ATCRA/ATCAF1/ATFCSH/
  ATFCSD/ATFCSM), `parse_elm_response`, `FrameLog` (journal horodaté, export .txt). L'ELM327 n'ENVOIE que des
  trames simples (7 octets max) : valeur à écrire <= 4 octets. CAN 11 bits seulement (`CAN_11bit_500k` = ATSP6,
  `CAN_11bit_250k` = ATSP8).
- `protocol.py` : `UdsClient` (toute requête passe par `request()` : liste blanche, dry-run, décodage NRC en
  français), `DtcRecord`. NRC 0x78 (réponse en attente) = arrêt par prudence (non géré). NRC 0x33/35/36/37 =
  message « accès sécurisé requis, jamais contourné ».
- `safety.py` : interdits, liste blanche de services, 0x27 bloqué en dur (`SafetyViolation`), checklist, phrase
  `JE COMPRENDS`. Session de programmation (0x10 0x02) refusée.
- `recipe.py` : schéma JSON strict. États au chargement : `ok` / `incomplete` (un champ `A_RENSEIGNER`) /
  `rejected` (catégorie interdite immobiliseur|kilometrage|cles|fap|egr|licence, aussi détectée dans id/nom ;
  « désactiver un voyant » ; schéma invalide). Un objet `Recipe` n'existe que pour une recette `ok`.
  Champs : id, nom, profil_vehicule, categorie, calculateur{nom,adresse_requete,adresse_reponse}, protocole,
  session_diagnostic (par_defaut|etendue), action (lire_dtc|effacer_dtc|lire_param|ecrire_param),
  lecture{did,masque_statut,interpretation}, ecriture{did,valeur,valeur_libelle,groupe_dtc}, source, statut
  (NON_VERIFIE|VALIDE), notes_validation, date_validation. `lecture.did` DOIT égaler `ecriture.did`.
  `mark_validated()` = seule voie vers VALIDE (note + date, manuel) ; jamais appelé automatiquement.
- `session.py` : `EcuSession` (contexte). Écriture : checklist -> lecture actuelle -> sauvegarde (base +
  `var/backups/<date>_<recette>.json`) -> avant/après -> « JE COMPRENDS » si NON_VERIFIE -> écriture d'UN
  paramètre -> relecture/comparaison -> restauration possible. Les garde-fous sont RE-vérifiés dans le cœur
  (prepare_* / commit_*), pas seulement dans l'interface.
- **Dry-run par défaut** : lectures envoyées, 0x2E et 0x14 seulement journalisés (« NON ENVOYÉ »). Une écriture
  RÉELLE exige qu'un essai à blanc de la recette ait ABOUTI (table `ecu_runs` ; une simple préparation
  « prepare » ne compte pas). Toute réponse négative stoppe le flux.
- Effacement de DTC : sauvegarde préalable + « Système de sécurité : corrige la cause avant d'effacer. »
  (accusé de lecture obligatoire).
- `sim_ecu.py` : `SimEcu` (un paramètre, DTC, `fail_next` / `fail_always` pour simuler un NRC, `received` pour
  prouver ce qui a été envoyé) et `SimLink`. En GUI simulation, `SimEcu.from_recipe()` fabrique un faux
  calculateur d'après la recette (mêmes adresses/DID).
- GUI : page « Fonctions constructeur » = onglets Fonctions (une carte par recette, badges NON VÉRIFIÉ / VALIDÉ,
  INCOMPLÈTE, REFUSÉE ; boutons Lire / Écrire / Restaurer / Effacer ; case « essai à blanc » cochée par
  défaut) et Journal (trames hex, export .txt). Boutons désactivés si le véhicule choisi != `profil_vehicule`.
  Sur dongle réel, la connexion OBD standard est fermée avant (le port est ouvert par `Elm327Link`).
- Tables `ecu_backups` et `ecu_runs` (base de la source courante : `valise.db` ou `valise_sim.db`),
  `PRAGMA user_version = 3`.
- Tests : `tests/test_ecu_*.py` (recette, protocole, transport avec faux port série, flux), `tests/test_gui_ecu.py`.
  Des mutations ont été essayées (dry-run désactivé, 0x27 en liste blanche, checklist retirée, sauvegarde
  retirée) : chacune fait échouer les tests.

## Pièges python-obd 0.7.3 (déjà contournés)

- **Mode 02** : python-obd envoie `0202` sans l'octet de trame (`02 02 00`) et décode mal → requêtes
  brutes dans `connection.freeze_command`, qui réutilisent les décodeurs du mode 01.
- `single_dtc` compare un `bytearray` à `(0, 0)` : une freeze frame vide donnait « P0000 ». Décodeur dédié
  pour `FREEZE_DTC`.
- **Mode 0A** (permanents) absent de la bibliothèque → `permanent_dtc_command()`.
- **Mode 04** : le décodeur renvoie toujours `None`, donc `is_null()` est toujours vrai. Le succès se juge
  sur `response.messages`, puis par relecture des codes.
- Les VIN de simulation doivent respecter le format (pas de I/O/Q) : `SIM_VIN = "SMU00000000000001"`.
- Console Windows redirigée (cp1252) : `sys.stdout.reconfigure(errors="replace")` dans `main()` ; éviter
  les caractères hors cp1252 dans les sorties (flèches, coches).

## À valider avec le vrai dongle

- Requêtes brutes mode 02 et 0A : décodage testé en unitaire, **jamais sur un vrai calculateur**.
- Messages d'état de connexion (`ELM_CONNECTED` / `OBD_CONNECTED`), auto-détection CH340, effacement
  moteur tournant vs arrêté. Utiliser `--debug` pour les logs python-obd.

### Peugeot (profil `peugeot`) : à vérifier sur la voiture
- **Protocole** : non choisi par l'outil, python-obd l'auto-détecte (ISO 9141-2 / KWP2000 / CAN selon
  l'âge du véhicule). Si la détection échoue, relever les logs `--debug` avant de toucher au code.
- **Âge du véhicule** : EOBD obligatoire en Europe pour l'essence à partir du 01/01/2001 et le diesel du
  01/01/2004. Un Peugeot antérieur peut ne rien renvoyer, voire ne pas avoir de prise 16 broches.
- **Codes P1xxx** : très fréquents chez Peugeot, affichés sans libellé. Relever les codes réellement
  rencontrés, puis remplir `data/dtc_constructeur/peugeot.json` depuis une source vérifiée (et noter
  laquelle dans `_source`). Aucun libellé ne doit être deviné à partir du contexte.
- **VIN** : `VF3` est le seul préfixe Peugeot de la table `vin._WMI`. Les préfixes récents (type `VR3`)
  n'ont pas été ajoutés : les sources consultées se contredisent. À confirmer sur le VIN réel du véhicule
  avant d'ajouter quoi que ce soit.
- **Profil** : `peugeot` laisse modèle, année et carburant à `null`. Les renseigner (nouveau fichier de
  profil) une fois le véhicule connu.

### Module constructeur (`valise/ecu/`) : RIEN n'a été essayé sur un vrai calculateur
- **Protocole du calculateur** : le module ne parle qu'UDS. Un calculateur ancien (probablement dont ceux d'une
  Clio 3 de 2011 : à confirmer, je ne suis pas certain) peut utiliser KWP2000 sur CAN : la recette
  `clio3_bip_ceinture` serait alors inutilisable tant que KWP2000 n'est pas implémenté. Vérifier d'abord
  quel protocole la source de la recette indique. Même réserve, et plus forte, pour
  `peugeot_dtc_calculateur` : beaucoup de calculateurs PSA dialoguent en KWP2000 (ISO 14230).
- **Séquence AT de `Elm327Link`** : ATZ, ATE0, ATL0, ATH0, ATSP<n>, ATSH<req>, ATCRA<resp>, ATCAF1, ATFCSH<req>,
  ATFCSD300000, ATFCSM1. Écrite d'après la documentation ELM327 ; contrôle de flux explicite « 30 00 00 »
  (ISO 15765-2) à confirmer (ou repasser à ATFCSM0 si les réponses multi-trames échouent).
- **Réponses multi-trames** : format « ligne de longueur puis lignes `0:`, `1:` » géré d'après la doc, jamais
  vu sur un vrai adaptateur. Clones CH340 : variantes de comportement possibles (délais, ATST/ATAT).
- **Débits série** : essais 38400 / 115200 / 9600 sur « ATZ » ; à confirmer sur le clone réel.
- **Limite 7 octets** par requête (ELM327) -> valeurs d'écriture <= 4 octets ; une recette plus longue est refusée.
- **NRC 0x78** (réponse en attente) : le flux s'arrête ; si un calculateur répond toujours 0x78 avant le
  résultat, il faudra gérer l'attente.
- **Session** : le calculateur peut repasser en session par défaut (S3) entre les dialogues ; `commit_*` rouvre
  la session et refait TesterPresent juste avant d'écrire. Délais réels à observer dans le journal.
- **Format du DTC (0x19 0x02)** : affiché en hexadécimal brut + équivalent « P0420 » INDICATIF des 2 premiers
  octets ; le format réel dépend du constructeur. Aucun libellé inventé.
- **Journal** : exporter (onglet Journal) et analyser les premières trames réelles avant toute écriture réelle.

## Reste à faire / idées

- Traduire les codes diesel manquants de `data/dtc_fr.json` au fur et à mesure (FAP, EGR, turbo, rampe).
- Unité « kph » (pint) encore affichée telle quelle dans la freeze frame / le live.
- Compléter les 4 recettes modèles depuis une source vérifiée (aucune valeur n'est fournie par le projet).
- Remplir `data/dtc_constructeur/peugeot.json` avec les codes P1xxx réellement rencontrés, depuis une
  source vérifiée ; créer la table d'une autre marque au besoin (`renault.json`, `audi.json`…).
- Profil Peugeot précis (modèle, année, carburant) une fois le véhicule connu.
- KWP2000 (ISO 14230) si besoin avéré et spécification vérifiée ; gestion du NRC 0x78 ; services/routines
  autres que 0x2E (ex. 0x31) si une procédure vérifiée l'exige.
- Étape 7 de l'écriture : décider si la restauration doit aussi être proposée automatiquement en cas d'écart.
- Captures d'écran réelles de l'interface sous Windows (seul le rendu offscreen a été inspecté).
- Causes probables par code (prévu plus tard).
- Plusieurs trames de freeze frame si un calculateur le supporte.

## Journal

### 2026-12-10 — commande `ports`
- `python -m valise.cli ports` : tableau des ports série (port, description, VID:PID, reconnu ou non),
  puis le port qui serait ouvert automatiquement. Aucune connexion tentée, aucun profil requis,
  aucune écriture en base. Sortie 0 si un CH340 est reconnu, 3 sinon (même sens que `scan` sans dongle).
- Aucun port COM n'était visible au moment de l'ajout : l'adaptateur est alimenté par la prise OBD
  (broche 16), il doit donc être branché sur la voiture avec le contact mis, pilote CH340 installé.
- Volontairement absent du menu interactif : celui-ci ne s'ouvre qu'après une connexion réussie, alors
  que `ports` sert justement quand la connexion échoue (le message « aucun adaptateur » liste déjà les
  autres ports).
- 339 tests verts (336 + 3).

### 2026-12-10 — prise en charge de Peugeot
- **Profil `peugeot`** (`profiles/peugeot.json`) : générique, `annee` et `carburant` à `null` (rien
  d'inventé), limites OBD-II propres à Peugeot (dates EOBD, codes P1xxx, autres calculateurs = Diagbox).
  Le choix du profil ne change aucune requête OBD-II : il sert aux libellés, à l'en-tête et à l'historique.
- **Libellés de codes constructeur par marque** : `data/dtc_constructeur/<marque>.json`, chargé d'après la
  marque du profil. `peugeot.json` est livré VIDE (seuls `_commentaire` et `_source`) ; tant qu'il l'est,
  un P1xxx s'affiche « code constructeur Peugeot, libellé inconnu ». Un test vérifie que les tables
  livrées ne contiennent aucun libellé, un autre qu'une table de marque ne peut pas recouvrir un code
  générique. `describe()`, `build_entries()` et `scan()` prennent `marque=` ; CLI et GUI la passent.
- Conséquence voulue : les codes constructeur nomment désormais la marque pour tous les profils
  (« code constructeur Audi, libellé inconnu ») ; `LABEL_MANUFACTURER` reste le texte sans marque.
- **Recette `peugeot_dtc_calculateur.json`** (modèle, tout en `A_RENSEIGNER`) pour lire les défauts d'un
  autre calculateur, avec l'avertissement KWP2000 : beaucoup de calculateurs PSA ne parlent pas UDS.
- `--profile` liste maintenant le dossier `profiles/` au lieu d'une liste figée dans l'aide.
- VIN : **aucun** préfixe ajouté. `VF3` = Peugeot était déjà là ; les sources consultées se contredisent
  sur les préfixes récents (`VR3`), donc rien n'a été inscrit.
- 336 tests verts (325 précédents + 11), simulation uniquement. Scan Peugeot vérifié en `--sim`
  (« P0420 + P1435 ») : libellé FR pour le générique, marque nommée pour le constructeur.
- **Toujours rien d'essayé sur une voiture** : voir « À valider avec le vrai dongle / Peugeot ».

### 2026-11-24 — création initiale
- Structure complète créée selon le cahier des charges, validée en simulation : scan avec libellé FR et
  freeze frame, clear avec confirmation `EFFACER` + sauvegarde préalable, historique, absence de dongle
  gérée proprement. 72 tests verts, `pip install -r requirements.txt` vérifié dans un venv vierge.
- Un bug trouvé par les tests et corrigé (freeze frame vide lue comme « P0000 »).
- Profils complétés : les trois véhicules sont **diesel** ; Clio 3 = **2011** (nom « Renault Clio 3 (2011) »).
- Menu interactif vérifié en simulation (réponses envoyées sur stdin).
- Un `.venv/` a été créé dans le projet (ignoré par git).

### 2026-11-24 — interface graphique PySide6
- Ajout de `valise/gui/` (app, state, workers, theme, 5 pages, widgets), `valise/vin.py`, `valise/ecu/`.
  Lancement : `python -m valise.gui [--sim "P0420"] [--profile clio3]`. PySide6 ajouté à `requirements.txt`.
- `vehicles.vin` **existait déjà** dans le schéma : ajout d'une vraie migration (`PRAGMA user_version = 2`,
  `ALTER TABLE` si la colonne manque) + `Database.save_vehicle()`.
- Cœur factorisé sans changer le comportement de la CLI : `dtc.record_scan()` et `dtc.clear_with_backup()`
  (la sauvegarde préalable est désormais DANS le cœur, plus seulement dans la CLI).
- Bug corrigé : `SIM_VIN` contenait un « I » (interdit dans un VIN) ; état du circuit carburant traduit en
  français (`FUEL_STATUS_FR`) ; `Backend.supported_pids()` ajouté.
- Lenteur des tests GUI (70 s) due au ré-application du QSS à chaque fenêtre : corrigé (6 s).
- 129 tests verts (72 d'origine + vin, migration, recettes, GUI offscreen). Parcours complet validé :
  saisie du VIN, lecture de P0420 (libellé FR + freeze frame), effacement confirmé, relecture vide,
  historique à jour ; lancement réel de la fenêtre vérifié (processus actif), rendu inspecté en offscreen.

### 2026-11-24 — module constructeur EXPÉRIMENTAL (UDS)
- Ajout de `valise/ecu/` : transport (ELM327 + faux port testable), protocole UDS (6 services), recettes JSON
  validées strictement, sécurité (0x27 bloqué, interdits, checklist, JE COMPRENDS), session (sauvegarde base +
  fichier avant écriture, relecture/comparaison, restauration), faux calculateur `sim_ecu.py`.
- 3 recettes MODÈLES dans `valise/ecu/recipes/` (clio3_bip_ceinture, a3_reset_revision,
  dtc_calculateur_generique) : tous les champs spécifiques valent `A_RENSEIGNER` -> inutilisables tant qu'ils
  ne sont pas remplis. Un test vérifie qu'aucune valeur n'y est inventée. Ancien `catalog.py` supprimé.
- GUI : page « Fonctions constructeur » active (cartes, dialogues checklist / avant-après / avertissement DTC /
  validation manuelle, onglet Journal avec export .txt). Dry-run coché par défaut ; écriture réelle refusée
  tant qu'un essai à blanc de la recette n'a pas abouti.
- Bug de conception corrigé en cours de route : une simple préparation comptait comme « essai à blanc réussi ».
- `db.py` : tables `ecu_backups`, `ecu_runs` ; `user_version` = 3. Thème : cases à cocher et onglets stylés.
- 325 tests verts (les 129 précédents, dont 3 tests de l'ancien catalogue remplacés, + module constructeur).
  KWP2000 volontairement NON implémenté.
