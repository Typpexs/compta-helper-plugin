# Extension Claude « compta-helper » — conception

Date : 2026-12-10
Statut : relu (builder check), en attente de validation

## 1. Intention

compta-helper (backend FastAPI + frontend) a été fermé. Son cœur utile, ce sont
les parsers de relevés bancaires et de LCR, qui transforment un PDF en écritures
comptables prêtes à coller dans ACD. L'objectif est de garder ce cœur et de le
rendre disponible **dans Claude Desktop (Claude « normal », pas Claude Code)**
sous forme d'extension locale, comme l'extension ACD Suite Expert (acd-mcp).

Usage visé : le collaborateur du cabinet dit à Claude « traite
`Z:\CLIENTS\<client>\BANQUE\LCR` ». L'extension
lit tous les PDF du dossier sur le poste, choisit le bon parser, produit les
écritures, les enregistre dans un fichier ACD et les met dans le presse-papier.
L'utilisateur fait Ctrl+V dans la saisie ACD.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs (V1)**
- Relevés bancaires PDF natifs des 14 banques supportées par le backend (BAMI,
  Banque Populaire, La Banque Postale, BNP, Bourso, Caisse d'Épargne, CCF, CIC,
  Crédit Agricole, Crédit Mutuel, LCL, Pouyanne, Qonto, Société Générale).
- LCR PDF natives des parsers du backend (Banque Populaire, Crédit Agricole, LCL,
  Société Générale, CCF relevé carte, et le parser générique).
- Traitement **par lot** : un dossier entier, ou plusieurs fichiers, en un appel.
- **Repli lu par Claude** : quand aucun parser natif ne convient (scan, banque
  inconnue, parser en échec), Claude lit le PDF lui-même et transmet les
  opérations à l'extension, qui génère les écritures avec les mêmes règles.
- Au début, demander les comptes : **compte d'attente 471000** et **compte pivot
  472000** par défaut (décision de l'utilisateur), plus **compte banque 512000**
  (proposition, nécessaire aux relevés).
- Sortie : un fichier ACD `.txt` **et** les écritures **dans le presse-papier
  Windows**, en **un seul lot** pour un seul Ctrl+V dans ACD.

**Non-objectifs (V1)**
- Bouton « Copier » affiché dans la conversation (MCP Apps) : envisagé en V2.
- Relevés de règlements (« settlements ») hors CCF, et tout le chemin OCR/vision
  du backend (service OCR, Scaleway…).
- Écriture directe dans ACD par API (c'est le rôle de l'extension ACD).
- Base de données, comptes utilisateurs, préférences par client.

**Anti-objectifs (ce qui serait un échec même si ça « marche »)**
- Des écritures différentes de celles que produisait compta-helper pour un même
  PDF natif.
- Un contrôle de totaux en échec passé sous silence.
- Des écritures retapées par Claude dans le chat (risque d'altération) : le
  contenu collé dans ACD vient toujours de l'extension.
- Une extension lourde qui embarque FastAPI, SQLAlchemy, etc.

## 3. Contraintes

- **Fichiers sur le poste** : un PDF glissé dans le chat n'est pas accessible à
  l'extension (Claude n'en reçoit pas le chemin). L'utilisateur donne un chemin
  (fichier ou dossier). Le lecteur réseau `Z:` est accessible (vérifié : 27 LCR
  Crédit Agricole natives dans le dossier d'exemple, texte extractible).
- **Pas de serveur** : tout tourne en local, hors ligne pour le chemin natif.
- **Python + uv**, packagé en `.mcpb` (manifest 0.4, `server.type: "uv"`), sur le
  modèle de `C:/Users/MARTIN/Work/acd-mcp/plugins/acd/server`.
- **Le backend est en lecture seule** : on n'écrit rien dans
  `C:/Users/MARTIN/Work/backend-compta-helper`. On y copie du code.
- **Données clients** : les PDF de test du backend sont de vrais relevés clients
  (non versionnés). Aucun PDF client dans le dépôt ni dans le `.mcpb`.

## 4. Approches envisagées

1. **Copier les parsers natifs dans l'extension** — *choisie par l'utilisateur.*
   On recopie les parsers et leur fermeture d'imports (pandas + pdfplumber
   uniquement), en retirant ce qui dépend du serveur. Autonome, léger, hors
   ligne. Coût : les corrections futures se font dans l'extension (qui devient
   la référence, puisque compta-helper est fermé).
