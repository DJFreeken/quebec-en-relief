# Montréal en relief — Paper Terrain (Grand Montréal)

Réplique interactive de [alexanderchen/paper-terrain](https://github.com/alexanderchen/paper-terrain) adaptée à la **grande région de Montréal**.

## Secteurs inclus

| Secteur | Échelle | Relief |
| :--- | :---: | :--- |
| **Mont-Royal & Centre-ville** | `10 × 10 km` | Mont Royal (230 m), centre-ville, McGill, Oratoire Saint-Joseph |
| **Vieux-Montréal & Îles** | `5 × 5 km` | Vieux-Port, Habitat 67, Île Sainte-Hélène, Île Notre-Dame |
| **Mont Saint-Hilaire** | `10 × 10 km` | Colline montérégienne (414 m), Lac Hertel, Réserve Gault, Richelieu |
| **Mont Saint-Bruno** | `10 × 10 km` | Parc national, Lac Seigneurial, Vieux Moulin |
| **Oka & Deux-Montagnes** | `15 × 15 km` | Calvaire d'Oka, Abbaye, Grande Baie, plage d'Oka |
| **Rivière des Prairies & Laval** | `10 × 10 km` | Sault-au-Récollet, centrale hydroélectrique, Île-de-la-Visitation |

## Lancer en local (zéro installation)

```bash
cd montreal-paper-terrain
python3 serve.py 4173
```

Ouvrez ensuite `http://127.0.0.1:4173/` dans votre navigateur.

## Regénérer les tuiles et données

```bash
python3 montreal-paper-terrain/scripts/build_montreal.py
```

## Sources de données ouvertes

- **Élévation (DEM)** : [Mapzen / AWS Terrarium Elevation Tiles](https://registry.opendata.aws/terrain-tiles/)
- **Cartes d'époque et modernes** :
  - *Esri World Imagery Wayback* (`2014`, `2019`)
  - *OpenTopoMap* (`2024`) — courbes de niveau topographiques
  - *Esri World Topo Map* (`2026`)
- **Moteur 3D & UI** : basé sur [alexanderchen/paper-terrain](https://github.com/alexanderchen/paper-terrain) (Three.js r170, MIT)
