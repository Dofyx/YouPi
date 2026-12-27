# YouPi — enceinte communautaire

<p><img src="webflask/static/svg/youpi-mode-sombre.svg" alt="Logo YouPi" width="310"></p>

YouPi transforme un Raspberry Pi 3 en enceinte partagée. Toute personne connectée au même réseau local peut rechercher des titres YouTube, les ajouter à la file, la réordonner et piloter le lecteur depuis un ordinateur ou un téléphone. Aucun compte n'est nécessaire ; l'application n'est pas conçue pour être exposée sur Internet.

## Matériel et système pris en charge

- Raspberry Pi 3 avec Wi-Fi intégré et Raspberry Pi OS Trixie (recommandé) ou Bookworm (32 ou 64 bits), avec systemd et NetworkManager. La version cible est Trixie ; Bookworm reste pris en charge.
- Sortie audio jack 3,5 mm du Pi ; le son est lu par VLC sur le Raspberry Pi, pas dans le navigateur.
- Une connexion Internet sur le Pi est nécessaire pour rechercher et lire YouTube. L'interface et les commandes restent accessibles sur le réseau local.
- Le script d'installation télécharge les paquets et dépendances Python ; il faut donc une connexion Internet pendant l'installation.

L'installation vérifie la version (`bookworm` ou `trixie`), `apt-get` et systemd. Elle ne contrôle pas le modèle du Pi, son architecture ni l'identité de la distribution. Le support vise Raspberry Pi OS sur Pi 3, en 32 ou 64 bits ; les autres cartes et distributions ne sont pas validées, même si elles peuvent passer ce contrôle initial. L'installation utilise Python et Flask fournis par la distribution, et installe yt-dlp dans un environnement virtuel compatible avec les environnements Python gérés par Debian. NetworkManager configure le point d'accès partagé ; `dnsmasq-base` est installé explicitement pour fournir DHCP/DNS. Les anciens systèmes Raspberry Pi OS utilisant `dhcpcd` ne sont pas pris en charge.

## Installer sur le Raspberry Pi

1. Installez Raspberry Pi OS Trixie (recommandé) ou Bookworm et connectez-vous au Pi (SSH ou terminal). Une image Raspberry Pi OS 32 bits ou 64 bits convient au Pi 3. Une connexion Ethernet facilite le premier accès.
2. Clonez ce dépôt sur le Pi, entrez dans le dépôt et lancez :

   ```sh
   sudo ./Scripts/install.sh
   ```

   L'installation crée un compte système `youpi`, le lecteur VLC sans interface graphique, un service web, un point d'accès de secours protégé et un utilitaire Wi-Fi privilégié limité. Flask vient du paquet Raspberry Pi OS ; yt-dlp est installé dans l'environnement virtuel. L'installateur affiche le mot de passe Wi-Fi temporaire du point d'accès.
