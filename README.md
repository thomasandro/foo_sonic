# foo_sonic

**English quick start.** Foo Sonic is a local audio similarity component for
foobar2000 on Windows x64. Install the bundled `.fb2k-component`, index your
media library from **Library → Foo Sonic → Index new or changed tracks**, then
right-click one track for its 20 nearest neighbors or select two or more tracks for
a sonic journey. For installation details, see the [English guide](docs/distribution.md).

Outil Windows de recherche musicale par le son pour foobar2000. Le moteur analyse les fichiers audio localement, calcule un vecteur par titre et retrouve les **20 voisins les plus proches** du morceau de référence. Il s’utilise depuis le menu contextuel de foobar2000 64 bits ou en ligne de commande, sans Plex ni Last.fm.

## Composant foobar2000 64 bits

1. Installez l’archive tout-en-un `foo_sonic-0.6.0-x64.fb2k-component` depuis **Preferences → Components → Install**, puis redémarrez foobar2000. L’archive inclut Python, le modèle et les décodeurs.
2. Sur un nouveau profil, ajoutez vos fichiers dans la médiathèque foobar2000 puis choisissez **Library → Foo Sonic → Index new or changed tracks**. Le premier index sera créé dans `foo_sonic/sonic.sqlite3` sous le profil. Pour reprendre un index existant, **Preferences → Advanced → Tools → Foo Sonic → SQLite index path** accepte son chemin absolu. Une valeur déjà renseignée est réutilisée.
3. Faites un clic droit sur un titre et choisissez **Foo Sonic → Find 20 similar tracks**. La recherche se fait en arrière-plan et les résultats accessibles s’ouvrent dans une nouvelle playlist, dans l’ordre du score.

Pour créer un parcours, sélectionnez au moins deux titres dans une playlist, puis choisissez **Foo Sonic → Create sonic journey** dans le menu contextuel. Dans le dialogue, **Move up** et **Move down** changent l’ordre de lecture. Sélectionnez une ligne et réglez **Tracks to next** sur 0 à 20 (9 par défaut). Le nombre s’applique au passage vers la ligne suivante. **Apply to all gaps** applique cette valeur à toutes les paires. Choisissez 0 pour enchaîner deux titres directement. **Create playlist** lance le calcul en arrière-plan et affiche la progression par paire. Si l’index manque de titres intermédiaires, Foo Sonic indique la paire concernée pour que vous puissiez réduire le nombre demandé.

Dans **Intermediate track duration**, les champs **Minimum** et **Maximum** filtrent les morceaux ajoutés sur tout le parcours, bornes comprises. Saisissez les durées au format `m:ss` (par exemple `2:30`) ou en secondes. Laissez un champ vide pour désactiver la borne correspondante. **Create playlist** mémorise ces deux champs pour les prochains parcours, y compris après redémarrage. Les titres sélectionnés servent de points de passage quelle que soit leur durée. Foo Sonic utilise en priorité les durées déjà connues de la médiathèque foobar2000 et vérifie au besoin les autres fichiers candidats avec FFprobe. L’index existant est réutilisé.

Pour actualiser l’index, choisissez **Library → Foo Sonic → Index new or changed tracks**. La commande vérifie les fichiers de la médiathèque foobar2000 et réutilise les entrées inchangées de la base configurée. Les fichiers nouveaux ou modifiés sont analysés en arrière-plan, avec quatre analyses en parallèle. Les erreurs déjà enregistrées pour des fichiers inchangés restent en mémoire. Après une annulation, relancez la même commande pour reprendre à partir des lots enregistrés.

