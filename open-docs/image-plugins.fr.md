# Plug-ins d’image

[简体中文](image-plugins.md) | [English](image-plugins.en.md) | [Français](image-plugins.fr.md)

[Retour à l’accueil](../README.fr.md) · [Documentation](README.fr.md)

Cette page s’adresse à ceux qui veulent écrire un plug-in pour OPS. Un plug-in est un dossier qui contient un manifeste et un peu de code pour traiter une photo. Une fois installé, il apparaît sous « Plug-ins » dans la barre d’outils d’édition. Annulation, enregistrement et export fonctionnent comme pour les outils intégrés.

> **Sécurité :** un plug-in s’exécute avec vos droits. Il peut lire et modifier vos fichiers et accéder au réseau. Le processus séparé évite seulement qu’un plantage touche OPS ; il n’arrête pas un plug-in malveillant. N’installez que des plug-ins de confiance.

## Commencer par un essai

Le dépôt contient un [plug-in d’exemple](../resources/image_plugins/org.openpicturestudio.examples). Faites-en un paquet :

```powershell
Compress-Archive resources/image_plugins/org.openpicturestudio.examples/* example.zip
Rename-Item example.zip example.opsplugin
```

Ouvrez ensuite « Paramètres » → « Outils » dans OPS, cliquez sur « Installer un plug-in… » et choisissez `example.opsplugin`.

Un fichier `.opsplugin` est une archive ZIP. Vous pouvez compresser le contenu du dossier ou le dossier lui-même.

## Le plug-in minimal

`plugin.json` décrit le plug-in et ses paramètres :

```json
{
  "manifest_version": "2.0",
  "runtime": "subprocess_python",
  "plugin_id": "my_name.brighten",
  "version": "1.0",
  "name": "Éclaircir",
  "entrypoint": "plugin.py",
  "declared_nodes": [
    {
      "node_id": "brighten",
      "label": "Éclaircir",
      "contract_version": "image/2",
      "supports_proxy": true,
      "parameters": [
        {"name": "stops", "label": "Diaphragmes", "type": "number", "default": 0.5, "minimum": -3, "maximum": 3, "step": 0.1}
      ]
    }
  ]
}
```

`plugin.py` contient une fonction `process` :

```python
import numpy as np


def process(pixels, params, info):
    return pixels * np.float32(2 ** params["stops"])
```

OPS construit le panneau à partir du manifeste. Vous n’écrivez aucune interface.

## Manifeste

**Plug-in**

| Champ | Description |
| --- | --- |
| `manifest_version` | Toujours `"2.0"` |
| `runtime` | `"subprocess_python"` avec un fichier `.py`, ou `"subprocess_executable"` avec un `.exe` |
| `plugin_id` | Éditeur et nom du plug-in, par exemple `my_name.brighten`. Minuscules, chiffres, tirets bas et points seulement |
| `version` | Version. Changez-la dès que le contenu change : un paquet de même version au contenu différent est refusé |
| `name` | Nom affiché. Facultatif |
| `entrypoint` | Fichier d’entrée |
| `declared_nodes` | Les outils du plug-in, au moins un |

**Outil**

| Champ | Description |
| --- | --- |
| `node_id` | Identifiant de l’outil |
| `label` | Nom de l’outil. S’il manque, l’identifiant est affiché |
| `contract_version` | `"image/2"` pour une fonction, `"image/1"` pour lire et écrire les fichiers vous-même |
| `parameters` | Paramètres. Facultatif |
| `supports_proxy` | L’outil accepte-t-il une photo réduite ? `false` par défaut. `true` accélère beaucoup les aperçus |
| `cache` | `"deterministic"` (par défaut) : même entrée, même résultat. `"seeded"` : aléatoire, mais fixé par une graine en paramètre. `"never"` : différent à chaque fois, les résultats ne sont pas gardés |
| `timeout_sec` | Durée maximale en secondes, de 1 à 300, 30 par défaut |

**Paramètre**

| Champ | Description |
| --- | --- |
| `name`, `label` | Identifiant et nom |
| `type` | `number` et `integer` sont des curseurs, `boolean` un interrupteur, `string` un champ de texte |
| `default` | Valeur par défaut |
| `minimum`, `maximum` | Les deux extrémités du curseur. Obligatoires |
| `step` | Taille d’un cran du curseur. Facultatif. Les extrémités et la valeur par défaut doivent en être des multiples |
| `choices` | Les valeurs possibles. Le réglage devient un menu déroulant |

Un nom peut être un texte, ou un texte par langue :

```json
"label": {"zh-CN": "档数", "en": "Stops", "fr": "Diaphragmes"}
```

## Traiter une photo

Les trois arguments de `process(pixels, params, info)` :

