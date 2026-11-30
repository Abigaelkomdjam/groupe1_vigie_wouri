"""Point d'entrée : « python -m vigie » lance toute la Vigie (mission 6)."""
import argparse
import sys

from vigie.pipeline import ETAPES, configurer_journal, executer

noms = [nom for nom, _, _ in ETAPES]
options = argparse.ArgumentParser(prog="python -m vigie",
                                  description="Vigie Wouri : toutes les étapes en une commande")
options.add_argument("--sans", nargs="+", choices=noms, default=[],
                     help="étapes à ne pas lancer")
options.add_argument("--seulement", nargs="+", choices=noms, default=[],
                     help="ne lancer que ces étapes")
arguments = options.parse_args()

configurer_journal()
execution = executer(sans=arguments.sans, seulement=arguments.seulement)

from contextlib import closing  # noqa: E402
from vigie.database import get_connection  # noqa: E402

with closing(get_connection()) as conn:
    etapes = conn.execute("SELECT nom, statut, duree_s, erreur FROM etapes WHERE execution=?",
                          (execution,)).fetchall()
    rapport = conn.execute("SELECT rapport FROM executions WHERE id=?", (execution,)).fetchone()[0]

print(f"\nExécution n°{execution}")
for nom, statut, duree, erreur in etapes:
    print(f"  {'OK ' if statut == 'reussie' else 'ÉCHEC'}  {nom:16} {duree:7.1f} s"
          + (f"  ({erreur[:100]})" if erreur else ""))
if rapport:
    print(f"\nRapport : {rapport}")
sys.exit(0 if all(s == "reussie" for _, s, _, _ in etapes) else 1)