2. Embarquer le backend entier comme wheel (comme `acd_client` dans acd-mcp) :
   rien à recopier, mais entraîne FastAPI, SQLAlchemy, auth… et dépend d'un
   projet fermé. Écartée.
3. Tout faire lire par Claude, sans parsers : simple mais perd la fiabilité et
   les contrôles de totaux. Écartée.

## 5. Ce qui a été décidé

### 5.1 Parcours utilisateur

```
1. Utilisateur : « Traite Z:\...\LCR\11 »
2. Claude      : « Compte d'attente 471000, pivot 472000, banque 512000 — je garde ? »
3. Extension   : liste les PDF, détecte type + banque, parse chaque fichier,
                 contrôle les totaux, génère les écritures du lot,
                 écrit le fichier ACD, copie le lot dans le presse-papier.
4. Claude      : résumé par fichier (banque, nb d'opérations, totaux, statut)
                 + « C'est dans ton presse-papier. » + liste des fichiers à vérifier.
5. Utilisateur : Ctrl+V dans ACD.
```

- La copie dans le presse-papier a lieu **une seule fois, quand tout le lot est
  fini**, y compris les fichiers passés en repli Claude (traités dans la foulée),
  faite par l'extension elle-même (pas par Claude). Décision de l'utilisateur :
  un seul Ctrl+V. Le lot est donc un état ouvert sur plusieurs appels d'outil
  (traitement natif → repli Claude → finalisation/copie).
- « Recopie les écritures » remet le dernier lot dans le presse-papier sans
  relancer le traitement.
- **Un fichier en échec n'empêche pas la copie du reste** : un PDF natif dont le
  parser échoue part en repli Claude ; un fichier lu par Claude dont les totaux
  ne collent pas (ou sans totaux imprimés) est **exclu du lot** (décision de
  l'utilisateur), sauf s'il demande explicitement de le forcer. Claude liste
  clairement les fichiers exclus et pourquoi.
- **Un lot = un seul compte banque** (décision de l'utilisateur). Deux comptes
  bancaires → deux lots.
- Les comptes sont demandés une fois par conversation ; les valeurs par défaut
  peuvent aussi être réglées dans les paramètres de l'extension.

### 5.2 Routage

C'est **le code** qui choisit le parser, comme compta-helper : par mots-clés
dans le texte du PDF (registres du backend). Claude ne prend la main que si
aucun parser natif ne convient.

Pour chaque PDF :
1. **Natif ou non** : règles de `PdfInspectionService` (page native si ≥ 200
   caractères et ≥ 40 mots ; document natif selon `_classify_document`).
2. **Type de document** (relevé ou LCR) : le backend le faisait choisir à
   l'utilisateur (deux écrans d'upload). Ici : paramètre de l'outil (`releve`,
   `lcr`, `auto`). Claude le renseigne d'après la demande ou le chemin (ex.
   dossier `LCR`). En `auto`, le nom de la banque ne suffit pas (il apparaît
   aussi sur les relevés) : un PDF n'est classé LCR que s'il contient en plus
   une signature propre aux LCR / relevés carte (ex. « date de reglement »,
   « lettres de change », « tireur », « releve carte ») ; sinon relevé.
   *(Choix du rédacteur : détection plus stricte que le backend, qui ne
   détectait pas le type.)*
3. **Banque** : mêmes règles de détection que le backend (texte normalisé NFKD →
   ASCII → minuscules ; registre relevés dans l'ordre, premier match ; registre
   LCR au meilleur score).
