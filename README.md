# Compta Helper — extension Claude

Transforme des PDF de **relevés bancaires** et de **LCR** en écritures **ACD**, par lot,
et les met dans le presse-papier : un seul Ctrl+V dans la saisie ACD.

- Les PDF natifs sont lus par les parsers de compta-helper (14 banques pour les relevés,
  5 parsers LCR + générique), avec contrôle des totaux imprimés.
- Les autres (scans, PDF dont le texte n'est pas exploitable, banque inconnue) sont lus
  par Claude ; l'extension fait les écritures et les contrôle. Un fichier dont les totaux ne
  collent pas est exclu du lot, sauf demande explicite de le forcer.
- Le lot est écrit dans un fichier `ecritures_acd_AAAAMMJJ-HHMMSS.txt` (tabulations, sans
  en-tête, UTF-8) et copié dans le presse-papier.

Écritures produites :

| Document | Par pièce |
|---|---|
| Relevé | une pièce par opération : banque (512000) et attente (471000) |
| LCR | une pièce par remise : effets au débit de l'attente (471000), total au crédit du pivot (472000) |

La numérotation des pièces est continue sur tout le lot.

## Installer

1. Télécharger `compta-helper-X.Y.Z.mcpb` depuis la
   [dernière release](https://github.com/Typpexs/compta-helper-plugin/releases/latest).
2. Dans Claude : Réglages, Application de bureau, « Gérer » à côté d'Extensions, Paramètres
   avancés, Extension Developer, « Install Extension… », puis choisir le fichier.
3. Régler si besoin les comptes par défaut et le dossier du fichier ACD.

L'application installe elle-même Python et les dépendances : rien à installer à la main, pas de
terminal. Au premier lancement, la préparation peut prendre une minute et demande internet.

## Utiliser

Dans Claude :

> Traite `Z:\CLIENTS\<client>\BANQUE\LCR`

Claude confirme les comptes, traite le dossier, lit les scans, puis annonce que le lot est dans
le presse-papier. « Recopie les écritures » le remet dans le presse-papier.

Un PDF glissé dans la conversation n'est pas accessible à l'extension (Claude n'en reçoit pas le
chemin) : Claude le lit lui-même et transmet ce qu'il lit, sans les contrôles des parsers. Pour
profiter des parsers, donner plutôt le chemin du fichier ou du dossier.

## Développer

```powershell
uv sync
uv run pytest
```

- `src/compta_helper_mcp/backend/` est **généré** depuis backend-compta-helper (lecture seule) :
  `uv run python scripts/sync_backend.py [--backend CHEMIN]`. Ne pas le modifier à la main.
- Les tests marqués `local_pdf` / `backend` comparent l'extension au code du backend sur des PDF
  clients présents en local. Ils sont sautés sans eux. Dossiers : variable `COMPTA_PDF_DIRS`
  (séparés par `;`) ; les relevés doivent s'appeler `releve*.pdf`. Code du backend :
  `COMPTA_BACKEND_SRC`. Aucun PDF n'est versionné.
- Le test du presse-papier (Windows) remplace son contenu.
- Paquet : `uv run python build_mcpb.py` → `dist/compta-helper-<version>.mcpb`.
- Release : pousser un tag `vX.Y.Z` égal à la version de `pyproject.toml` ; l'action GitHub
  construit le `.mcpb` et publie la release.
