# YouPi — enceinte communautaire

YouPi transforme un Raspberry Pi 3 en enceinte partagee. Toute personne connectee au meme reseau local peut rechercher des titres YouTube, les ajouter a la file, la reordonner et piloter le lecteur depuis un ordinateur ou un telephone. Aucun compte n'est necessaire; l'application n'est pas concue pour etre exposee sur Internet.

## Materiel et systeme pris en charge

- Raspberry Pi 3 avec Wi-Fi integre et Raspberry Pi OS Trixie (recommande) ou Bookworm (32 ou 64 bits), avec systemd et NetworkManager. La version cible est Trixie; Bookworm reste prise en charge.
- Sortie audio jack 3,5 mm du Pi; le son est lu par VLC sur le Raspberry Pi, pas dans le navigateur.
- Une connexion Internet sur le Pi est necessaire pour rechercher et lire YouTube. L'interface et les commandes restent accessibles sur le reseau local.
- Le script d'installation telecharge les paquets et dependances Python; il faut donc une connexion Internet pendant l'installation.

L'installation detecte le nom de version du systeme et accepte Raspberry Pi OS Trixie ou Bookworm. Elle utilise Python et Flask fournis par la distribution, et installe yt-dlp dans un environnement virtuel compatible avec les environnements Python geres par Debian. NetworkManager configure le point d'acces partage; `dnsmasq-base` est installe explicitement pour fournir DHCP/DNS. Les autres distributions, les anciens systemes Raspberry Pi OS utilisant `dhcpcd` et les autres cartes ne sont pas configures automatiquement.

## Installer sur le Raspberry Pi

1. Installez Raspberry Pi OS Trixie (recommande) ou Bookworm et connectez-vous au Pi (SSH ou terminal). Une image Raspberry Pi OS 32 bits ou 64 bits convient au Pi 3. Une connexion Ethernet facilite le premier acces.
2. Clonez ce depot sur le Pi, entrez dans le depot et lancez :

   ```sh
   sudo ./Scripts/install.sh
   ```

   L'installation cree un compte systeme `youpi`, le lecteur VLC sans interface graphique, un service web, un point d'acces de secours protege et un utilitaire Wi-Fi privilegie limite. Flask vient du paquet Raspberry Pi OS; yt-dlp est installe dans l'environnement virtuel. L'installateur affiche le mot de passe Wi-Fi temporaire du point d'acces.
3. Configurez la sortie jack : lancez `sudo raspi-config`, choisissez **System Options > Audio > Headphones**, puis redemarrez si le systeme le demande. Branchez une enceinte amplifiee ou un amplificateur sur la prise jack.
4. Depuis un telephone ou un ordinateur du reseau local, ouvrez `http://<nom-du-Pi>.local:8080` (le nom actuel est affiche par l'installateur). Si aucun reseau Wi-Fi connu n'est disponible, connectez-vous au point d'acces **YouPi-Setup**, entrez le mot de passe affiche par l'installateur, puis ouvrez `http://10.42.0.1:8080`.
5. Dans **Configurer le Wi-Fi**, choisissez le reseau de la maison et entrez son mot de passe. Le Pi rejoint le reseau; reconnectez le telephone au meme Wi-Fi et ouvrez `http://<nom-du-Pi>.local:8080`.

Le point d'acces **YouPi-Setup** est un reseau de secours. Un reseau enregistre est prefere; si aucun reseau enregistre n'est disponible, le point d'acces est utilise. Il n'y a pas de portail captif: sur le reseau temporaire, il faut ouvrir l'adresse ci-dessus dans le navigateur. Les appareils peuvent avertir que le point d'acces n'a pas Internet; choisissez de rester connecte.

Pour mettre a jour une installation existante, mettez le depot a jour puis relancez `sudo ./Scripts/install.sh`. L'installateur regenere le mot de passe de controle VLC et redemarre les services; il n'est plus place dans les arguments du processus VLC.

## Utilisation

- **Recherche YouTube** : la recherche affiche les titres et les pochettes; ajoutez un resultat a la file partagee.
- **File** : consultez les titres, deplacez-les vers le haut ou le bas, ou retirez-les.
- **Lecteur** : lecture, pause/reprise, arret, morceau precedent/suivant et volume.
- L'interface est adaptee aux telephones et aux ordinateurs; elle actualise l'etat de lecture automatiquement.

## Reseau et securite

Il n'y a ni comptes ni authentification dans cette version : les personnes pouvant atteindre le port 8080 sur le reseau local partagent la file et peuvent modifier la configuration Wi-Fi. Utilisez YouPi sur un reseau de confiance, activez l'isolation des clients si le reseau n'est pas digne de confiance et **ne transferez pas le port 8080 vers Internet**. Le secret VLC et le mot de passe du point d'acces sont conserves dans `/etc/youpi/` et ne sont pas inclus dans le depot.

## Services et diagnostic

```sh
systemctl status youpi youpi-player NetworkManager
journalctl -u youpi -u youpi-player -f
```

Le point d'acces est gere par le profil NetworkManager `YouPi-Setup`; son mot de passe se trouve dans `/etc/youpi/ap-password` (lecture root uniquement). La sortie jack se regle dans `raspi-config`. VLC recoit les flux audio YouTube prepares par yt-dlp et le navigateur ne lit pas le son.

Si une commande de lecture echoue, l'API renvoie une erreur HTTP non-200 avec son diagnostic. Pour examiner VLC sur le Pi :

```sh
sudo journalctl -u youpi -u youpi-player --since "10 minutes ago" --no-pager
sudo systemctl status youpi-player --no-pager
```

Le service de lecture garde son secret Telnet dans le fichier de configuration VLC, pas dans sa ligne de commande. Les installations anterieures avaient le secret dans les arguments du processus : mettre a jour puis relancer l'installateur le remplace et redemarre VLC.

Pour lancer l'application hors du service systemd depuis un environnement de developpement :

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python3 webflask/youpi.py
```

Ce lancement manuel ne configure ni VLC ni le point d'acces Wi-Fi; ces services sont prepares par l'installation Raspberry Pi.

Les tests API (lecteur simule, aucune connexion Internet requise) se lancent avec :

```sh
python3 -m unittest discover -s tests
```

## API locale

Les routes JSON de l'interface sont sous `/api/` : `GET /api/state`, `POST /api/search`, `POST /api/queue`, `POST /api/player/{play,pause,stop,next,previous}`, `POST /api/volume`, `DELETE /api/queue/<id>`, et `POST /api/queue/<id>/move`.
