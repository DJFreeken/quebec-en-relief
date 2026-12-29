#!/usr/bin/env python3
"""
Fetch real AWS Terrarium DEM elevation tiles + multi-era map tiles for Greater Montreal
and build the full `paper-terrain` static data bundle (zero external Python packages, uses ffmpeg).
"""
import json
import math
import os
import struct
import subprocess
import sys
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACES_DIR = ROOT / "places"
CACHE_DIR = Path("/tmp/mtl_paper_terrain_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = "MontrealPaperTerrain/1.0 (+local static viewer)"
EARTH_R = 6378137.0
ORIGIN_SHIFT = 2.0 * math.pi * EARTH_R / 2.0
SLAB_SIZE = 10.0

# --- 6 iconic sectors of Greater Montreal ---
PLACES = [
    {
        "id": "centre-ville-mont-royal",
        "title": "Mont-Royal & Centre-ville",
        "lat": 45.5048,
        "lon": -73.5772,
        "halfKm": 5.0,
        "demZoom": 12,
        "mapZoom": 13,
        "events": [
            {"year": "1821:", "caption": "Université McGill fondée au pied du mont.", "lat": 45.5048, "lon": -73.5772, "era": "2014", "azim": -24},
            {"year": "1876:", "caption": "Parc du Mont-Royal inauguré sur la montagne.", "lat": 45.5072, "lon": -73.5875, "era": "2014", "azim": 28},
            {"year": "1906:", "caption": "Chalet et belvédère Kondiaronk ouverts.", "lat": 45.5037, "lon": -73.5874, "era": "2019", "azim": -42},
            {"year": "1943:", "caption": "Gare Centrale mise en service au centre-ville.", "lat": 45.4997, "lon": -73.5668, "era": "2019", "azim": 32},
            {"year": "1962:", "caption": "Place Ville Marie transforme la silhouette urbaine.", "lat": 45.5017, "lon": -73.5687, "era": "2024", "azim": -18},
            {"year": "1967:", "caption": "Oratoire Saint-Joseph achevé sur le flanc ouest.", "lat": 45.4920, "lon": -73.6167, "era": "2024", "azim": 54},
            {"year": "2009:", "caption": "Quartier des spectacles inauguré à l'est.", "lat": 45.5082, "lon": -73.5669, "era": "2026", "azim": -30},
            {"year": "2023:", "caption": "REM arrive à la Gare Centrale.", "lat": 45.4992, "lon": -73.5655, "era": "2026", "azim": 22},
        ],
        "explore": [
            {"year": "1821:", "caption": "Université McGill fondée au pied du mont.", "lat": 45.5048, "lon": -73.5772, "era": "2014"},
            {"year": "1874:", "caption": "Parc La Fontaine aménagé sur le Plateau.", "lat": 45.5270, "lon": -73.5698, "era": "2014"},
            {"year": "1876:", "caption": "Parc du Mont-Royal inauguré sur la montagne.", "lat": 45.5072, "lon": -73.5875, "era": "2014"},
            {"year": "1906:", "caption": "Belvédère Kondiaronk surplombe le centre-ville.", "lat": 45.5037, "lon": -73.5874, "era": "2019"},
            {"year": "1930:", "caption": "Pont Jacques-Cartier relie la Rive-Sud.", "lat": 45.5210, "lon": -73.5419, "era": "2019"},
            {"year": "1933:", "caption": "Marché Atwater ouvre près du canal.", "lat": 45.4795, "lon": -73.5769, "era": "2019"},
            {"year": "1943:", "caption": "Pavillon Roger-Gaudry inauguré à l'UdeM.", "lat": 45.5028, "lon": -73.6152, "era": "2019"},
            {"year": "1943:", "caption": "Gare Centrale mise en service au centre-ville.", "lat": 45.4997, "lon": -73.5668, "era": "2019"},
            {"year": "1962:", "caption": "Place Ville Marie transforme la silhouette urbaine.", "lat": 45.5017, "lon": -73.5687, "era": "2024"},
            {"year": "1963:", "caption": "Place des Arts ouvre ses premières salles.", "lat": 45.5082, "lon": -73.5669, "era": "2024"},
            {"year": "1967:", "caption": "Oratoire Saint-Joseph achevé sur le flanc ouest.", "lat": 45.4920, "lon": -73.6167, "era": "2024"},
            {"year": "2002:", "caption": "Canal de Lachine rouvert à la navigation.", "lat": 45.4835, "lon": -73.5660, "era": "2026"},
            {"year": "2009:", "caption": "Place des Festivals inaugurée au centre-ville.", "lat": 45.5076, "lon": -73.5687, "era": "2026"},
            {"year": "2023:", "caption": "REM arrive à la Gare Centrale.", "lat": 45.4992, "lon": -73.5655, "era": "2026"},
        ],
    },
    {
        "id": "vieux-montreal-expo67",
        "title": "Vieux-Montréal & Îles",
        "lat": 45.5020,
        "lon": -73.5430,
        "halfKm": 2.5,
        "demZoom": 13,
        "mapZoom": 14,
        "events": [
            {"year": "1829:", "caption": "Basilique Notre-Dame achevée dans le Vieux-Montréal.", "lat": 45.5045, "lon": -73.5561, "era": "2014", "azim": -26},
            {"year": "1860:", "caption": "Pont Victoria traverse le fleuve Saint-Laurent.", "lat": 45.4912, "lon": -73.5320, "era": "2014", "azim": 34},
            {"year": "1922:", "caption": "Tour de l'Horloge inaugurée au Vieux-Port.", "lat": 45.5122, "lon": -73.5458, "era": "2019", "azim": -38},
            {"year": "1930:", "caption": "Pont Jacques-Cartier enjambe l'île Sainte-Hélène.", "lat": 45.5205, "lon": -73.5415, "era": "2019", "azim": 45},
            {"year": "1967:", "caption": "Habitat 67 bâti sur la cité du Havre.", "lat": 45.5000, "lon": -73.5438, "era": "2024", "azim": -20},
            {"year": "1967:", "caption": "Biosphère érigée pour Expo 67.", "lat": 45.5141, "lon": -73.5312, "era": "2024", "azim": 28},
            {"year": "1978:", "caption": "Circuit Gilles-Villeneuve créé sur l'île Notre-Dame.", "lat": 45.5001, "lon": -73.5228, "era": "2026", "azim": -44},
            {"year": "2019:", "caption": "Nouvelle Esplanade ouverte au parc Jean-Drapeau.", "lat": 45.5128, "lon": -73.5336, "era": "2026", "azim": 18},
        ],
        "explore": [
            {"year": "1829:", "caption": "Basilique Notre-Dame achevée place d'Armes.", "lat": 45.5045, "lon": -73.5561, "era": "2014"},
            {"year": "1847:", "caption": "Marché Bonsecours ouvert face au port.", "lat": 45.5091, "lon": -73.5514, "era": "2014"},
            {"year": "1860:", "caption": "Pont Victoria traverse le fleuve Saint-Laurent.", "lat": 45.4912, "lon": -73.5320, "era": "2014"},
            {"year": "1878:", "caption": "Hôtel de ville érigé rue Notre-Dame.", "lat": 45.5088, "lon": -73.5539, "era": "2014"},
            {"year": "1906:", "caption": "Silo n° 5 domine le bassin Windmill.", "lat": 45.4981, "lon": -73.5513, "era": "2019"},
            {"year": "1922:", "caption": "Tour de l'Horloge inaugurée au Vieux-Port.", "lat": 45.5122, "lon": -73.5458, "era": "2019"},
            {"year": "1930:", "caption": "Pont Jacques-Cartier enjambe l'île Sainte-Hélène.", "lat": 45.5205, "lon": -73.5415, "era": "2019"},
            {"year": "1967:", "caption": "Habitat 67 bâti sur la cité du Havre.", "lat": 45.5000, "lon": -73.5438, "era": "2024"},
            {"year": "1967:", "caption": "Biosphère érigée sur l'île Sainte-Hélène.", "lat": 45.5141, "lon": -73.5312, "era": "2024"},
            {"year": "1967:", "caption": "Île Notre-Dame aménagée pour Expo 67.", "lat": 45.5035, "lon": -73.5258, "era": "2024"},
            {"year": "1978:", "caption": "Circuit Gilles-Villeneuve créé pour la F1.", "lat": 45.5001, "lon": -73.5228, "era": "2026"},
            {"year": "1992:", "caption": "Musée Pointe-à-Callière inauguré sur le berceau.", "lat": 45.5028, "lon": -73.5542, "era": "2026"},
            {"year": "2019:", "caption": "Esplanade du parc Jean-Drapeau rénovée.", "lat": 45.5128, "lon": -73.5336, "era": "2026"},
        ],
    },
    {
        "id": "mont-saint-hilaire",
        "title": "Mont Saint-Hilaire",
        "lat": 45.5520,
        "lon": -73.1530,
        "halfKm": 5.0,
        "demZoom": 12,
        "mapZoom": 13,
        "events": [
            {"year": "1837:", "caption": "Église de Saint-Hilaire bâtie près du Richelieu.", "lat": 45.5625, "lon": -73.2008, "era": "2014", "azim": -32},
            {"year": "1860:", "caption": "Manoir Rouville-Campbell élevé sur la rive.", "lat": 45.5594, "lon": -73.1991, "era": "2014", "azim": 24},
            {"year": "1958:", "caption": "Université McGill fonde la réserve Gault.", "lat": 45.5416, "lon": -73.1620, "era": "2019", "azim": -22},
            {"year": "1978:", "caption": "Mont Saint-Hilaire reconnu réserve de biosphère.", "lat": 45.5535, "lon": -73.1520, "era": "2024", "azim": 36},
            {"year": "414 m:", "caption": "Sommet Pain de Sucre domine la plaine.", "lat": 45.5554, "lon": -73.1592, "era": "2026", "azim": -40},
            {"year": "Lac:", "caption": "Lac Hertel occupe le cœur du massif.", "lat": 45.5432, "lon": -73.1516, "era": "2026", "azim": 18},
        ],
        "explore": [
            {"year": "1837:", "caption": "Église de Saint-Hilaire bâtie près du Richelieu.", "lat": 45.5625, "lon": -73.2008, "era": "2014"},
            {"year": "1860:", "caption": "Manoir Rouville-Campbell élevé sur la rive.", "lat": 45.5594, "lon": -73.1991, "era": "2014"},
            {"year": "1958:", "caption": "Réserve naturelle Gault protégée par McGill.", "lat": 45.5416, "lon": -73.1620, "era": "2019"},
            {"year": "1978:", "caption": "Première réserve de biosphère UNESCO au Canada.", "lat": 45.5535, "lon": -73.1520, "era": "2024"},
            {"year": "414 m:", "caption": "Sommet Pain de Sucre domine le Richelieu.", "lat": 45.5554, "lon": -73.1592, "era": "2026"},
            {"year": "Lac:", "caption": "Lac Hertel niché au centre du massif.", "lat": 45.5432, "lon": -73.1516, "era": "2026"},
            {"year": "Rive:", "caption": "Rivière Richelieu longe Beloeil à l'ouest.", "lat": 45.5680, "lon": -73.2015, "era": "2026"},
            {"year": "Nord:", "caption": "Sommet Dieppe ouvre sur la vallée.", "lat": 45.5635, "lon": -73.1570, "era": "2026"},
            {"year": "Sud:", "caption": "Vergers de pommes bordent les pentes sud.", "lat": 45.5290, "lon": -73.1610, "era": "2026"},
        ],
    },
    {
        "id": "mont-bruno",
        "title": "Mont Saint-Bruno",
        "lat": 45.5510,
        "lon": -73.3260,
        "halfKm": 5.0,
        "demZoom": 12,
        "mapZoom": 13,
        "events": [
            {"year": "1761:", "caption": "Vieux Moulin érigé au bord du lac.", "lat": 45.5482, "lon": -73.3282, "era": "2014", "azim": -28},
            {"year": "1965:", "caption": "Station de ski ouvre sur le versant nord.", "lat": 45.5625, "lon": -73.3185, "era": "2019", "azim": 34},
            {"year": "1985:", "caption": "Parc national du Mont-Saint-Bruno créé.", "lat": 45.5535, "lon": -73.3210, "era": "2024", "azim": -20},
            {"year": "Lac:", "caption": "Lac Seigneurial s'étend au cœur des bois.", "lat": 45.5468, "lon": -73.3245, "era": "2024", "azim": 22},
            {"year": "218 m:", "caption": "Sommet de la colline domine la Rive-Sud.", "lat": 45.5590, "lon": -73.3240, "era": "2026", "azim": -36},
            {"year": "Sud:", "caption": "Lac du Village borde Saint-Bruno.", "lat": 45.5280, "lon": -73.3470, "era": "2026", "azim": 18},
        ],
        "explore": [
            {"year": "1761:", "caption": "Vieux Moulin bâti près du lac du Moulin.", "lat": 45.5482, "lon": -73.3282, "era": "2014"},
            {"year": "1965:", "caption": "Station de ski aménagée sur la colline.", "lat": 45.5625, "lon": -73.3185, "era": "2019"},
            {"year": "1985:", "caption": "Parc national du Mont-Saint-Bruno inauguré.", "lat": 45.5535, "lon": -73.3210, "era": "2024"},
            {"year": "Lac:", "caption": "Lac Seigneurial au centre de la forêt.", "lat": 45.5468, "lon": -73.3245, "era": "2024"},
            {"year": "Est:", "caption": "Lac des Atocas préserve un milieu humide.", "lat": 45.5495, "lon": -73.3075, "era": "2026"},
            {"year": "Nord:", "caption": "Lac des Bouleaux borde le sentier principal.", "lat": 45.5608, "lon": -73.3340, "era": "2026"},
            {"year": "Sud:", "caption": "Lac du Village structure le centre urbain.", "lat": 45.5280, "lon": -73.3470, "era": "2026"},
        ],
    },
    {
        "id": "oka-lac-deux-montagnes",
        "title": "Oka & Deux-Montagnes",
        "lat": 45.4750,
        "lon": -74.0600,
        "halfKm": 7.5,
        "demZoom": 12,
        "mapZoom": 12,
        "events": [
            {"year": "1742:", "caption": "Calvaire d'Oka dressé sur la colline.", "lat": 45.4775, "lon": -74.0908, "era": "2014", "azim": -30},
            {"year": "1881:", "caption": "Abbaye d'Oka fondée sur les coteaux.", "lat": 45.4832, "lon": -74.0410, "era": "2014", "azim": 28},
            {"year": "1990:", "caption": "Parc national d'Oka protège la Grande Baie.", "lat": 45.4685, "lon": -74.0185, "era": "2019", "azim": -22},
            {"year": "Bac:", "caption": "Traversier Oka–Hudson relie les deux rives.", "lat": 45.4615, "lon": -74.0965, "era": "2024", "azim": 36},
            {"year": "Plage:", "caption": "Plage d'Oka longe le lac des Deux Montagnes.", "lat": 45.4648, "lon": -74.0320, "era": "2026", "azim": -18},
            {"year": "Rive:", "caption": "Pointe-aux-Anglais s'avance vers l'île Bizard.", "lat": 45.4885, "lon": -73.9800, "era": "2026", "azim": 24},
        ],
        "explore": [
            {"year": "1742:", "caption": "Calvaire d'Oka domine le lac.", "lat": 45.4775, "lon": -74.0908, "era": "2014"},
            {"year": "1881:", "caption": "Abbaye d'Oka établie près des vergers.", "lat": 45.4832, "lon": -74.0410, "era": "2014"},
            {"year": "1990:", "caption": "Parc national d'Oka protège les marais.", "lat": 45.4685, "lon": -74.0185, "era": "2019"},
            {"year": "Bac:", "caption": "Traversier Oka–Hudson traverse le lac.", "lat": 45.4615, "lon": -74.0965, "era": "2024"},
            {"year": "Plage:", "caption": "Plage d'Oka borde la baie sablonneuse.", "lat": 45.4648, "lon": -74.0320, "era": "2026"},
            {"year": "Est:", "caption": "Grande Baie abrite passerelles et marais.", "lat": 45.4720, "lon": -73.9980, "era": "2026"},
            {"year": "Ouest:", "caption": "Village d'Oka ouvert sur la rivière.", "lat": 45.4622, "lon": -74.0880, "era": "2026"},
        ],
    },
    {
        "id": "riviere-des-prairies-laval",
        "title": "Rivière des Prairies & Laval",
        "lat": 45.5750,
        "lon": -73.6550,
        "halfKm": 5.0,
        "demZoom": 12,
        "mapZoom": 13,
        "events": [
            {"year": "1752:", "caption": "Église de la Visitation élevée au Sault-au-Récollet.", "lat": 45.5721, "lon": -73.6584, "era": "2014", "azim": -26},
            {"year": "1929:", "caption": "Centrale de la Rivière-des-Prairies mise en service.", "lat": 45.5861, "lon": -73.6562, "era": "2014", "azim": 32},
            {"year": "1930:", "caption": "Pont Viau franchit la rivière vers Laval.", "lat": 45.5579, "lon": -73.6797, "era": "2019", "azim": -30},
            {"year": "1969:", "caption": "Pont Papineau-Leblanc ouvre l'autoroute 19.", "lat": 45.5762, "lon": -73.6660, "era": "2024", "azim": 24},
            {"year": "1969:", "caption": "Centre de la nature aménagé à Laval.", "lat": 45.5960, "lon": -73.6530, "era": "2024", "azim": -20},
            {"year": "1983:", "caption": "Parc-nature de l'Île-de-la-Visitation inauguré.", "lat": 45.5815, "lon": -73.6585, "era": "2026", "azim": 28},
        ],
        "explore": [
            {"year": "1752:", "caption": "Église de la Visitation au Sault-au-Récollet.", "lat": 45.5721, "lon": -73.6584, "era": "2014"},
            {"year": "1929:", "caption": "Centrale hydroélectrique construite sur les rapides.", "lat": 45.5861, "lon": -73.6562, "era": "2014"},
            {"year": "1930:", "caption": "Pont Viau relie Ahuntsic et Laval.", "lat": 45.5579, "lon": -73.6797, "era": "2019"},
            {"year": "1969:", "caption": "Pont Papineau-Leblanc enjambe la rivière.", "lat": 45.5762, "lon": -73.6660, "era": "2024"},
            {"year": "1969:", "caption": "Centre de la nature ouvre à Laval.", "lat": 45.5960, "lon": -73.6530, "era": "2024"},
            {"year": "1983:", "caption": "Île-de-la-Visitation protégée en parc-nature.", "lat": 45.5815, "lon": -73.6585, "era": "2026"},
            {"year": "Parc:", "caption": "Parc Ahuntsic anime la rive sud.", "lat": 45.5565, "lon": -73.6675, "era": "2026"},
        ],
    },
    {
        "id": "rive-sud-montreal",
        "title": "Rive-Sud (Longueuil & Brossard)",
        "lat": 45.4950,
        "lon": -73.4950,
        "halfKm": 7.5,
        "demZoom": 12,
        "mapZoom": 12,
        "events": [
            {"year": "1860:", "caption": "Pont Victoria relie Saint-Lambert à Montréal.", "lat": 45.4912, "lon": -73.5320, "era": "2014", "azim": -30},
            {"year": "1930:", "caption": "Pont Jacques-Cartier débouche sur Longueuil.", "lat": 45.5245, "lon": -73.5245, "era": "2014", "azim": 28},
            {"year": "1959:", "caption": "Voie maritime du Saint-Laurent inaugurée.", "lat": 45.4890, "lon": -73.5165, "era": "2019", "azim": -24},
            {"year": "1970:", "caption": "Parc régional Michel-Chartrand ouvert à Longueuil.", "lat": 45.5260, "lon": -73.4650, "era": "2019", "azim": 32},
            {"year": "2019:", "caption": "Pont Samuel-De Champlain ouvre entre Brossard et l'île.", "lat": 45.4692, "lon": -73.5235, "era": "2024", "azim": -20},
            {"year": "2023:", "caption": "REM mis en service depuis Brossard.", "lat": 45.4472, "lon": -73.4420, "era": "2026", "azim": 24},
        ],
        "explore": [
            {"year": "1860:", "caption": "Pont Victoria traverse le fleuve Saint-Laurent.", "lat": 45.4912, "lon": -73.5320, "era": "2014"},
            {"year": "1887:", "caption": "Cocathédrale Saint-Antoine-de-Padoue inaugurée.", "lat": 45.5390, "lon": -73.5125, "era": "2014"},
            {"year": "1930:", "caption": "Pont Jacques-Cartier relie Longueuil et Montréal.", "lat": 45.5245, "lon": -73.5245, "era": "2014"},
            {"year": "1959:", "caption": "Écluse de Saint-Lambert sur la Voie maritime.", "lat": 45.4985, "lon": -73.5190, "era": "2019"},
            {"year": "1967:", "caption": "Station de métro Longueuil ouverte.", "lat": 45.5250, "lon": -73.5218, "era": "2019"},
            {"year": "1970:", "caption": "Parc Michel-Chartrand protège les boisés.", "lat": 45.5260, "lon": -73.4650, "era": "2019"},
            {"year": "2006:", "caption": "Quartier DIX30 développé à Brossard.", "lat": 45.4495, "lon": -73.4425, "era": "2024"},
            {"year": "2019:", "caption": "Pont Samuel-De Champlain inauguré sur le fleuve.", "lat": 45.4692, "lon": -73.5235, "era": "2024"},
            {"year": "2023:", "caption": "Station terminus Brossard du REM ouverte.", "lat": 45.4472, "lon": -73.4420, "era": "2026"},
        ],
    },
    {
        "id": "lachute-argenteuil",
        "title": "Lachute & Rivière du Nord",
        "lat": 45.6550,
        "lon": -74.3450,
        "halfKm": 7.5,
        "demZoom": 12,
        "mapZoom": 12,
        "events": [
            {"year": "1804:", "caption": "Première meunerie bâtie sur la chute.", "lat": 45.6562, "lon": -74.3358, "era": "2014", "azim": -28},
            {"year": "1876:", "caption": "Chemin de fer traverse la rivière du Nord.", "lat": 45.6525, "lon": -74.3340, "era": "2014", "azim": 32},
            {"year": "Nord:", "caption": "Brownsburg-Chatham au pied des Laurentides.", "lat": 45.6765, "lon": -74.4150, "era": "2019", "azim": -22},
            {"year": "Parc:", "caption": "Parc Barron longe la rivière du Nord.", "lat": 45.6550, "lon": -74.3265, "era": "2019", "azim": 26},
            {"year": "Est:", "caption": "Rivière du Nord serpente vers Mirabel.", "lat": 45.6470, "lon": -74.2900, "era": "2024", "azim": -34},
            {"year": "Sud:", "caption": "Plaine agricole vers Saint-André-d'Argenteuil.", "lat": 45.6120, "lon": -74.3420, "era": "2026", "azim": 20},
        ],
        "explore": [
            {"year": "1804:", "caption": "Première meunerie exploitant la chute à Lachute.", "lat": 45.6562, "lon": -74.3358, "era": "2014"},
            {"year": "1876:", "caption": "Voie ferrée relie Lachute à Montréal.", "lat": 45.6525, "lon": -74.3340, "era": "2014"},
            {"year": "Nord:", "caption": "Brownsburg-Chatham adossé aux Laurentides.", "lat": 45.6765, "lon": -74.4150, "era": "2019"},
            {"year": "Parc:", "caption": "Parc Barron borde la rivière du Nord.", "lat": 45.6550, "lon": -74.3265, "era": "2019"},
            {"year": "Coteau:", "caption": "Contreforts laurentiens s'élèvent au nord.", "lat": 45.6980, "lon": -74.3550, "era": "2024"},
            {"year": "Ouest:", "caption": "Ruisseau de l'Ouest traverse Chatham.", "lat": 45.6520, "lon": -74.4120, "era": "2024"},
            {"year": "Sud:", "caption": "Vallée agricole vers Saint-André-d'Argenteuil.", "lat": 45.6120, "lon": -74.3420, "era": "2026"},
        ],
    },
    {
        "id": "grenville-long-sault",
        "title": "Grenville & Long-Sault",
        "lat": 45.6300,
        "lon": -74.6050,
        "halfKm": 7.5,
        "demZoom": 12,
        "mapZoom": 12,
        "events": [
            {"year": "1833:", "caption": "Canal de Grenville contourne les rapides du Long-Sault.", "lat": 45.6295, "lon": -74.6030, "era": "2014", "azim": -30},
            {"year": "1929:", "caption": "Canal reconnu événement historique national.", "lat": 45.6285, "lon": -74.5960, "era": "2014", "azim": 24},
            {"year": "1931:", "caption": "Ancien pont Perley relie Grenville à Hawkesbury.", "lat": 45.6248, "lon": -74.6048, "era": "2019", "azim": -24},
            {"year": "1999:", "caption": "Pont du Long-Sault inauguré sur les Outaouais.", "lat": 45.6215, "lon": -74.6055, "era": "2019", "azim": 32},
            {"year": "Nord:", "caption": "Escarpement des Laurentides domine Grenville.", "lat": 45.6620, "lon": -74.6220, "era": "2024", "azim": -18},
            {"year": "2024:", "caption": "Canal de Grenville réhabilité et rouvert.", "lat": 45.6308, "lon": -74.6075, "era": "2026", "azim": 22},
        ],
        "explore": [
            {"year": "1833:", "caption": "Canal de Grenville achevé par le génie royal.", "lat": 45.6295, "lon": -74.6030, "era": "2014"},
            {"year": "1929:", "caption": "Reconnaissance historique du canal de Grenville.", "lat": 45.6285, "lon": -74.5960, "era": "2014"},
            {"year": "1999:", "caption": "Pont du Long-Sault relie Québec et Ontario.", "lat": 45.6215, "lon": -74.6055, "era": "2019"},
            {"year": "Rive:", "caption": "Hawkesbury s'étend sur la rive ontarienne.", "lat": 45.6095, "lon": -74.6140, "era": "2019"},
            {"year": "Île:", "caption": "Île du Chenail face aux anciens rapides.", "lat": 45.6168, "lon": -74.6145, "era": "2024"},
            {"year": "Nord:", "caption": "Contreforts laurentiens au nord de Grenville.", "lat": 45.6620, "lon": -74.6220, "era": "2024"},
            {"year": "2024:", "caption": "Canal de Grenville mis en valeur au village.", "lat": 45.6308, "lon": -74.6075, "era": "2026"},
        ],
    },
]

# Real keyless map layers (EPSG:3857)
MAP_LAYERS = [
    {
        "file": "wayback_2014.webp",
        "era": "2014",
        "url": "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/10/{z}/{y}/{x}",
        "ext": "jpg",
    },
    {
        "file": "wayback_2019.webp",
        "era": "2019",
        "url": "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/30442/{z}/{y}/{x}",
        "ext": "jpg",
    },
    {
        "file": "opentopo_2024.webp",
        "era": "2024",
        "url": "https://a.tile.opentopomap.org/{z}/{x}/{y}.png",
        "ext": "png",
    },
    {
        "file": "esri_modern_topo.webp",
        "era": "2026",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        "ext": "jpg",
    },
]


def latlon_to_3857(lat: float, lon: float):
    mx = lon * ORIGIN_SHIFT / 180.0
    my = math.log(math.tan((90.0 + lat) * math.pi / 360.0)) / (math.pi / 180.0)
    my = my * ORIGIN_SHIFT / 180.0
    return mx, my


def latlon_to_tile_px(lat: float, lon: float, z: int):
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(lat)
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    tx = int(math.floor(x))
    ty = int(math.floor(y))
    px = (x - tx) * 256.0
    py = (y - ty) * 256.0
    return tx, ty, px, py


def download_tile(url: str, cache_path: Path):
    if cache_path.exists() and cache_path.stat().st_size > 200:
        return cache_path
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
                if len(data) > 200:
                    cache_path.write_bytes(data)
                    return cache_path
        except Exception as e:
            if attempt == 1:
                raise RuntimeError(f"Failed to download {url}: {e}")
    raise RuntimeError(f"Empty tile: {url}")


def decode_png_rgb(path: Path):
    """Minimal pure-stdlib PNG decoder for 8-bit RGB/RGBA/Grayscale Terrarium PNG tiles."""
    raw = path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Not a PNG: {path}")
    pos = 8
    idat = bytearray()
    width = height = bit_depth = color_type = 0
    while pos < len(raw):
        length = struct.unpack(">I", raw[pos:pos + 4])[0]
        ctype = raw[pos + 4:pos + 8]
        chunk = raw[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, _ = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if bit_depth != 8:
        raise ValueError(f"Unsupported bit depth {bit_depth}")
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    data = zlib.decompress(bytes(idat))
    stride = width * bpp
    out = bytearray(height * stride)
    p = 0
    for y in range(height):
        filt = data[p]
        p += 1
        row = bytearray(data[p:p + stride])
        p += stride
        prev_off = (y - 1) * stride
        cur_off = y * stride
        if filt == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif filt == 2 and y > 0:
            for i in range(stride):
                row[i] = (row[i] + out[prev_off + i]) & 0xFF
        elif filt == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = out[prev_off + i] if y > 0 else 0
                row[i] = (row[i] + ((a + b) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = out[prev_off + i] if y > 0 else 0
                c = out[prev_off + i - bpp] if (y > 0 and i >= bpp) else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        out[cur_off:cur_off + stride] = row
    return width, height, bpp, out


def write_gray_png(path: Path, width: int, height: int, pixels: bytes):
    """Write an 8-bit grayscale PNG using stdlib zlib + struct."""
    def chunk(ctype: bytes, data: bytes):
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * width:(y + 1) * width])
    idat = zlib.compress(bytes(raw), 9)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    path.write_bytes(png)


def compute_preview_dem_and_max_elev(assets_dir: Path, meta: dict):
    """Compute exact 64x64 normalized preview_dem.png and canonical maxElev matching explorer.html."""
    w, h = 768, 768
    canvas = bytearray(w * h * 3)
    for dy in range(3):
        for dx in range(3):
            tw, th, bpp, data = decode_png_rgb(assets_dir / f"terrarium_{dx}_{dy}.png")
            for y in range(256):
                src_off = y * tw * bpp
                dst_off = ((dy * 256 + y) * w + dx * 256) * 3
                for x in range(256):
                    s = src_off + x * bpp
                    d = dst_off + x * 3
                    canvas[d] = data[s]
                    canvas[d + 1] = data[s + 1]
                    canvas[d + 2] = data[s + 2]

    half_km = meta["halfKm"]
    pin_px = meta["pinPx"]
    pin_py = meta["pinPy"]
    m_per_px = meta["mPerPx"]
    grid = 64
    dem = []
    dem_min = 1e9
    dem_max = -1e9
    for j in range(grid):
        z_km = ((j / (grid - 1)) * 2.0 - 1.0) * half_km
        py = max(0, min(767, round(pin_py + (z_km * 1000.0) / m_per_px)))
        row = []
        for i in range(grid):
            x_km = ((i / (grid - 1)) * 2.0 - 1.0) * half_km
            px = max(0, min(767, round(pin_px + (x_km * 1000.0) / m_per_px)))
            idx = (py * w + px) * 3
            e = max(0.0, (canvas[idx] * 256.0 + canvas[idx + 1] + canvas[idx + 2] / 256.0) - 32768.0)
            row.append(e)
            if e < dem_min:
                dem_min = e
            if e > dem_max:
                dem_max = e
        dem.append(row)

    # 2 gentle smoothing passes
    for _ in range(2):
        sm = [list(r) for r in dem]
        for j in range(1, grid - 1):
            for i in range(1, grid - 1):
                sm[j][i] = (dem[j][i] * 4 + dem[j - 1][i] + dem[j + 1][i] + dem[j][i - 1] + dem[j][i + 1]) / 8.0
        dem = sm

    span_m = max(1.0, dem_max - dem_min)
    h_cap = SLAB_SIZE * 0.135
    max_elev = h_cap * math.tanh(((span_m / (half_km * 2000.0)) * SLAB_SIZE * 5.0) / h_cap)
    pixels = bytearray(grid * grid)
    for j in range(grid):
        for i in range(grid):
            t = max(0.0, min(1.0, (dem[j][i] - dem_min) / span_m))
            pixels[j * grid + i] = int(round((t ** 0.90) * 255.0))
    write_gray_png(assets_dir / "preview_dem.png", grid, grid, bytes(pixels))
    return round(max_elev, 4), round(dem_min, 1), round(dem_max, 1)


def stitch_map_layer(layer_def: dict, place: dict, out_path: Path, bbox3857: list):
    """Download all tiles covering bbox3857 at mapZoom, stitch with ffmpeg, crop to exact bbox, output 2048x2048 webp."""
    z = place["mapZoom"]
    minx, miny, maxx, maxy = bbox3857
    # World meters per tile at zoom z
    world_m = 2.0 * ORIGIN_SHIFT
    tile_m = world_m / (2 ** z)
    n = 2 ** z

    def mx_to_tx(mx):
        return (mx + ORIGIN_SHIFT) / tile_m

    def my_to_ty(my):
        return (ORIGIN_SHIFT - my) / tile_m

    fx0, fx1 = mx_to_tx(minx), mx_to_tx(maxx)
    fy0, fy1 = my_to_ty(maxy), my_to_ty(miny)  # north is smaller ty

    tx0 = max(0, int(math.floor(fx0)))
    tx1 = min(n - 1, int(math.floor(fx1)))
    ty0 = max(0, int(math.floor(fy0)))
    ty1 = min(n - 1, int(math.floor(fy1)))

    cols = tx1 - tx0 + 1
    rows = ty1 - ty0 + 1

    inputs = []
    layout = []
    layer_key = layer_def["era"]
    for ry, ty in enumerate(range(ty0, ty1 + 1)):
        for rx, tx in enumerate(range(tx0, tx1 + 1)):
            url = layer_def["url"].format(z=z, x=tx, y=ty)
            cpath = CACHE_DIR / f"{layer_key}" / f"{z}_{tx}_{ty}.{layer_def['ext']}"
            download_tile(url, cpath)
            inputs.extend(["-i", str(cpath)])
            layout.append(f"{rx * 256}_{ry * 256}")

    # Crop box in stitched pixel space
    crop_x = max(0, int(round((fx0 - tx0) * 256.0)))
    crop_y = max(0, int(round((fy0 - ty0) * 256.0)))
    crop_w = max(16, int(round((fx1 - fx0) * 256.0)))
    crop_h = max(16, int(round((fy1 - fy0) * 256.0)))

    total_w, total_h = cols * 256, rows * 256
    if crop_x + crop_w > total_w:
        crop_w = total_w - crop_x
    if crop_y + crop_h > total_h:
        crop_h = total_h - crop_y

    n_inputs = cols * rows
    if n_inputs == 1:
        fc = f"[0:v]crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale=2048:2048:flags=lanczos[out]"
    else:
        in_labels = "".join(f"[{i}:v]" for i in range(n_inputs))
        layout_str = "|".join(layout)
        fc = (
            f"{in_labels}xstack=inputs={n_inputs}:layout={layout_str}[st];"
            f"[st]crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale=2048:2048:flags=lanczos[out]"
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *inputs,
        "-filter_complex", fc,
        "-map", "[out]",
        "-c:v", "libwebp", "-quality", "82", "-preset", "photo",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)


def make_preview_map(src_webp: Path, dst_webp: Path):
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src_webp),
        "-vf", "scale=512:512:flags=lanczos",
        "-c:v", "libwebp", "-quality", "80",
        str(dst_webp),
    ]
    subprocess.run(cmd, check=True)


