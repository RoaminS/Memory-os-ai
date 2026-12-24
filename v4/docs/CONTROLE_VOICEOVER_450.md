# Contrôle manuel VoiceOver — tableau de bord (4.5.0, Lot 4)

**Statut : FAIT, déclaré conforme par le mainteneur le 2026-12-24, sans relevé ligne par ligne.** À la
question « As-tu fait la vérification VoiceOver ? », le mainteneur a répondu « Oui, c'est bon », sans autre détail : les colonnes
« Entendu » et « OK » restent donc vides, et cette fiche ne prouve ni chaque étape ni la version de la page. Les contrôles automatiques
(`ui/browser/`) vérifient les noms, l'ordre du clavier et les contrastes ; ils ne disent pas ce qu'un lecteur d'écran prononce.

## Préparation (5 minutes)
1. Serveur d'essai avec des données fictives, jamais la production : `PYTHON=<python avec les paquets> python ui/browser/host.py`.
   Il affiche une ligne avec `url` : l'ouvrir dans **Safari**. Elle ne sert qu'une fois. Ctrl+D l’arrête.
2. VoiceOver : Cmd+F5. Touches VO = Ctrl+Option.

| À remplir | Valeur |
|---|---|
| Date, personne | déclaré le 2026-12-24 par le mainteneur ; date exacte de l'écoute non relevée |
| macOS, Safari | non relevé |
| Empreinte de `dashboard.html` (12 premiers caractères, affichés par `memory-os-admin ui`) | non relevée pendant l'écoute ; page figée dans la 4.5.0 : `5f678bc456d0` |

## Parcours (cocher seulement si c'est entendu tel quel)

| # | Action | Attendu | Entendu | OK |
|---|---|---|---|---|
| 1 | Ouvrir la page | « Memory OS ai », puis le cadre « Memory OS ai dashboard » | | ☐ |
| 2 | Rotor (VO+U), titres | « Memory OS ai dashboard » comme titre de niveau 1 du cadre | | ☐ |
| 3 | Tab jusqu'au champ projet | « Project », champ de texte avec liste | | ☐ |
| 4 | Tab | « Search facts », champ de recherche | | ☐ |
| 5 | Tab, puis flèche droite | « Facts », onglet sélectionné, 1 sur 3 ; puis « Tasks », sélectionné | | ☐ |
| 6 | Bouton du thème, Entrée | « Theme: light. Change theme », puis l'annonce « Theme light » | | ☐ |
| 7 | Filtre « Decisions », Entrée | bouton enfoncé ; puis l'annonce du nombre d'éléments ; le curseur reste sur le bouton | | ☐ |
| 8 | Première ligne d'un fait, Entrée | texte du fait, type, date ; puis « Inspector open. Escape closes it. » | | ☐ |
| 9 | Échap | retour sur la même ligne, lue de nouveau | | ☐ |
| 10 | Un fait remplacé | le mot « replaced » est prononcé | | ☐ |
| 11 | Fenêtre étroite (moins de 720 px), ouvrir une ligne | « dialogue » annoncé ; impossible d'en sortir sans Échap ou « Close the inspector » | | ☐ |
| 12 | « Forget… », puis « Cancel » | la question est lisible ; retour sur « Forget… » ; rien n'est effacé | | ☐ |
| 13 | Onglet Tasks, « Block… », valider sans rien écrire | l'erreur « Fill in the required fields. » est annoncée seule | | ☐ |
| 14 | Recherche « harbour », Entrée | l'annonce du nombre de résultats | | ☐ |
| 15 | Case « Single-key shortcuts », Espace ; puis la touche 2 | décochée ; la vue ne change plus | | ☐ |
| 16 | Arrêter `host.py`, puis changer d'onglet | l'erreur est annoncée sans qu'on la cherche | | ☐ |

## Verdict
- ☑ Conforme (déclaration d'ensemble du mainteneur). ☐ Non conforme : lignes n° … Remarques : aucune transmise.
