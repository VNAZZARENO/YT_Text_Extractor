# yt-extract

À la racine (`~/yt-extract`) depuis le 04/12/2026, pour que tous les outils du poste s'en servent (Juggle, la suite Paddock, brief-auto, les skills). Avant : `~/QR/QuickResearch/YT_Text_Extractor`, chemin gardé en lien symbolique vers ce dossier. Dépôt GitHub : VNAZZARENO/YT_Text_Extractor.

Pour une vidéo YouTube (ou un reel Instagram) : le texte parlé, les répliques horodatées, et sur demande des images, une planche contact, une palette de couleurs et un storyboard.

## Commande

`yt-extract` (lien dans `~/.local/bin`) lance l'outil avec son propre venv, depuis n'importe quel dossier.

```bash
yt-extract URL                          # sous-titres de la langue de la vidéo
yt-extract URL --lang fr                # langue imposée
yt-extract URL --transcribe             # sans sous-titres : audio transcrit en local (faster-whisper)
yt-extract URL --json --audio-out       # sans sous-titres : piste audio gardée (audio.<ext>) pour la transcrire ailleurs ; --audio-max-seconds N la refuse au-delà
yt-extract URL --json --video-out       # copie de la vidéo avec le son (video.<ext>, 720p au plus) pour en tirer images et transcription ; --video-max-seconds N : pas de copie au-delà
yt-extract URL --frames                 # plus images, planche contact, palette, storyboard
yt-extract URL --frames --frame-interval 3
yt-extract URL --root ~/mon-outil/data  # rangé ailleurs que dans ~/yt-extract/transcripts
yt-extract URL --json                   # un objet JSON sur la sortie standard (voir plus bas)
yt-extract URL --strict-sites           # seulement une vidéo YouTube ou un post Instagram (serveurs)
yt-extract corpus Charles_Liu           # fusionne les transcripts d'une chaîne dans corpus.md
```

Les vidéos lourdes (`--frames`, `--transcribe`) se lancent sous `systemd-run --user --scope --quiet -p MemoryMax=2G yt-extract ...` pour ne pas réveiller systemd-oomd.

Cookies : par défaut ceux de Chrome (moins de 429), avec repli automatique sans cookies. `--cookies-from-browser none` les coupe.

## Ce qui est écrit

Dans `<root>/<chaîne>/<titre>_<id>/` (root par défaut : `~/yt-extract/transcripts`) :

| Fichier | Contenu |
|---|---|
| `transcript.txt` | En-tête (titre, chaîne, durée, URL) puis le texte en paragraphes |
| `metadata.json` | id, titre, chaîne, durée, URL, date de mise en ligne, vues, langue, source du texte (`subtitles` ou `whisper:<modèle>`) |
| `cues.json` | `[[secondes, "réplique"], ...]`, pour citer avec l'horodatage |
| `frames/`, `contact_sheet*.jpg`, `palette.json`, `palette.png`, `storyboard.md` | Avec `--frames` seulement |

Une vidéo déjà extraite est réécrite au même endroit ; sans `--frames`, le storyboard d'un passage précédent est remis à jour sur les images déjà présentes.

## Depuis un autre outil

Appeler la commande et lire le JSON : chaque outil garde ses propres dépendances, et l'extracteur garde les siennes (yt-dlp, faster-whisper, Pillow).

```python
import json, subprocess
out = subprocess.run(
    ["yt-extract", url, "--json", "--root", str(mon_dossier)],
    capture_output=True, text=True, check=True,
)
res = json.loads(out.stdout)
res["dir"]                    # dossier de la vidéo
res["files"]["cues.json"]     # chemins par nom de fichier
res["has_transcript"]         # False si ni sous-titres ni transcription
res["metadata"]["title"]
```

```ts
import { execFile } from "node:child_process";
execFile("yt-extract", [url, "--json"], (err, stdout) => {
  const res = JSON.parse(stdout);
});
```

Un serveur qui reçoit des liens d'un tiers (un client, un mail) passe `--strict-sites --cookies-from-browser none` : seuls une vidéo YouTube (Short et youtu.be compris) et un post Instagram sont acceptés. Sans ce mode, l'extracteur générique de yt-dlp ouvrirait n'importe quelle adresse, y compris une adresse interne. Une playlist ou une chaîne entière est refusée aussi.

Un service lancé par systemd ou cron n'a pas toujours `~/.local/bin` dans son PATH : passer alors le chemin complet `/home/vincent/.local/bin/yt-extract`.

Codes de sortie : `0` fait, `1` erreur (vidéo introuvable, réseau, 429 persistant), `2` aucun sous-titre dans la langue voulue et ni `--transcribe` ni `--frames` demandés. Les messages vont sur la sortie d'erreur.

## Installation

Python 3.12 sous uv (`pyproject.toml`, `uv.lock`). Le groupe `poste` (faster-whisper pour `--transcribe`, secretstorage pour les cookies de Chrome) s'installe par défaut. Un serveur installe seulement le socle, par `pip install -r requirements.txt` (150 Mo au lieu de 430) : sous-titres, images et storyboard, sans transcription.

Après un `git pull` ou pour mettre yt-dlp à jour quand YouTube change :

```bash
cd ~/yt-extract && uv sync              # remet le venv d'aplomb
cd ~/yt-extract && uv lock --upgrade-package yt-dlp && uv sync
uv export --no-default-groups --no-hashes --no-header --no-emit-project -o requirements.txt   # puis remettre les deux lignes d'en-tête
```

Il faut aussi `ffmpeg` (images et transcription) et Node ou Deno (yt-dlp s'en sert pour les défis JavaScript de YouTube, avec `yt-dlp-ejs`).

## Qui s'en sert

| Outil | Usage |
|---|---|
| `~/perso/brief-auto` | Collecte des vidéos d'essai et de guides d'achat (`brief/collect.py`, variable `YT_EXTRACTOR`) |
| Skills `accent-colour`, `component-climbs`, `design-references`, `design-vocabulary`, `hero-backgrounds` | Sources dans `transcripts/Charles_Liu/` et `transcripts/Alex_Yates/` |
| `~/perso/echolocate` | Transcript et images de la vidéo d'origine |
| `~/juggle` | Outil `read_video` de l'assistant (module `videos`) : installé avec chaque version sur les machines, en mode strict et sans cookies |