- `pixels` : tableau `float32` hauteur × largeur × 3, en sRGB linéaire. Les valeurs peuvent dépasser 1.
- `params` : les valeurs des paramètres.
- `info` : `node_id` est l’outil ; `size` la largeur et la hauteur de ce calcul ; `reference_size` la largeur et la hauteur d’origine de la photo ; `proxy` indique un aperçu réduit ; `alpha` est la transparence, ou `None`.

Renvoyez un tableau de la même taille.

À retenir :

- **Adaptez les rayons.** Avec `supports_proxy: true`, l’aperçu reçoit une photo réduite. Multipliez les valeurs en pixels, comme un rayon de flou, par `info["size"][0] / info["reference_size"][0]` pour que l’aperçu corresponde à l’export.
- **Chargez les modèles en tête de module.** Le processus est gardé et réutilisé : ils ne sont chargés qu’une fois. Il se termine après 30 secondes sans usage.
- **N’écrivez pas dans le dossier du plug-in.** Si un fichier change, OPS considère le plug-in comme modifié et le désactive jusqu’à sa réinstallation. Utilisez le dossier temporaire du système.
- **Levez une exception en cas d’erreur.** L’utilisateur voit le nom du plug-in et la dernière ligne de l’exception. Il ne voit pas ce que vous affichez avec `print`.
- **Placez les bibliothèques tierces dans `lib/`.** Seuls la bibliothèque standard de Python 3.13 (sans tkinter) et NumPy sont fournis. Le dossier du plug-in et son `lib/` sont tous deux importables.

## Pendant le déplacement d’un curseur

Quand on déplace un autre curseur, l’image n’attend pas le plug-in. OPS retient par combien le plug-in a multiplié chaque pixel la dernière fois, l’applique à la nouvelle image et laisse le plug-in rattraper son retard en arrière-plan. Le vrai résultat le remplace au relâchement.

Quand on déplace un curseur du plug-in lui-même, si celui-ci est lent et déclare `supports_proxy: true`, OPS le fait travailler sur une photo encore plus petite, puis à la taille normale au relâchement.

## Changer la transparence ou la taille

Par défaut, la transparence et la taille ne doivent pas changer. Pour les modifier, déclarez `image` dans l’outil :

- `"image": {"alpha": "transform"}` : renvoyez `(pixels, alpha)`, où `alpha` est un tableau hauteur × largeur aux valeurs entre 0 et 1.
- `"image": {"geometry": "resize"}` avec `"output_size": [largeur, hauteur]` : renvoyez une photo de cette taille.

## Fournir son propre programme

Pour un autre langage ou de grosses dépendances, placez un programme dans le plug-in et déclarez `"runtime": "subprocess_executable"` et `"contract_version": "image/1"`. OPS le lance une fois par calcul.

Le programme lit du JSON sur l’entrée standard :

```json
{
  "protocol": "image/1",
  "node_id": "brighten",
  "params": {"stops": 0.5},
  "input": {"pixels": "…/input.npy", "alpha": null, "size": [1600, 1067], "reference_size": [6048, 4032], "proxy": true},
  "output": {"pixels": "…/output.npy", "alpha": "…/output-alpha.npy", "size": [1600, 1067]}
}
```

La photo est un fichier NPY `float32`. Écrivez le résultat dans `output.pixels`, puis ceci sur la sortie standard :

```json
{"protocol": "image/1", "status": "ok", "alpha": false}
```

Mettez `alpha` à `true` si vous avez écrit le fichier de transparence. En cas d’erreur, terminez avec un code différent de 0 et écrivez la raison sur la sortie d’erreur ; l’utilisateur en voit la dernière ligne.

En cas d’annulation ou de dépassement du temps, OPS arrête le programme et tous ceux qu’il a lancés.

Un script Python peut aussi utiliser `image/1`, mais il redémarre à chaque calcul et reste plus lent qu’une fonction.

## Versions

- Une photo retient la version qu’elle utilise. Après une mise à jour, les anciennes photos gardent l’ancienne version et le même rendu. Réinitialisez l’étape sur une photo pour passer à la nouvelle version.
- L’ancienne et la nouvelle version peuvent être installées ensemble. Le menu « Plus » permet de revenir à une ancienne version ou d’en désinstaller une.
- Si une photo demande une version absente, OPS indique le plug-in et la version, et garde les paramètres. Réinstallez cette version ou retirez l’étape pour continuer.

## Limites

- Un paquet contient au plus 2 Go et 10 000 fichiers, sans liens.
- Les étapes de plug-in passent après le recadrage et avant les filtres.
- Il n’y a pas de boutique de plug-ins, et ils ne se mettent pas à jour tout seuls.

## Documentation associée

- [Architecture et accélération native](architecture.fr.md)
- [Développement et compilation](building.fr.md)
- [Feuille de route](roadmap.fr.md)