4. **Parse** avec le parser de la banque. Pour une LCR native dont la banque
   n'est pas reconnue, le parser **générique** du backend est utilisé, comme
   dans `NativeLcrService` *(choix du rédacteur, fidèle au backend)*. Si le PDF
   n'est pas natif, si aucun parser ne convient (relevé de banque inconnue) ou si
   le parser lève une erreur (contrôle de totaux, date illisible, aucune ligne)
   → le fichier part en **repli Claude**.

### 5.3 Repli lu par Claude

- L'extension rend à Claude les pages du PDF en images (rendu local) pour qu'il
  les lise, même quand le fichier vient d'un dossier (pas besoin de glisser le
  PDF dans le chat).
- Claude transmet à l'extension ce qu'il a lu :
  - **relevé** : les opérations (date, libellé, débit, crédit) et les totaux /
    soldes imprimés (total débit, total crédit, ou soldes début et fin) ;
  - **LCR** : par remise, la date de règlement, le total imprimé, et pour chaque
    effet le tireur, la référence et le montant.
- L'extension génère les écritures avec les **mêmes règles** que le chemin
  natif et vérifie la somme contre les totaux transmis (au centime pour un
  relevé, tolérance 0,01 par remise pour une LCR).
- **Écart ou totaux absents → fichier exclu du lot** (décision de
  l'utilisateur) ; Claude montre l'écart. L'utilisateur peut demander
  explicitement de le forcer ; il est alors inclus et marqué comme tel dans le
  résumé.
- Le résumé indique clairement « lu par Claude » pour ces fichiers.
- Un PDF glissé directement dans le chat suit le même chemin (Claude le lit et
  transmet les opérations).

### 5.4 Écritures

**Relevé bancaire** (repris tel quel du backend,
`statement_exports/csv.py::generic_accounting_lines_for_operation`) :
- 2 lignes par opération, pièce = numéro d'opération (1..N, **continu sur tout
  le lot**).
- Sortie d'argent : banque (512000) au crédit, attente (471000) au débit.
  Entrée : banque au débit, attente au crédit.
- Libellé = libellé de l'opération sur les deux lignes ; colonne `ext` vide.
- Montant nul refusé.
- Avant cela, le post-traitement natif du backend est conservé à l'identique :
  tri, conversion des côtés, `OperationSideReconciler`, contrôle des totaux
  (`NativeBankStatementService._parse_statement`).

**LCR** (repris de `lcr_native_parsing/accounting.py`) :
- Par remise : une ligne par effet au **débit du 471000** (« LCR <tireur>
  <référence> »), une ligne total au **crédit du 472000** (« LCR TOTAL
  jj/mm/aaaa »), à la date de règlement de la remise.