def build_story(place: dict):
    """Build a smooth C∞ paper-terrain story.json with exact (xKm, zKm) pins."""
    cx, cy = latlon_to_3857(place["lat"], place["lon"])
    half_km = place["halfKm"]
    cos_lat = math.cos(math.radians(place["lat"]))

    def to_km(lat, lon):
        mx, my = latlon_to_3857(lat, lon)
        x_km = ((mx - cx) * cos_lat) / 1000.0
        z_km = -((my - cy) * cos_lat) / 1000.0
        # Clamp lightly inside slab edge
        lim = half_km * 0.90
        return round(max(-lim, min(lim, x_km)), 2), round(max(-lim, min(lim, z_km)), 2)

    events_in = place["events"]
    t_cursor = 8.5
    step_t = 10.6
    historical_events = []
    flight_path = [
        {"t": 0.0, "elevDeg": 89.4, "azimDeg": 0, "dist": 26.8, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": True},
        {"t": 2.8, "elevDeg": 52, "azimDeg": 0, "dist": 16.0, "lxKm": 0, "ly": 0.08, "lzKm": 0, "fov": 32.4, "hold": False},
    ]

    for idx, ev in enumerate(events_in):
        xk, zk = to_km(ev["lat"], ev["lon"])
        az = ev.get("azim", 24 if idx % 2 == 0 else -28)
        t_start = round(t_cursor, 2)
        t_end = round(t_cursor + 3.82, 2)
        historical_events.append({
            "year": ev["year"],
            "caption": ev["caption"],
            "xKm": xk,
            "zKm": zk,
            "panelYawDeg": az,
            "isAreaWide": False,
            "tStart": t_start,
            "tEnd": t_end,
            "highlightWords": [],
            "accentKind": 0,
        })
        if idx > 0 and idx % 2 == 0:
            flight_path.append({
                "t": round(t_cursor - 3.6, 2),
                "elevDeg": 76,
                "azimDeg": round(-az * 0.28, 1),
                "dist": 21.2,
                "lxKm": round(xk * 0.35, 2),
                "ly": 0.06,
                "lzKm": round(zk * 0.35, 2),
                "fov": 33.0,
                "hold": False,
            })
        elev_mid = 34 if idx % 2 == 0 else 44
        flight_path.append({
            "t": round(t_cursor - 1.4, 2),
            "elevDeg": elev_mid + 8,
            "azimDeg": az - 12,
            "dist": 14.4,
            "lxKm": round(xk * 0.85, 2),
            "ly": 0.12,
            "lzKm": round(zk * 0.85, 2),
            "fov": 32.2,
            "hold": False,
        })
        flight_path.append({
            "t": round(t_cursor + 1.9, 2),
            "elevDeg": elev_mid,
            "azimDeg": az,
            "dist": 12.6,
            "lxKm": xk,
            "ly": 0.14,
            "lzKm": zk,
            "fov": 32.0,
            "hold": False,
        })
        flight_path.append({
            "t": round(t_cursor + 4.9, 2),
            "elevDeg": elev_mid + 10,
            "azimDeg": az + 10,
            "dist": 14.6,
            "lxKm": round(xk * 0.78, 2),
            "ly": 0.10,
            "lzKm": round(zk * 0.78, 2),
            "fov": 32.4,
            "hold": False,
        })
        t_cursor += step_t

    live_start = round(t_cursor - 2.4, 1)
    duration = round(live_start + 6.6, 1)
    flight_path.extend([
        {"t": round(live_start + 0.1, 1), "elevDeg": 60, "azimDeg": 4, "dist": 22.0, "lxKm": 0, "ly": 0.04, "lzKm": 0, "fov": 33.0, "hold": False},
        {"t": round(duration - 2.9, 1), "elevDeg": 89.4, "azimDeg": 0, "dist": 28.0, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": False},
        {"t": duration, "elevDeg": 89.4, "azimDeg": 0, "dist": 28.8, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": True},
    ])

    explore_places = []
    for ep in place["explore"]:
        xk, zk = to_km(ep["lat"], ep["lon"])
        explore_places.append({
            "year": ep["year"],
            "caption": ep["caption"],
            "xKm": xk,
            "zKm": zk,
            "era": ep["era"],
        })

    # Spread crossfades cleanly across the flight
    t_span = max(20.0, live_start)
    historical_maps = [
        {"t": 0, "file": "layers/historical/wayback_2014.webp", "fadeDur": 0},
        {"t": round(t_span * 0.30, 1), "file": "layers/historical/wayback_2019.webp", "fadeDur": 1.8},
        {"t": round(t_span * 0.62, 1), "file": "layers/historical/opentopo_2024.webp", "fadeDur": 1.8},
        {"t": live_start, "file": "layers/historical/esri_modern_topo.webp", "fadeDur": 1.9},
    ]
    year_keys = [
        [0, 2014],
        [round(t_span * 0.30 + 1.8, 1), 2019],
        [round(t_span * 0.62 + 1.8, 1), 2024],
        [live_start, 2026],
        [duration, 2026],
    ]

    return {
        "title": place["title"],
        "lat": place["lat"],
        "lon": place["lon"],
        "halfKm": half_km,
        "duration": duration,
        "showPlaceSign": False,
        "captionStyle": "holo3d",
        "captionHardCutOut": False,
        "todayLabel": False,
        "liveOverlayStart": live_start,
        "fadeOutSec": 1.8,
        "timelineYears": [2014, 2019, 2024, 2026],
        "historicalMaps": historical_maps,
        "yearKeys": year_keys,
        "historicalEvents": historical_events,
        "explorePlaces": explore_places,
        "camShots": [],
        "flightPath": flight_path,
    }


def build_place(place: dict):
    pid = place["id"]
    print(f"\n=== Building {pid} ({place['title']}) ===", flush=True)
    pdir = PLACES_DIR / pid
    assets = pdir / "assets"
    hist_dir = assets / "layers" / "historical"
    hist_dir.mkdir(parents=True, exist_ok=True)

    lat, lon = place["lat"], place["lon"]
    half_km = place["halfKm"]
    z = place["demZoom"]
    tx, ty, px, py = latlon_to_tile_px(lat, lon, z)

    # Meters per pixel at this latitude and zoom
    m_per_px = (2.0 * math.pi * EARTH_R * math.cos(math.radians(lat))) / (256.0 * (2 ** z))
    # Web Mercator bbox3857 covering the exact square ground footprint [-halfKm, +halfKm]
    cx, cy = latlon_to_3857(lat, lon)
    half_3857 = (half_km * 1000.0) / math.cos(math.radians(lat))
    bbox3857 = [cx - half_3857, cy - half_3857, cx + half_3857, cy + half_3857]

    meta = {
        "lat": lat,
        "lon": lon,
        "halfKm": half_km,
        "zoom": z,
        "tx": 0,
        "ty": 0,
        "pinPx": round(256.0 + px, 2),
        "pinPy": round(256.0 + py, 2),
        "mPerPx": m_per_px,
        "bbox3857": bbox3857,
    }
    (assets / "meta.json").write_text(json.dumps(meta, indent=2))

    # 1. Fetch 3x3 AWS Terrarium DEM tiles
    print(f"  Fetching 3x3 Terrarium DEM tiles (z={z})...", flush=True)
    for dy in range(3):
        for dx in range(3):
            ttx = tx + dx - 1
            tty = ty + dy - 1
            url = f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{ttx}/{tty}.png"
            cpath = CACHE_DIR / "terrarium" / f"{z}_{ttx}_{tty}.png"
            download_tile(url, cpath)
            (assets / f"terrarium_{dx}_{dy}.png").write_bytes(cpath.read_bytes())

    max_elev, dem_min, dem_max = compute_preview_dem_and_max_elev(assets, meta)
    print(f"  DEM range: {dem_min}m .. {dem_max}m  (maxElev={max_elev})", flush=True)

    # 2. Fetch & stitch 2048x2048 map layers
    for layer in MAP_LAYERS:
        out_webp = hist_dir / layer["file"]
        print(f"  Stitching {layer['file']} (z={place['mapZoom']})...", flush=True)
        stitch_map_layer(layer, place, out_webp, bbox3857)

    # 3. Preview map (crisp topographic map looks amazing on the dove-grey museum floor!)
    make_preview_map(hist_dir / "esri_modern_topo.webp", assets / "preview_map.webp")

    # 4. Write story.json
    story = build_story(place)
    (pdir / "story.json").write_text(json.dumps(story, indent=2, ensure_ascii=False))

    return {
        "id": pid,
        "title": place["title"],
        "halfKm": half_km,
        "lat": lat,
        "lon": lon,
        "maxElev": max_elev,
        "hasPreview": True,
    }


def main():
    only = sys.argv[1:] if len(sys.argv) > 1 else None
    selected = [p for p in PLACES if not only or p["id"] in only]
    built = {}
    for p in selected:
        entry = build_place(p)
        built[entry["id"]] = entry

    places_path = ROOT / "places.json"
    existing = {}
    if only and places_path.exists():
        old = json.loads(places_path.read_text())
        for item in old.get("places", []):
            existing[item["id"]] = item
    existing.update(built)
    # Preserve canonical order from PLACES
    entries = [existing[p["id"]] for p in PLACES if p["id"] in existing]

    places_json = {
        "defaultId": "centre-ville-mont-royal",
        "places": entries,
    }
    places_path.write_text(json.dumps(places_json, indent=2, ensure_ascii=False))
    print(f"\nDone! Total {len(entries)} places registered in {places_path}", flush=True)


if __name__ == "__main__":
    main()
