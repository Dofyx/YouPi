# YouPi — enceinte communautaire

<p><img src="webflask/static/svg/youpi-mode-sombre.svg" alt="Logo YouPi" width="310"></p>

YouPi transforme un Raspberry Pi 3 en enceinte partagee. Toute personne connectee au meme reseau local peut rechercher des titres YouTube, les ajouter a la file, la reordonner et piloter le lecteur depuis un ordinateur ou un telephone. Aucun compte n'est necessaire; l'application n'est pas concue pour etre exposee sur Internet.

## Materiel et systeme pris en charge

- Raspberry Pi 3 avec Wi-Fi integre et Raspberry Pi OS Trixie (recommande) ou Bookworm (32 ou 64 bits), avec systemd et NetworkManager. La version cible est Trixie; Bookworm reste prise en charge.
- Sortie audio jack 3,5 mm du Pi; le son est lu par VLC sur le Raspberry Pi, pas dans le navigateur.
- Une connexion Internet sur le Pi est necessaire pour rechercher et lire YouTube. L'interface et les commandes restent accessibles sur le reseau local.
- Le script d'installation telecharge les paquets et dependances Python; il faut donc une connexion Internet pendant l'installation.

L'installation verifie la version (`bookworm` ou `trixie`), `apt-get` et systemd. Elle ne controle pas le modele du Pi, son architecture ni l'identite de la distribution. Le support vise Raspberry Pi OS sur Pi 3, en 32 ou 64 bits; les autres cartes et distributions ne sont pas validees, meme si elles peuvent passer ce controle initial. L'installation utilise Python et Flask fournis par la distribution, et installe yt-dlp dans un environnement virtuel compatible avec les environnements Python geres par Debian. NetworkManager configure le point d'acces partage; `dnsmasq-base` est installe explicitement pour fournir DHCP/DNS. Les anciens systemes Raspberry Pi OS utilisant `dhcpcd` ne sont pas pris en charge.

## Installer sur le Raspberry Pi

1. Installez Raspberry Pi OS Trixie (recommande) ou Bookworm et connectez-vous au Pi (SSH ou terminal). Une image Raspberry Pi OS 32 bits ou 64 bits convient au Pi 3. Une connexion Ethernet facilite le premier acces.
2. Clonez ce depot sur le Pi, entrez dans le depot et lancez :

   ```sh
   sudo ./Scripts/install.sh
   ```

   L'installation cree un compte systeme `youpi`, le lecteur VLC sans interface graphique, un service web, un point d'acces de secours protege et un utilitaire Wi-Fi privilegie limite. Flask vient du paquet Raspberry Pi OS; yt-dlp est installe dans l'environnement virtuel. L'installateur affiche le mot de passe Wi-Fi temporaire du point d'acces.
