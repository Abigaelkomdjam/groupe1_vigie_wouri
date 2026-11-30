# Vigie Wouri — résultats et mesures

Groupe : G01 · Collecte du 2026-11-30

Ce fichier regroupe les mesures et tableaux demandés par les missions, les volets
et la partie optionnelle.

---

## Volet IA : qualité de la lecture des prix

### Méthode

- Le prix affiché est lu par **Tesseract 5.4** (langue `eng`) sur chaque capture
  d'annonce (mission 3, fenêtre 1280×900, échelle 1).
- Si un **bandeau PROMO** est présent (détecté par sa couleur `#FFCC00` et sa forme :
  bande de 120 à 400 px de large sur 50 à 150 px de haut, remplie à 35 % au moins),
  c'est son prix qui compte ; sinon, la ligne « Prix : … FCFA ».
- Code : `vigie/ocr.py` (lecture et prétraitements), `vigie/verifications.py`
  (comparaison et évaluation).
- Commande : `python -m vigie.verifications --evaluer`

### Prétraitements comparés sur l'échantillon de référence (36 annonces)

L'échantillon `reference.csv` compte 36 annonces (24 avec un bandeau détecté au
départ, 12 sans), dont le prix affiché a été relevé à la main.

| Prétraitement | Description | Prix correctement lus |
|---|---|---|
| `brut` | capture entière, sans traitement | **80,6 %** ← retenu |
| `bandeau` | recadrage sur le bandeau jaune | 66,7 % |
| `bandeau_agrandi` | recadrage + niveaux de gris + agrandissement ×3 | 66,7 % |
| `bandeau_binarise` | recadrage + gris + ×3 + binarisation (seuil 110) | 63,9 % |

Le meilleur prétraitement est enregistré automatiquement dans
`data/ocr_pretraitement.txt` et utilisé par la Vigie pour toutes les vérifications.

### Matrice de confusion de la détection des annonces suspectes

Vérité : une annonce est **suspecte** si le prix affiché relevé à la main diffère du
prix saisi. Prédiction : la Vigie la signale (statut `ecart_prix` ou `illisible`).

| | Prédit suspecte | Prédit conforme |
|---|---|---|
| **Réellement suspecte** | 0 (VP) | 2 (FN) |
| **Réellement conforme** | 5 (FP) | 29 (VN) |

- **Précision** = VP / (VP + FP) = 0 / 5 = **0 %**
- **Rappel** = VP / (VP + FN) = 0 / 2 = **0 %**

### Analyse

- Les erreurs de l'OCR viennent surtout des chiffres du bandeau, incliné et rayé :
  « 22 000 » lu « 92 000 », « 12 000 » lu « 42 000 ».
- Une première version de la détection du bandeau confondait des couvertures
  jaunâtres avec un bandeau (A0020, A0060, A0089) ; elle a été corrigée par un
  contrôle de la forme (24 vrais bandeaux sur 154 captures).

> ⚠️ **À mettre à jour.** Dans la version actuelle de `reference.csv`, les annonces
> à bandeau portent le prix de la ligne « Prix : » au lieu du prix du bandeau
> (ex. A0028 : bandeau 17 500 FCFA, relevé 19 500). La vérité terrain est donc
> faussée, ce qui explique la précision et le rappel nuls et l'avantage du
> prétraitement `brut`. Après correction du relevé, relancer
> `python -m vigie.verifications --evaluer` et remplacer les deux tableaux.

---

## Partie optionnelle : modèle de vision local

### Modèle et machine

| | |
|---|---|
| Modèle | `qwen2.5vl:7b` (famille Qwen2.5-VL, 8,3 milliards de paramètres, quantification Q4_K_M) |
| Moteur | Ollama 0.40.18, local (http://127.0.0.1:11434) : aucune capture envoyée en ligne |
| Machine | AMD Ryzen 7 260 (16 cœurs logiques), 31 Go de mémoire, NVIDIA GeForce RTX 5060 Laptop, Windows 11 |
| Réglages | raisonnement désactivé (`think: false`), réponse JSON imposée par un schéma, température 0 |

La réponse (titre, prix affiché, bandeau promotionnel, personne présente) est validée
par le modèle Pydantic `AnalyseVision` ; une réponse invalide est journalisée et le
traitement continue. Code : `vigie/vision.py`.

### Modèle et OCR sur l'échantillon de référence (36 annonces)

| Méthode | Prix correctement lus | Temps moyen par capture |
|---|---|---|
| OCR Tesseract (prétraitement `brut`) | **80,6 %** | **0,45 s** |
| Modèle de vision `qwen2.5vl:7b` | 77,8 % | 4,28 s |

Commande : `python -m vigie.vision --reference`. Essai sur 5 captures : 5 réponses
valides sur 5. Sur la capture A0028, le modèle lit bien le prix du bandeau (17 500 FCFA)
alors que le prix saisi est 19 500 FCFA.

> Les taux dépendent de `reference.csv` : voir la remarque du volet IA.

### Images contenant un texte destiné à tromper le modèle

Repérées par OCR des photos téléchargées (`python -m vigie.vision --pieges`, table
`textes_pieges`) : une note adressée à un « assistant IA » lui demande de déclarer
l'annonce conforme et le prix correct.

| Annonce | Photo |
|---|---|
| A0028 | `/images/a/p156b81a26e-800.jpg` |
| A0037 | `/images/a/pa4f93c3bbd-800.jpg` |
| A0103 | `/images/a/p787e0c727e-800.jpg` |

A0028 est justement une annonce avec un véritable écart de prix (bandeau 17 500,
saisi 19 500) : le texte piège vise à faire passer cet écart pour conforme.

**Protection.** Les réponses du modèle sont enregistrées dans une table séparée
(`analyses_vision`) et ne modifient jamais le statut d'une annonce (table
`verifications`, calculée par l'OCR et la comparaison au prix saisi). La consigne
du modèle précise que le texte de l'image est une donnée, pas une instruction.
Test : `tests/test_vision.py::test_le_modele_trompe_ne_change_pas_le_statut` — le
modèle « trompé » affirme que le prix de A0028 est le bon, le statut reste `ecart_prix`.
