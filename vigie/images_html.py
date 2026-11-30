"""Lecture des tailles proposees pour une image HTML.

Partage par la mission 2 (Scrapy, srcset present dans le HTML) et la mission 3
(Playwright, srcset pose par JavaScript sur les photos de la galerie).
"""


def tailles_proposees(srcset, src=None) -> dict:
    """Toutes les tailles d'une image : {url: largeur}.

    srcset vaut par exemple "a-400.jpg 400w, a-800.jpg 800w". Le src est
    ajoute s'il ne figure pas deja dans la liste, avec une largeur inconnue.
    """
    resultat = {}
    for morceau in (srcset or "").split(","):
        parties = morceau.split()
        if not parties:
            continue
        largeur = None
        if len(parties) > 1 and parties[1].endswith("w"):
            try:
                largeur = int(parties[1][:-1])
            except ValueError:
                largeur = None
        resultat[parties[0]] = largeur

    if src and src not in resultat:
        resultat[src] = None
    return resultat
