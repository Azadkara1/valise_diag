# Valise de diagnostic OBD-II

Lecture et effacement des codes défaut (DTC) d'un véhicule via un adaptateur ELM327 USB (puce CH340).
Python 3.11+, Windows. **Tout fonctionne sans dongle en mode simulation.**

Deux interfaces : la ligne de commande (`valise.cli`) et une interface graphique sombre (`valise.gui`).

Périmètre : lecture OBD-II standard + effacement des DTC (mode 04). Aucune autre écriture, aucun
protocole constructeur, aucun codage.

## Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest                      # doit être vert, sans dongle
```

## Utilisation

Toutes les options globales se placent **avant** la commande.

```powershell
# Simulation (sans dongle)
python -m valise.cli --profile clio3 --sim "P0420" scan
python -m valise.cli --profile clio3 --sim "P0420" clear     # demande de taper EFFACER
python -m valise.cli --profile clio3 --sim "P0420" history

# Dongle réel (détection automatique du CH340, ou --port COM4)
python -m valise.cli --profile q3_2021 scan
python -m valise.cli --profile peugeot scan      # profil générique Peugeot

# Menu interactif
python -m valise.cli
```

| Commande  | Rôle |
|-----------|------|
| `scan`    | DTC stockés (03), en attente (07), permanents (0A si dispo), libellés FR, freeze frame (02). Enregistré en base. |
| `freeze`  | Freeze frame seule. |
| `clear`   | Mode 04, après avertissement et saisie de `EFFACER`. DTC + freeze frame sont **sauvegardés avant** l'effacement. |
| `history` | Sessions d'un véhicule (sans `--profile` : tous les véhicules). |
| `live`    | Données moteur en direct (`--interval`, `--count`). |
| `ports`   | Ports série du PC et adaptateur détecté. Ne touche ni au véhicule ni à la base, ne demande pas `--profile`. Code de sortie 3 si aucun CH340. |

Options : `--profile/-p`, `--sim SCENARIO`, `--sim-reset`, `--port COMx`, `--data-dir`, `--debug`.

### Interface graphique

```powershell
python -m valise.gui --sim "P0420" --profile clio3     # simulation
python -m valise.gui                                    # dongle réel : choisir la source sur l'accueil
```

Barre latérale : **Accueil** (connexion, véhicule, VIN), **Défauts** (lecture, détail + freeze frame,
effacement avec saisie de `EFFACER`), **Données live** (cartes ~1 Hz), **Historique**, **Fonctions
constructeur** (dossier `valise/ecu/recipes/`, vide pour l'instant ; badges NON VÉRIFIÉ / VALIDÉ).

VIN : majuscules automatiques, 17 caractères, lettres I, O, Q refusées. La clé de contrôle, le constructeur
(petite table de préfixes) et l'année (10e caractère) sont donnés à titre **indicatif**. Si le VIN lu dans la
voiture diffère du VIN saisi, un avertissement s'affiche. Les appels au dongle se font hors du thread de
l'interface ; les erreurs apparaissent dans un bandeau, jamais sous forme de traceback.

### Scénarios de simulation

`--sim "aucun défaut"`, `--sim "P0420"`, `--sim "P0171 + P0300"` (toute liste de codes est acceptée,
ex. `--sim "P1234 + P0299"`). Le simulateur implémente la même interface que le backend réel.

L'effacement vide vraiment la liste, **et cet état est conservé entre deux lancements**
(`var/sim_state.json`), sinon `clear` puis `scan` (deux processus) ne pourraient pas montrer une liste
vide. `--sim-reset` restaure l'état initial du scénario. Un changement de scénario réinitialise aussi
l'état du profil.

## Où sont les données

- `var/valise.db` : historique des véhicules réels ; `var/valise_sim.db` : historique de la simulation
  (séparés pour ne pas polluer l'historique d'un vrai véhicule). Dossier modifiable avec `--data-dir` ou
  la variable d'environnement `VALISE_DATA_DIR`.
- Tables : `vehicles`, `sessions`, `dtc_events`, `freeze_frames`, `clear_events`.

## Libellés des codes

1. Code **constructeur** (P1xxx, P30xx-P33xx, B1/B2, C1/C2, U1/U2…) → libellé repris de
   `data/dtc_constructeur/<marque>.json` s'il y figure, sinon « code constructeur *Marque*, libellé
   inconnu ». Ces fichiers sont livrés **vides** : le projet n'invente aucun libellé constructeur, même
   si une autre table en contenait un.
2. Code générique traduit dans `data/dtc_fr.json` → libellé FR (titres SAE, avec banque/capteur).
3. Code générique absent du FR mais présent dans la table python-obd → libellé EN + « (non traduit) ».
4. Sinon → « libellé inconnu ».

Pour traduire un code générique : ajouter `"P0xxx": "libellé"` dans `data/dtc_fr.json`.
Les causes probables ne sont pas implémentées (prévues plus tard).

### Codes constructeur d'une marque

`data/dtc_constructeur/<marque>.json` (nom de fichier = marque du profil en minuscules sans accent :
`peugeot.json`, `citroen.json`…). Le fichier est choisi d'après la marque du profil utilisé.

```json
{ "_source": "manuel d'atelier, réf. ...", "P1435": "libellé en français" }
```

Les clés commençant par `_` sont ignorées — `_source` sert à noter d'où vient l'information. Un fichier
absent n'est pas une erreur : le code s'affiche simplement sans libellé. Une table de marque ne peut
**jamais** changer le libellé d'un code générique (P0xxx…), qui reste normalisé.

Un fichier `peugeot.json` vide est livré : Peugeot utilise beaucoup de codes P1xxx, à renseigner depuis
une source vérifiée (documentation constructeur, outil officiel).

## Profils

`profiles/*.json` : `id, nom, marque, modele, annee, carburant, notes, limites_obd`.
`annee` et `carburant` valent `null` tant qu'ils sont inconnus ; les limites de l'OBD-II propres à chaque
véhicule s'affichent en en-tête de chaque commande.

Profils livrés : `clio3`, `a3_2014`, `q3_2021` et `peugeot` (profil générique Peugeot, modèle et année
non renseignés). Pour un véhicule précis, copiez un fichier et renseignez `id`, `nom`, `modele`, `annee`
et `carburant` — rien n'est codé en dur, `--profile` et l'interface listent le dossier.

## Détection du dongle

`valise/ports.py` liste les ports COM (pyserial) et repère le VID `1A86` (CH340). Seuls les ports CH340
sont ouverts automatiquement ; tout autre port (Bluetooth, etc.) doit être désigné avec `--port`.
Sans dongle et sans `--sim` : message « aucun adaptateur détecté » (code de sortie 3), sans traceback.

Pour voir ce que le PC détecte, sans rien tenter sur le véhicule :

```powershell
python -m valise.cli ports
```

L'adaptateur est alimenté par la prise OBD (broche 16) : il doit être branché sur la voiture, **contact
mis**, pour qu'un port COM apparaisse. Si rien n'apparaît ensuite, le pilote CH340 manque (Gestionnaire
de périphériques).

## Requêtes brutes (python-obd 0.7.3)

- **Freeze frame (mode 02)** : python-obd envoie `0202` sans l'octet de numéro de trame (`02 02 00`) et
  décode mal la réponse. Les requêtes sont donc construites à la main (`connection.freeze_command`) et
  réutilisent les décodeurs du mode 01. Seule la trame 0 est lue.
- **Codes permanents (mode 0A)** : absent de python-obd, requête brute également.
- **Effacement (mode 04)** : le décodeur de python-obd renvoie toujours `None` ; le succès est jugé sur
  la présence d'une réponse, puis par relecture des codes.

⚠ Ces requêtes brutes sont testées en décodage (tests unitaires) mais **pas encore sur un vrai
calculateur** : à valider avec le dongle (`--debug` affiche les logs python-obd).

## Arborescence

```
valise/          cli.py, connection.py, ports.py, dtc.py, db.py, profiles.py, vin.py
valise/gui/      app.py, state.py, workers.py, theme.py, pages/, widgets/
valise/ecu/      module constructeur EXPÉRIMENTAL (UDS) ; recipes/ = 4 modèles à compléter
profiles/        clio3.json, a3_2014.json, q3_2021.json, peugeot.json
data/            dtc_fr.json, dtc_constructeur/<marque>.json (livrés vides)
tests/           pytest, mode simulation uniquement (GUI testée hors écran : QT_QPA_PLATFORM=offscreen)
```

## Module constructeur (expérimental)

Lire/effacer les défauts d'autres calculateurs (ABS, airbag...) et modifier UN paramètre à la fois, via des
**recettes** JSON dans `valise/ecu/recipes/`. Le projet ne fournit **aucune** adresse, aucun identifiant,
aucune valeur : vous les remplissez depuis une source vérifiée. Un champ `A_RENSEIGNER` rend la recette
inutilisable. Seuls les services standard UDS (ISO 14229) sont utilisés : 0x10, 0x14, 0x19, 0x22, 0x2E, 0x3E.
KWP2000 n'est pas pris en charge. Le service 0x27 (accès sécurisé) n'est jamais utilisé.

Refusé dès le chargement : immobiliseur, kilométrage, clés, FAP/EGR, licences, et tout ce qui viserait à
empêcher un voyant de s'allumer.

⚠ **Peugeot / PSA** : le modèle `peugeot_dtc_calculateur.json` est fourni pour lire les défauts d'un autre
calculateur, mais beaucoup de calculateurs PSA dialoguent en **KWP2000** (ISO 14230), qui n'est pas
implémenté. Vérifiez d'abord le protocole indiqué par votre source : s'il ne s'agit pas d'UDS, la recette
ne peut pas fonctionner en l'état.

Écriture, dans l'ordre : checklist (chargeur branché, contact mis moteur éteint) -> lecture de la valeur
actuelle -> sauvegarde (base + `var/backups/<date>_<recette>.json`) -> affichage avant/après -> saisie de
`JE COMPRENDS` si la recette est NON VÉRIFIÉE -> écriture d'UN paramètre -> relecture et comparaison ->
bouton « Restaurer la sauvegarde ». L'**essai à blanc** (coché par défaut) journalise sans rien envoyer ;
une écriture réelle n'est possible qu'après un essai à blanc abouti. Toute réponse négative du calculateur
arrête le flux et s'affiche en clair. Le passage à VALIDÉ est une action manuelle (note + date).

L'onglet **Journal** montre les trames hexadécimales horodatées et les exporte en `.txt`.

### Essayer en simulation

En simulation, l'interface fabrique un faux calculateur d'après la recette. Copiez un modèle, remplissez-le
avec des valeurs de TEST (sans rapport avec un véhicule réel), par exemple :

```json
{
  "id": "essai_sim", "nom": "Essai en simulation", "profil_vehicule": "clio3", "categorie": "confort",
  "calculateur": {"nom": "Calculateur de test", "adresse_requete": "7A0", "adresse_reponse": "7A8"},
  "protocole": "CAN_11bit_500k", "session_diagnostic": "etendue", "action": "ecrire_param",
  "lecture": {"did": "1234", "interpretation": {"00": "désactivé", "01": "activé"}},
  "ecriture": {"did": "1234", "valeur": "01"},
  "source": "test", "statut": "NON_VERIFIE", "notes_validation": ""
}
```

puis lancez `python -m valise.gui --sim "P0420" --profile clio3` et ouvrez « Fonctions constructeur ».
Supprimez ce fichier ensuite : ces valeurs n'ont aucun sens pour une vraie voiture.