Pour compiler l’archive, extrayez le [SDK officiel de foobar2000](https://www.foobar2000.org/SDK) dans un dossier où Visual Studio peut écrire. Avec Visual Studio 2026 et Python 3.12, exécutez `.\native\build.ps1 -Bundled -SdkPath 'C:\chemin\vers\sdk'` depuis le dépôt. Le script vérifie les empreintes des dépendances et produit l’archive et les sources FFmpeg dans `data/native-build`. Sans `-Bundled`, il produit l’archive de développement. Celle-ci utilise **Folder containing foo_sonic** et le moteur préparé par `setup.ps1`. Voir [les notices et sources](docs/distribution.md).

## Démarrage sous Windows

1. Installez [Python 3.12 x64](https://docs.python.org/3.12/using/windows.html) et FFmpeg avec FFprobe. Si vous utilisez WinGet, `winget install --id Gyan.FFmpeg --exact` installe les deux. Rouvrez PowerShell pour actualiser le PATH.
2. Depuis le dossier du dépôt, lancez `powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1`. L'installation crée un environnement Python dans `.venv` et télécharge un modèle d'environ 3 Mio dont le SHA-256 est vérifié. Si nécessaire, passez `-PythonExe "C:\chemin\vers\python.exe"` au script.
3. Indexez un dossier représentatif avec au moins 21 fichiers. Cherchez ensuite les voisins d'un titre de ce dossier.

```powershell
$sonic = '.\.venv\Scripts\python.exe'
& $sonic -m foo_sonic index 'D:\Musique\Échantillon'
& $sonic -m foo_sonic status
& $sonic -m foo_sonic similar 'D:\Musique\Échantillon\Un titre.flac' --m3u8 '.\voisins.m3u8'
```

Chargez `voisins.m3u8` depuis **File → Load Playlist** dans foobar2000. Le prototype écrit les chemins absolus en UTF-8 et crée une nouvelle playlist à chaque export vers un nouveau nom. Ajoutez `--json` pour obtenir les chemins et scores sous forme de données. Le morceau de départ peut être un fichier extérieur au catalogue. La recherche exclut le chemin de référence et renvoie les résultats disponibles si le catalogue contient moins de 20 autres titres.

Les téléchargements ont lieu à l'installation. Ensuite, la lecture audio, l'analyse et la recherche s'exécutent sans service Internet. Les fichiers musicaux sont ouverts en lecture.

## Bibliothèque de 400 000 titres

- **Indexation par dossiers.** Passez un ou plusieurs fichiers ou dossiers à `index`. Le scan parcourt les sous-dossiers et traite les fichiers par petits lots. Limitez ou augmentez le parallélisme avec `--workers 1` à `--workers 8` (2 par défaut). Les erreurs sont signalées et mémorisées. Utilisez `index --retry-errors ...` pour les réessayer.
- **Reprise.** Relancez la même commande après une interruption. Les lots déjà validés sont conservés et les fichiers dont la taille et la date de modification correspondent sont réutilisés. Les entrées de chemins déplacés ou supprimés restent dans le catalogue du prototype et peuvent ressortir dans les résultats. Pour repartir d'un catalogue vide, choisissez un nouveau chemin avec `--db` et réindexez les dossiers à conserver.
- **Stockage et recherche.** La base SQLite est `data/sonic.sqlite3` par défaut. Pour imposer un autre emplacement, ajoutez par exemple `--db 'C:\foo_sonic\musique.sqlite3'` avant le sous-ordre, sur un disque local. 400 000 vecteurs de 200 valeurs `float32` occupent environ **305 Mio** avant les chemins, les index SQLite et le journal. La recherche exacte lit au plus 4 096 vecteurs à la fois et conserve les 20 meilleurs scores. La latence augmente avec le nombre de fichiers indexés.
- **Analyse audio.** FFmpeg échantillonne jusqu'à 27 secondes en mono à 16 kHz. Pour les morceaux longs, trois segments de neuf secondes sont centrés autour de 20 %, 50 % et 80 % de la durée. MusiCNN reçoit des spectrogrammes log-mel par fenêtres d'environ trois secondes. Le moteur moyenne et normalise leurs vecteurs, puis classe par similarité cosinus. Le score indique un classement relatif dans le modèle.
- **Périmètre.** Formats ciblés selon le décodeur disponible, dont FLAC, WAV, MP3, AAC/M4A, Ogg et Opus. L'unité d'analyse est le premier flux audio d'un fichier. Les pistes virtuelles CUE et la séparation des sous-pistes restent à traiter. Deux copies du même enregistrement à des chemins différents peuvent apparaître côte à côte.

Le coût principal est le premier décodage de la collection. Mesurez le débit sur des dossiers représentatifs de vos formats et supports, puis divisez 400 000 par le débit en titres par seconde pour obtenir une estimation en secondes. La recherche exacte sert de référence de qualité et de performance pour une éventuelle comparaison avec un index approché.

## Tests

```powershell
& $sonic -m unittest discover -v
& $sonic -m tests.benchmark --tracks 400000
```

Le test d'intégration crée des fichiers WAV, FLAC, MP3 et M4A aux chemins accentués. Il utilise le vrai modèle, contrôle la reprise, teste le cas d'un fichier illisible et vérifie les 20 résultats ainsi que la playlist. Il est ignoré si FFmpeg, FFprobe ou le fichier ONNX manque. Le benchmark construit une base temporaire de vecteurs synthétiques et mesure l'espace et la latence de recherche. Il isole le coût de la recherche de celui du décodage audio.

Le benchmark Windows de 400 000 vecteurs a produit une base de **400,3 Mio** et une recherche en **3,65 à 3,78 s** sur trois requêtes.

## Architecture et licences

La [comparaison des projets existants](docs/architecture.md) détaille le choix de MusiCNN, ONNX Runtime et SQLite. Le code de foo_sonic est sous [licence MIT](LICENSE). Le modèle téléchargé séparément est l'export ONNX de MusiCNN publié par AudioMuse-AI sous ISC, selon leur [notice de licence](https://github.com/NeptuneHub/AudioMuse-AI/blob/main/LICENSE). FFmpeg est fourni séparément. Sa licence dépend de la distribution utilisée. [Conditions de licence de FFmpeg](https://ffmpeg.org/legal.html).
