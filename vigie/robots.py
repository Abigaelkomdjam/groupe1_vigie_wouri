"""Point 2 de la mission 1 : lecture du fichier robots.txt.

Implementation volontairement minimale mais conforme a la norme RFC 9309 :
 - les lignes sont regroupees par bloc User-agent ;
 - le bloc le plus specifique l'emporte sur le bloc "*" ;
 - Allow et Disallow sont departages par la regle la plus longue ;
 - Crawl-delay est conserve pour espacer les requetes.
"""
from urllib.parse import unquote, urlparse


class RobotsTxt:
    def __init__(self, nom_agent: str):
        self.nom_agent = nom_agent.lower()
        self.regles: list[tuple[str, bool]] = []  # (chemin, autorise)
        self.crawl_delay: float = 0.0
        self.tout_interdit: bool = False

    # -- lecture ------------------------------------------------------------

    @classmethod
    def depuis_reponse(cls, nom_agent: str, statut: int, contenu: str) -> "RobotsTxt":
        """Construit les regles a partir de la reponse HTTP sur /robots.txt.

        RFC 9309 : une reponse 4xx (fichier absent) autorise tout le site ;
        une reponse 5xx (site indisponible) interdit tout par prudence.
        """
        robots = cls(nom_agent)
        if statut == 200:
            robots.parser(contenu)
        elif statut >= 500:
            robots.tout_interdit = True
        return robots

    def parser(self, contenu: str) -> None:
        blocs: list[dict] = []
        bloc: dict | None = None
        agents_en_cours = False  # True tant qu'on enchaine des lignes User-agent

        for brute in contenu.splitlines():
            ligne = brute.split("#", 1)[0].strip()
            if not ligne or ":" not in ligne:
                continue
            cle, _, valeur = ligne.partition(":")
            cle = cle.strip().lower()
            valeur = valeur.strip()

            if cle == "user-agent":
                # Plusieurs User-agent qui se suivent partagent le meme bloc.
                if bloc is None or not agents_en_cours:
                    bloc = {"agents": [], "regles": [], "delai": 0.0}
                    blocs.append(bloc)
                bloc["agents"].append(valeur.lower())
                agents_en_cours = True
                continue

            if bloc is None:
                continue
            agents_en_cours = False

            if cle in ("disallow", "allow"):
                # "Disallow:" sans valeur n'interdit rien.
                if cle == "disallow" and not valeur:
                    continue
                bloc["regles"].append((valeur, cle == "allow"))
            elif cle == "crawl-delay":
                try:
                    bloc["delai"] = float(valeur.replace(",", "."))
                except ValueError:
                    pass

        choisi = self._choisir_bloc(blocs)
        if choisi:
            self.regles = choisi["regles"]
            self.crawl_delay = choisi["delai"]

    def _choisir_bloc(self, blocs: list[dict]) -> dict | None:
        """Le bloc nomme l'emporte sur le bloc generique "*"."""
        generique = None
        for bloc in blocs:
            for agent in bloc["agents"]:
                if agent == "*":
                    generique = generique or bloc
                elif self.nom_agent.startswith(agent):
                    return bloc
        return generique

    # -- decision -----------------------------------------------------------

    def autorise(self, url: str) -> bool:
        if self.tout_interdit:
            return False
        chemin = unquote(urlparse(url).path) or "/"
        meilleure_longueur = -1
        decision = True
        for motif, est_autorise in self.regles:
            if chemin.startswith(unquote(motif)) and len(motif) > meilleure_longueur:
                meilleure_longueur = len(motif)
                decision = est_autorise
            elif chemin.startswith(unquote(motif)) and len(motif) == meilleure_longueur:
                # A longueur egale, Allow gagne (RFC 9309).
                decision = decision or est_autorise
        return decision