3. Branchez une enceinte amplifiee ou un amplificateur sur la sortie audio voulue. La sortie systeme par defaut reste active jusqu'a ce que l'administrateur choisisse une sortie detectee dans **Réglages**.
4. Depuis un telephone ou un ordinateur du reseau local, ouvrez `http://<nom-du-Pi>.local` (le nom actuel est affiche par l'installateur). Si aucun reseau Wi-Fi connu n'est disponible, connectez-vous au point d'acces **YouPi-Setup**, entrez le mot de passe affiche par l'installateur, puis ouvrez `http://10.42.0.1`.
5. Pour la premiere configuration du Wi-Fi, ouvrez **Réglages**, saisissez le mot de passe administrateur affiche une seule fois par l'installateur, puis choisissez le reseau de la maison. Le Pi ne remplace le profil existant qu'apres une tentative de connexion reussie. Apres la bascule, reconnectez votre telephone au reseau de la maison et ouvrez `http://<nom-du-Pi>.local`.

Le point d'acces **YouPi-Setup** est un reseau de secours. Un reseau enregistre est prefere; si aucun reseau enregistre n'est disponible, le point d'acces est utilise. Il n'y a pas de portail captif: sur le reseau temporaire, il faut ouvrir l'adresse ci-dessus dans le navigateur. Les appareils peuvent avertir que le point d'acces n'a pas Internet; choisissez de rester connecte.

Pour mettre a jour une installation existante, mettez le depot a jour puis relancez `sudo ./Scripts/install.sh`. L'installateur conserve le mot de passe Telnet de VLC s'il est present et valide; il le regenere seulement s'il est absent ou invalide. Il resynchronise le fichier `vlcrc` et redemarre les services; le secret n'est pas place dans les arguments du processus VLC. Le mot de passe administrateur existant est conserve et n'est affiche qu'a sa creation initiale.

Pour changer le mot de passe administrateur, ouvrez **Réglages** puis **Mot de passe administrateur**. Saisissez le mot de passe actuel et le nouveau deux fois. Il doit comporter de 12 a 128 caracteres; les espaces sont autorises, mais pas les caracteres de controle. Le mot de passe n'est jamais renvoye par l'API ni consigne dans les journaux. Seuls des hash PBKDF2 sont stockes : le hash initial reste dans `/etc/youpi/admin.env` (lisible par root) et, apres modification, le hash actif est ecrit dans `/var/lib/youpi/admin-password.hash` avec des droits `0600`. Le changement est applique sans redemarrer le service web et invalide les sessions d'administration en cours; reconnectez-vous avec le nouveau mot de passe.

Si le mot de passe est oublie, supprimez uniquement `/etc/youpi/admin.env` avec les droits root puis relancez `sudo ./Scripts/install.sh`. L'installateur genere et affiche un nouveau mot de passe initial, efface le hash de remplacement et regenere la cle de session. Les sessions precedentes sont alors invalidees. Ne supprimez pas la base de donnees ni les autres fichiers de `/var/lib/youpi`.

## Utilisation

- **Recherche YouTube** : la recherche affiche les titres et les pochettes; ajoutez un resultat a la file partagee.
- **File** : consultez les titres, deplacez-les vers le haut ou le bas, retirez un titre ou videz toute la file. Le bouton de reinitialisation demande confirmation, supprime tous les titres et arrete le morceau en cours.
- **Lecteur** : lecture, pause/reprise, arret, morceau precedent/suivant et volume. Le temps ecoule et la duree totale sont affiches avec une barre de progression visuelle non interactive; aucun seek n'est envoye a VLC.
- **Miniatures** : la pochette du lecteur est affichee au format 16:9 sans deformation; les images sont servies par l'enceinte via une route locale mise en cache par le navigateur.
- **Réglages** : l'administrateur peut changer son mot de passe, configurer le Wi-Fi et choisir une sortie ALSA detectee (jack, HDMI, USB ou autre). Le lecteur redemarre lorsqu'on change la sortie audio; une sortie debranchee est signalee au lieu d'etre selectionnee silencieusement.
- L'interface est adaptee aux telephones et aux ordinateurs; elle actualise l'etat de lecture automatiquement.

## Reseau et securite

La file reste communautaire : toute personne pouvant atteindre l'enceinte peut ajouter, retirer et reordonner des titres. Les pages et API de configuration sont reservees a l'administrateur et exigent le mot de passe aleatoire affiche une fois pendant l'installation. L'installateur n'inclut aucun mot de passe administrateur par defaut; le hash initial et la cle de session sont conserves dans `/etc/youpi/admin.env`, lisible uniquement par root. Apres un changement, le hash actif est conserve dans `/var/lib/youpi/admin-password.hash`, lisible uniquement par le compte de service et root. La configuration Wi-Fi et audio passe par des utilitaires privilegies limites aux actions attendues.

Le service web ecoute sur le port HTTP standard 80 en tant qu'utilisateur systeme `youpi`; systemd lui accorde uniquement la capacite de lier ce port privilegie. Utilisez YouPi sur un reseau de confiance et **ne transferez pas le port 80 vers Internet**. Le secret VLC et le mot de passe du point d'acces sont conserves dans `/etc/youpi/` et ne sont pas inclus dans le depot.

## Services et diagnostic

```sh
systemctl status youpi youpi-player NetworkManager
journalctl -u youpi -u youpi-player -f
```

Le point d'acces est gere par le profil NetworkManager `YouPi-Setup`; son mot de passe se trouve dans `/etc/youpi/ap-password` (lecture root uniquement). Les sorties audio disponibles sont celles annoncees par ALSA sur le Pi (`aplay -l`). VLC recoit les flux audio YouTube prepares par yt-dlp et le navigateur ne lit pas le son.

Si une commande de lecture echoue, l'API renvoie une erreur HTTP non-200 avec son diagnostic. Pour examiner VLC sur le Pi :

```sh
sudo journalctl -u youpi -u youpi-player --since "10 minutes ago" --no-pager
sudo systemctl status youpi-player --no-pager
```

Le secret Telnet reste hors de la ligne de commande VLC. L'installateur le conserve entre les mises a jour et resynchronise le fichier `vlcrc` avec le secret partage par le service YouPi; VLC utilise explicitement le repertoire de configuration sous `/var/lib/youpi`. En cas de rejet d'authentification, relancez `sudo ./Scripts/install.sh` pour synchroniser puis redemarrer les deux services.

Pour lancer l'application hors du service systemd depuis un environnement de developpement :

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python3 webflask/youpi.py
```

Ce lancement manuel ne configure ni VLC ni le point d'acces Wi-Fi; ces services sont prepares par l'installation Raspberry Pi. Il ne configure pas non plus les identifiants administrateur : sans `YOUPI_ADMIN_PASSWORD_HASH` et `YOUPI_SECRET_KEY`, l'administration reste desactivee. Dans un terminal sans la capacite systemd, utilisez `YOUPI_PORT=8080 python3 webflask/youpi.py` pour le developpement.

Les tests API (lecteur simule, aucune connexion Internet requise) se lancent avec :

```sh
python3 -m unittest discover -s tests
```

Pour mesurer les parcours HTTP locaux sans solliciter YouTube :

```sh
python3 tests/benchmark_performance.py
```

Le script mesure l'accueil, les fichiers statiques, `/api/state` avec une file artificielle de 100 titres, le tri SQLite avec et sans index jusqu'à 10 000 lignes et les recherches répétées avec yt-dlp simulé; les durées réseau réelles et les performances du Raspberry Pi doivent être évaluées séparément.

## API locale

Les routes publiques JSON incluent `GET /api/state`, `POST /api/search`, `POST /api/queue`, `POST /api/queue/clear`, `POST /api/player/{play,pause,stop,next,previous}`, `POST /api/volume`, `DELETE /api/queue/<id>` et `POST /api/queue/<id>/move`. Les routes d'administration (`POST /api/admin/password`, `/api/admin/wifi/*` et `/api/admin/audio/*`) exigent une session administrateur; les requetes POST d'administration exigent aussi le jeton CSRF de cette session.