- Contrôle : somme des effets = total imprimé (tolérance 0,01) par remise.
- **Pièce : un numéro par remise** (décision de l'utilisateur) : toutes les
  lignes d'une remise (effets 471 + total 472) partagent la pièce, qui est donc
  équilibrée. La numérotation est continue sur tout le lot, partagée avec les
  relevés si le lot en contient (le backend laissait la pièce vide).
- Le backend ne produisait pas de format ACD pour les LCR ; on applique le même
  format ACD que pour les relevés (les colonnes sont identiques).

### 5.5 Format ACD

Repris de `statement_exports/acd.py` : colonnes date `jj/mm/aaaa`, pièce,
compte, libellé, ext, débit, crédit ; séparateur tabulation ; fin de ligne
CRLF ; pas d'en-tête ; pas de guillemets ; caractères de contrôle remplacés par
des espaces ; montants `1234.56` ; UTF-8 sans BOM. Le fichier et le
presse-papier contiennent exactement le même texte.

### 5.6 Code repris du backend

Copie dans le paquet de l'extension (imports réécrits), sans rien modifier dans
le backend :
- `services/bank_statement_native_parsing/**` (base, registre, 14 parsers, utils).
- `services/native_bank_statement_service.py`.
- `services/bank_statement_parsing/{models, reconciliation,
  amount_anchored_geometry, text_normalization}.py`.
- `services/lcr_native_parsing/**`, `services/native_lcr_service.py`,
  `lcr_parsing/{models, settlement_adapter}.py`, `settlement_parsing/*`,
  `bank_statement_parsing/normalizer.py` (requis par le parser générique / CCF).
- Extraits seulement : la détection de banque et la classification natif/scan
  de `bank_statement_analysis.py` et `lcr_analysis.py` ;
  `generic_accounting_lines_for_operation` (csv.py) ; `serialize_acd_rows` et
  `acd_rows` (acd.py) ; `ValidationError` remplacée par une exception locale.
- **Non repris** : `statement_exports/csv.py` entier (il tire `lcr_parsing/ocr.py`
  et tout l'OCR), `ocr_variant_taxonomy`, `lcr_parsing/ocr.py`, tout le chemin
  OCR/vision, l'API, la base.
- Les `__init__.py` qui importent l'OCR par effet de bord sont remplacés par des
  versions minimales.

### 5.7 Extension

- Paquet `.mcpb`, `manifest_version 0.4`, `server.type "uv"`, même commande `uv
  run --quiet --frozen --no-dev --directory ${__dirname} src/main.py` que
  acd-mcp ; `uv.lock` versionné.
- SDK MCP officiel (`mcp>=2.3,<3`, `MCPServer`), même schéma que acd-mcp :
  décorateur `tool()` + `_guard()`, paramètres `Annotated[..., Field(...)]`,
  résultats JSON texte, erreurs métier en `ToolError` en français.
- Dépendances : `mcp`, `pydantic`, `pandas`, `pdfplumber`, plus de quoi rendre
  une page PDF en image (ex. `pypdfium2`, déjà utilisé par le backend).
- `user_config` : comptes par défaut (attente 471000, pivot 472000, banque
  512000) et dossier de sortie optionnel.
- Script de build adapté de `acd-mcp/plugins/acd/server/build_mcpb.py` ; tests
  et fixtures exclus du paquet.
- Instructions serveur (texte vu par Claude) : demander/confirmer les comptes au
  début, traiter par lot, ne jamais retaper les écritures, signaler les fichiers
  à vérifier, proposer « recopie ».

## 6. Vérification attendue

- **Identité avec le backend** : sur des PDF natifs réels disponibles en local
  (ex. un dossier de LCR réel, et les PDF que l'utilisateur fournira), le texte
  ACD produit par l'extension doit être identique à celui produit par le code du
  backend (importé en lecture seule depuis sa copie locale, sa fermeture
  n'utilisant que pandas/pdfplumber). Pour les LCR, le backend n'ayant pas de
  sortie ACD, la référence est son tableau d'écritures
  (`build_lcr_remittance_entries_dataframe` via `NativeLcrService`) : mêmes
  dates, comptes, libellés et montants, la pièce mise à part. Ces tests sont
  locaux, sautés si les PDF sont absents, et ne versionnent aucun PDF client.
- Portage des tests synthétiques du backend : réconciliation, settlements,
  parser CA unitaire, partie synthétique de l'export ACD.
- Tests propres à l'extension : format ACD, numérotation de pièces sur un lot,
  presse-papier (accents, tabulations), repli Claude.

## 7. Laissé au builder

- Découpage en modules, noms des outils MCP et de leurs paramètres.
- Mécanisme du presse-papier Windows (API Win32 `CF_UNICODETEXT` via ctypes, ou
  autre) — doit préserver accents et tabulations ; macOS via `pbcopy`.
- Format exact du résumé renvoyé à Claude ; pagination si lot très gros.
- Nom et emplacement exacts du fichier ACD.
- Où conserver le dernier lot pour « recopie » et l'état du lot ouvert
  (mémoire + fichier).

## 8. Choix faits par le rédacteur (à vérifier)

- Compte banque 512000 demandé en plus des comptes d'attente et pivot.
- `auto` : détection LCR plus stricte que le backend (signature de type exigée).
- LCR native de banque inconnue → parser générique (comme le backend), repli
  Claude seulement s'il échoue.
- Repli Claude également disponible pour les LCR scannées (schéma par remise).
