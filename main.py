"""Point d'entrée de la Vigie : lance toutes les étapes en une seule commande (mission 6).

    python main.py                      toutes les étapes
    python main.py --sans commons       toutes sauf Commons
    python main.py --seulement rapport  une seule étape

Équivalent à « python -m vigie » (voir vigie/__main__.py et vigie/pipeline.py).
"""
import runpy

if __name__ == "__main__":
    runpy.run_module("vigie", run_name="__main__")