3. Branchez une enceinte amplifiée ou un amplificateur sur la sortie audio voulue. La sortie système par défaut reste active jusqu'à ce que l'administrateur choisisse une sortie détectée dans **Réglages**.
4. Depuis un téléphone ou un ordinateur du réseau local, ouvrez `http://<nom-du-Pi>.local` (le nom actuel est affiché par l'installateur). Si aucun réseau Wi-Fi connu n'est disponible, connectez-vous au point d'accès **YouPi-Setup**, entrez le mot de passe affiché par l'installateur, puis ouvrez `http://10.42.0.1`.
5. Pour la première configuration du Wi-Fi, ouvrez **Réglages**, saisissez le mot de passe administrateur affiché une seule fois par l'installateur, puis choisissez le réseau de la maison. Le Pi ne remplace le profil existant qu'après une tentative de connexion réussie. Après la bascule, reconnectez votre téléphone au réseau de la maison et ouvrez `http://<nom-du-Pi>.local`.

Le point d'accès **YouPi-Setup** est un réseau de secours. Un réseau enregistré est préféré ; si aucun réseau enregistré n'est disponible, le point d'accès est utilisé. Il n'y a pas de portail captif : sur le réseau temporaire, il faut ouvrir l'adresse ci-dessus dans le navigateur. Les appareils peuvent avertir que le point d'accès n'a pas Internet ; choisissez de rester connecté.

Pour mettre à jour une installation existante, mettez le dépôt à jour puis relancez `sudo ./Scripts/install.sh`. L'installateur conserve le mot de passe Telnet de VLC s'il est présent et valide ; il le régénère seulement s'il est absent ou invalide. Il resynchronise le fichier `vlcrc` et redémarre les services ; le secret n'est pas placé dans les arguments du processus VLC. Le mot de passe administrateur existant est conservé et n'est affiché qu'à sa création initiale.

Pour changer le mot de passe administrateur, ouvrez **Réglages** puis **Mot de passe administrateur**. Saisissez le mot de passe actuel et le nouveau deux fois. Il doit comporter de 12 à 128 caractères ; les espaces sont autorisés, mais pas les caractères de contrôle. Le mot de passe n'est jamais renvoyé par l'API ni consigné dans les journaux. Seuls des hash PBKDF2 sont stockés : le hash initial reste dans `/etc/youpi/admin.env` (lisible par root) et, après modification, le hash actif est écrit dans `/var/lib/youpi/admin-password.hash` avec des droits `0600`. Le changement est appliqué sans redémarrer le service web et invalide les sessions d'administration en cours ; reconnectez-vous avec le nouveau mot de passe.

Si le mot de passe est oublié, supprimez uniquement `/etc/youpi/admin.env` avec les droits root puis relancez `sudo ./Scripts/install.sh`. L'installateur génère et affiche un nouveau mot de passe initial, efface le hash de remplacement et régénère la clé de session. Les sessions précédentes sont alors invalidées. Ne supprimez pas la base de données ni les autres fichiers de `/var/lib/youpi`.

## Utilisation

- **Recherche YouTube** : la recherche affiche les titres et les pochettes ; ajoutez un résultat à la file partagée.
- **File** : consultez les titres, déplacez-les vers le haut ou le bas, retirez un titre ou videz toute la file. Le bouton de réinitialisation demande confirmation, supprime tous les titres et arrête le morceau en cours.
- **Lecteur** : lecture, pause/reprise, arrêt, morceau précédent/suivant et volume. Le temps écoulé et la durée totale sont affichés avec une barre de progression visuelle non interactive ; aucun seek n'est envoyé à VLC.
- **Miniatures** : la pochette du lecteur est affichée au format 16:9 sans déformation ; les images sont servies par l'enceinte via une route locale mise en cache par le navigateur.
- **Réglages** : l'administrateur peut changer son mot de passe, configurer le Wi-Fi et choisir une sortie ALSA détectée (jack, HDMI, USB ou autre). Le lecteur redémarre lorsqu'on change la sortie audio ; une sortie débranchée est signalée au lieu d'être sélectionnée silencieusement.
- L'interface est adaptée aux téléphones et aux ordinateurs ; elle actualise l'état de lecture automatiquement.

## Réseau et sécurité

La file reste communautaire : toute personne pouvant atteindre l'enceinte peut ajouter, retirer et réordonner des titres. Les pages et API de configuration sont réservées à l'administrateur et exigent le mot de passe aléatoire affiché une fois pendant l'installation. L'installateur n'inclut aucun mot de passe administrateur par défaut ; le hash initial et la clé de session sont conservés dans `/etc/youpi/admin.env`, lisible uniquement par root. Après un changement, le hash actif est conservé dans `/var/lib/youpi/admin-password.hash`, lisible uniquement par le compte de service et root. La configuration Wi-Fi et audio passe par des utilitaires privilégiés limités aux actions attendues.

Le service web écoute sur le port HTTP standard 80 en tant qu'utilisateur système `youpi` ; systemd lui accorde uniquement la capacité de lier ce port privilégié. Utilisez YouPi sur un réseau de confiance et **ne transférez pas le port 80 vers Internet**. Le secret VLC et le mot de passe du point d'accès sont conservés dans `/etc/youpi/` et ne sont pas inclus dans le dépôt.

## Services et diagnostic

```sh
systemctl status youpi youpi-player NetworkManager
journalctl -u youpi -u youpi-player -f
```

Le point d'accès est géré par le profil NetworkManager `YouPi-Setup` ; son mot de passe se trouve dans `/etc/youpi/ap-password` (lecture root uniquement). Les sorties audio disponibles sont celles annoncées par ALSA sur le Pi (`aplay -l`). VLC reçoit les flux audio YouTube préparés par yt-dlp et le navigateur ne lit pas le son.

Si une commande de lecture échoue, l'API renvoie une erreur HTTP non-200 avec son diagnostic. Pour examiner VLC sur le Pi :

```sh
sudo journalctl -u youpi -u youpi-player --since "10 minutes ago" --no-pager
sudo systemctl status youpi-player --no-pager
```

Le secret Telnet reste hors de la ligne de commande VLC. L'installateur le conserve entre les mises à jour et resynchronise le fichier `vlcrc` avec le secret partagé par le service YouPi ; VLC utilise explicitement le répertoire de configuration sous `/var/lib/youpi`. En cas de rejet d'authentification, relancez `sudo ./Scripts/install.sh` pour synchroniser puis redémarrer les deux services.

### Développement local

Pour lancer l'application hors du service systemd depuis un environnement de développement :

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python3 webflask/youpi.py
```

Ou utilisez le script utilitaire qui configure automatiquement le chemin de la base de données et active le moniteur de lecture :

```sh
./Scripts/youpi.sh
```

Ce lancement manuel ne configure ni VLC ni le point d'accès Wi-Fi ; ces services sont préparés par l'installation Raspberry Pi. Il ne configure pas non plus les identifiants administrateur : sans `YOUPI_ADMIN_PASSWORD_HASH` et `YOUPI_SECRET_KEY`, l'administration reste désactivée. Dans un terminal sans la capacité systemd, utilisez `YOUPI_PORT=8080 python3 webflask/youpi.py` pour le développement.

Les tests API (lecteur simulé, aucune connexion Internet requise) se lancent avec :

```sh
python3 -m unittest discover -s tests
```

Pour mesurer les parcours HTTP locaux sans solliciter YouTube :

```sh
python3 tests/benchmark_performance.py
```

Le script mesure l'accueil, les fichiers statiques, `/api/state` avec une file artificielle de 100 titres, le tri SQLite avec et sans index jusqu'à 10 000 lignes et les recherches répétées avec yt-dlp simulé ; les durées réseau réelles et les performances du Raspberry Pi doivent être évaluées séparément.

## API locale

Les routes publiques JSON incluent `GET /api/state`, `POST /api/search`, `POST /api/queue`, `POST /api/queue/clear`, `POST /api/player/{play,pause,stop,next,previous}`, `POST /api/volume`, `DELETE /api/queue/<id>` et `POST /api/queue/<id>/move`. Les routes d'administration (`POST /api/admin/password`, `/api/admin/wifi/*` et `/api/admin/audio/*`) exigent une session administrateur ; les requêtes POST d'administration exigent aussi le jeton CSRF de cette session.

## Licence

Ce projet est distribué sous licence MIT. Voir le fichier [LICENSE](LICENSE) pour plus de détails.
