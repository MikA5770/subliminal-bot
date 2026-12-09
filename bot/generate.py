"""Crée une nouvelle vidéo : choisit un format différent des derniers, cherche une partie
intéressante, rend le MP4 avec le son et écrit la légende.

Usage : python bot/generate.py [--mode war] [--out out]
"""
import argparse
import base64
import json
import os
import random
import subprocess
import time
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

from content import INSTRUMENTS, MELODIES, MODES, SECRET_WORDS, SONG_NAMES, end_cta, interesting, platform_captions

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "engine" / "index.html"
STATE = ROOT / "state.json"
FPS = 60  # 60 images/s : mouvement bien plus fluide
CHROME = os.environ.get("CHROME_PATH", "/usr/bin/google-chrome")
HANDLE = os.environ.get("HANDLE", "")
# ffmpeg tout prêt fourni par le paquet imageio-ffmpeg (pas d'installation système)
FFMPEG = os.environ.get("FFMPEG") or imageio_ffmpeg.get_ffmpeg_exe()


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"history": [], "episodes": {}, "words": []}


ANIMALS = {"duck": "duck", "cat": "cat", "dog": "dog", "goat": "goat", "cow": "cow", "chicken": "chicken",
           "pig": "pig", "sheep": "sheep", "frog": "frog"}
# mélodies très connues et libres de droits (domaine public)
TUNES = {"elise": "Für Elise", "ode": "Ode to Joy", "jingle": "Jingle Bells", "turkish": "Turkish March", "mountain": "In the Hall of the Mountain King",
         "birthday": "Happy Birthday", "merry": "We Wish You a Merry Christmas", "entertainer": "The Entertainer", "twinkle": "Twinkle Twinkle",
         "canon": "Canon in D", "nachtmusik": "Eine kleine Nachtmusik"}
TUNES.update({"swan": "Swan Lake", "habanera": "Carmen – Habanera", "cancan": "Can-Can", "tell": "William Tell Overture", "danube": "The Blue Danube", "spring": "Vivaldi – Spring", "moonlight": "Moonlight Sonata", "bridal": "Here Comes the Bride", "valkyries": "Ride of the Valkyries", "funeral": "Chopin – Funeral March", "bumblebee": "Flight of the Bumblebee", "toccata": "Bach – Toccata in D minor", "jesu": "Jesu, Joy of Man's Desiring", "gymno": "Gymnopédie No.1", "mobile": "La donna è mobile", "newworld": "New World Symphony – Largo", "fifth": "Beethoven's 5th", "mozart40": "Mozart – Symphony No.40", "susanna": "Oh! Susanna", "camptown": "Camptown Races", "yankee": "Yankee Doodle", "saints": "When the Saints Go Marching In", "amazing": "Amazing Grace", "oldmac": "Old MacDonald", "rowboat": "Row, Row, Row Your Boat", "itsy": "Itsy Bitsy Spider", "clairlune": "Au clair de la lune", "alouette": "Alouette", "cucaracha": "La Cucaracha", "korobeiniki": "Korobeiniki", "sakura": "Sakura Sakura", "scarborough": "Scarborough Fair", "deckhalls": "Deck the Halls", "silent": "Silent Night", "tannenbaum": "O Christmas Tree", "carolbells": "Carol of the Bells", "pont": "Sur le pont d'Avignon", "weasel": "Pop Goes the Weasel"})
FUN_MODES = {"rings", "escape", "grow", "pendulum", "bricks", "overflow", "fill", "split", "crusher", "press", "grinder",
             "stamps", "twin", "blender", "hunters", "spinners", "chompers"}
# formats abandonnés : les moins likés sur la chaîne (likes pour 100 vues)
DROPPED = {"multiply", "war", "glass", "trail", "flags", "piano", "maze", "reveal", "rings"}  # rings -> remplacé par escape
THEMES = ["night", "dusk", "ocean", "sunset", "mint", "rose", "sky"]
SHAPES = json.loads((Path(__file__).parent / "shapes.json").read_text())


# Désormais : uniquement les vidéos où la balle traverse les trous des cercles. Vider la liste pour revenir à la rotation.
ONLY_MODES = ["escape"]


def has_user_music():
    return os.environ.get("MUSIC") != "off" and MUSIC_DIR.is_dir() and any(f.suffix.lower() in MUSIC_EXT for f in MUSIC_DIR.iterdir())


def pick_mode(state, forced=None):
    # avec des musiques perso : format « musique » (lent, sans bruitages, la musique nette pendant les traversées)
    if forced in (None, "", "escape", "tinyhole") and has_user_music():
        return "musique"
    if forced:
        return forced
    if state.get("next_mode"):  # format demandé pour le prochain épisode (une seule fois)
        return state.pop("next_mode")
    if ONLY_MODES:  # formats imposés (ex. uniquement Escape)
        return random.choice(ONLY_MODES)
    recent = state["history"][-3:]
    choices = [m for m in MODES if m not in recent and m not in DROPPED and m != "battle"]
    # format phare (le plus vu chez les meilleures chaînes) : une vidéo sur trois
    if "fill" not in recent and random.random() < 0.33:
        return "fill"
    # Les formats les moins publiés passent en priorité
    least = min(state["episodes"].get(m, 0) for m in choices)
    pool = [m for m in choices if state["episodes"].get(m, 0) <= least + 1]
    return random.choice(pool)


# ---------- Escape : chaque vidéo différente des précédentes ----------
# Bruit joué à chaque cercle cassé : (texte à l'écran, écart mini entre deux bruits en s)
ESC_SOUNDS = {"duck": ("QUACK", .05), "cat": ("MEOW", .08), "dog": ("WOOF", .06), "goat": ("MEEEH", .1), "cow": ("MOO", .12),
              "chicken": ("BAWK", .07), "pig": ("OINK", .07), "sheep": ("BAA", .1), "frog": ("RIBBIT", .07),
              "boing": ("BOING", .06), "honk": ("HONK", .06), "squeak": ("SQUEAK", .045), "burp": ("BURP", .1),
              "kazoo": ("KAZOO", .08), "giggle": ("GIGGLE", .1), "bonk": ("BONK", .06), "kiss": ("MWAH", .045),
              "hiccup": ("HIC", .07), "turkey": ("GOBBLE", .1), "monkey": ("OOH-AAH", .1), "seagull": ("SEAGULL", .07),
              "donkey": ("HEE-HAW", .18), "horse": ("NEIGH", .18), "slide": ("WHEEE", .14), "sneeze": ("ACHOO", .18)}
ESC_WALLS = ["knock", "boing", "squeak", "bonk", "kiss", "hiccup", "plop"]
ESC_FINALS = ["", "airhorn", "cheer", "rooster", "donkey", "kazoo", "giggle"]
# nombre de cercles (gros chiffres) et réglages qui gardent la vidéo entre ~25 et 40 s
ESC_COUNTS = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 7500, 10000]


def esc_tuning(n):
    """Autoroutes plus longues et bille plus rapide quand il y a plus de cercles : durée à peu près constante."""
    return {"hm": round(max(1.0, n / 625 - .6), 2), "sm": round(max(.4, .6 - (n - 1000) / 45000), 2), "boost": round(.12 + .28 * n / 1000, 2)}


def escape_options(opts, state):
    recent = state.get("escape_recent", [])
    used = lambda k, last: {r.get(k) for r in recent[-last:]}
    fresh = lambda pool, k, last: [x for x in pool if x not in used(k, last)] or list(pool)
    sound = os.environ.get("ESC_STYLE") or random.choice(fresh(list(ESC_SOUNDS), "brk", 15))
    if sound not in ESC_SOUNDS:
        sound = random.choice(list(ESC_SOUNDS))
    cry, gap = ESC_SOUNDS[sound]
    n = int(os.environ["ESC_N"]) if os.environ.get("ESC_N") else random.choice(fresh(ESC_COUNTS, "n", 4))
    n += random.randrange(0, 1000) if n >= 5000 and random.random() < .5 else (random.randrange(1, 99) if random.random() < .5 else 0)
    opts.update(esc_tuning(n))
    opts.update({"n": n, "brk": sound, "bgap": gap, "climb": random.random() < .6,
                 "wall": random.choice([w for w in fresh(ESC_WALLS, "wall", 3) if w != sound]),
                 "fin_s": random.choice(fresh(ESC_FINALS, "fin_s", 2)),
                 "pal": random.choice(fresh(range(5), "pal", 2)), "speed": random.choice([1900, 2000, 2100, 2200])})
    if opts["wall"] == "knock":
        opts.pop("wall")
    tune = os.environ.get("TUNE") or random.choice(fresh(list(TUNES), "tune", 25))  # ~50 airs, pas de répétition sur 25 vidéos
    opts["inst"], opts["mel"] = random.choice(["marimba", "musicbox", "kalimba"]), tune
    if os.environ.get("MUSIC") == "off" or random.random() < .2:  # MUSIC=off ou de temps en temps : rien que les bruits, sans musique
        opts["bgm"] = 0
    N = f"{n:,}"
    hooks = [f"{N} rings. {N} {cry}S", f"Every ring it breaks goes {cry}. There are {N}", f"1 ball vs {N} rings. Sound on",
             f"{N} rings in under 40 seconds?", f"Can 1 ball break {N} rings?", f"Sound on. {N} rings. 1 {cry} each",
             f"POV: {N} rings and every one goes {cry}", f"{N} {cry}S in 30 seconds"]
    opts["hook"] = random.choice([h for h in hooks if h not in used("hook", 12)] or hooks)
    opts["fun"] = f"{N} rings, and every broken ring goes {cry.lower()}"
    if opts.get("bgm") != 0:
        opts["fun"] += f" (over {TUNES.get(tune, tune)})"
    opts["_sig"] = {k: opts.get(k) for k in ("n", "brk", "wall", "fin_s", "pal", "hook")} | {"tune": tune, "theme": opts.get("theme")}


def pick_options(mode, state):
    m = MODES[mode]
    opts = {"hook": random.choice(m["hooks"]), "inst": random.choice(INSTRUMENTS)}
    # fond : plus de clarté la plupart du temps
    opts["theme"] = random.choice(THEMES[1:] * 3 + ["night"])
    if mode == "fill":
        k = random.randrange(len(SHAPES))
        sh = SHAPES[k]
        opts["pick"] = k
        opts["shape"] = sh
        name = sh["n"].upper()
        opts["hook"] = random.choice([f"1 bounce = 2 balls. Can they fill the {name}?", f"Wait for 100% inside the {name}",
                                      f"1 ball vs a {name}. Watch the colors at 100%"])
    if mode in ("flagwar", "clubwar"):
        opts["team"] = "clubs" if mode == "clubwar" else "flags"
        opts["kind"] = random.choice(["gap", "sumo", "hp"])
        who = "club" if mode == "clubwar" else "country"
        opts["hook"] = {"gap": f"Last {who} inside the circle wins. Comment yours",
                        "sumo": f"The ring shrinks. Last {who} standing wins",
                        "hp": f"Every hit hurts. Last {who} alive wins"}[opts["kind"]]
    if mode == "rings":
        opts["v"] = int(os.environ["RINGV"]) if os.environ.get("RINGV") else (4 if random.random() < 0.9 else random.randrange(4))  # mur de cercles serrés le plus souvent
    if mode in BURST_MODES:
        opts["inst"] = "piano"  # vraies notes de piano (échantillons CC0)
    # Sons rigolos : une mélodie célèbre (domaine public) jouée note après note par un animal. Le côté ridicule fait réagir.
    if mode in FUN_MODES and mode != "escape" and (os.environ.get("ANIMAL") or random.random() < 0.6):
        animal = os.environ.get("ANIMAL") or random.choice(list(ANIMALS))
        tune = os.environ.get("TUNE") or random.choice(list(TUNES))
        opts["inst"], opts["mel"] = animal, tune
        opts["fun"] = f"{TUNES[tune]}, played by a {ANIMALS[animal]}"
        if random.random() < 0.6:
            opts["hook"] = random.choice([f"{TUNES[tune]} but every note is a {ANIMALS[animal]}",
                                          f"Every bounce is a {ANIMALS[animal]}. Guess the song",
                                          f"Turn your sound on. Every hit is a {ANIMALS[animal]}"])
    if mode == "escape":
        escape_options(opts, state)
    if mode in ("escape", "tinyhole", "musique"):
        um = pick_user_music(state)
        if um:
            opts.update(um)
            opts["bgm"] = 0  # pas de mélodie interne par-dessus
            opts["fun"] = f"music: {Path(um['music']).stem}"
    if mode == "tinyhole":  # un air différent à chaque vidéo (pas de répétition sur les 25 dernières)
        recent = state.setdefault("tunes_recent", [])
        tune = os.environ.get("TUNE") or random.choice([t for t in TUNES if t not in recent[-25:]] or list(TUNES))
        recent.append(tune); del recent[:-40]
        opts["mel"], opts["inst"] = tune, random.choice(["glass", "kalimba", "musicbox", "marimba"])
        opts["fun"] = TUNES[tune]
    if mode in ("piano", "pendulum"):
        opts["mel"] = random.choice([x for x in MELODIES if x != "run"])
    elif mode == "glass":
        opts["inst"] = random.choice(["glass", "musicbox", "kalimba"])
        opts["mel"] = random.choice([x for x in MELODIES if x not in ("run", "canon")])
    elif mode not in ("escape", "tinyhole"):
        opts["mel"] = random.choice(MELODIES)
    if mode == "reveal":
        fresh = [w for w in SECRET_WORDS if w not in state["words"][-20:]]
        opts["secret"] = random.choice(fresh or SECRET_WORDS)
    return opts


IDEAS = ROOT / "ideas.json"
BATTLES = ROOT / "battles.json"
# Identifiant affiché en fond de vidéo, différent sur chaque plateforme (vide = rien)
HANDLES = {
    "tiktok": os.environ.get("HANDLE_TIKTOK", "@subliminal.tv"),
    "instagram": os.environ.get("HANDLE_INSTAGRAM", "@subliminal_tv"),
    "youtube": os.environ.get("HANDLE_YOUTUBE", "@Subliminal_TVi"),
}


def load_battles():
    return json.loads(BATTLES.read_text()) if BATTLES.exists() else []


def due_battle(state, forced=False):
    """Battle d'actualité à publier : de 2 jours avant l'événement jusqu'au jour J, une par jour max."""
    today = time.strftime("%Y-%m-%d")
    todo = sorted([b for b in load_battles() if not b.get("used")], key=lambda b: b.get("date", ""))
    if forced:
        return todo[0] if todo else None
    if state.get("battle_day") == today:
        return None
    for b in todo:
        d = time.mktime(time.strptime(b["date"], "%Y-%m-%d"))
        t = time.mktime(time.strptime(today, "%Y-%m-%d"))
        if -2 * 86400 <= t - d <= 0:
            return b
    return None


def mark_battle_used(battle):
    bs = load_battles()
    for b in bs:
        if b == battle:
            b["used"] = True
            break
    BATTLES.write_text(json.dumps(bs, indent=2, ensure_ascii=False))


# Zones visibles de chaque appli sur une image 1080x1920 (gauche, haut, droite, bas) :
# hors des boutons à droite, du texte et de la légende en bas, des onglets en haut.
SAFE = {
    "tiktok": (60, 130, 930, 1440),
    "instagram": (65, 200, 900, 1500),
    "youtube": (48, 120, 970, 1580),
}
# Partie de l'image où se trouve tout le contenu (numéro, accroche, simulation, compteur)
CONTENT = (60, 130, 1020, 1540)


def platform_version(page, src, handle, dst, plat):
    """Recadre la vidéo pour que le contenu soit centré dans la zone visible de l'appli, puis ajoute l'identifiant."""
    l, t, r, b = SAFE[plat]
    cl, ct, cr, cb = CONTENT
    s = min(1.0, (r - l) / (cr - cl), (b - t) / (cb - ct))
    ox = round((l + r) / 2 - s * (cl + cr) / 2)
    oy = round((t + b) / 2 - s * (ct + cb) / 2)
    sw, sh = round(1080 * s / 2) * 2, round(1920 * s / 2) * 2
    # bords de l'image réduite fondus dans le noir : aucune cassure visible
    mask = dst.with_name(dst.stem + "_mask.png")
    from PIL import Image, ImageFilter
    m = Image.new("L", (sw, sh), 0)
    m.paste(255, (70, 70, sw - 70, sh - 70))
    m.filter(ImageFilter.GaussianBlur(28)).save(mask)
    inputs = [FFMPEG, "-loglevel", "error", "-y", "-i", str(src), "-loop", "1", "-i", str(mask),
              "-f", "lavfi", "-i", f"color=c=black:s=16x16:r={FPS}"]  # entrée 2 gardée pour la numérotation
    # fond = la vidéo elle-même en plein écran, floutée : plus de bandes noires sur les côtés
    filt = (f"[0]split[a][f];[f]gblur=sigma=18[g];[a]scale={sw}:{sh},format=rgba[c];[1]format=gray[m];[c][m]alphamerge[v];"
            f"[g][v]overlay={ox}:{oy}:shortest=1[b]")
    png = None
    if handle:
        png = dst.with_suffix(".png")
        png.write_bytes(base64.b64decode(page.evaluate("t=>__exp.handlePng(t)", handle).split(",")[1]))
        inputs += ["-loop", "1", "-i", str(png)]
        wx, wy = round((l + r) / 2 - 540), round((t + b) / 2 - 1010)
        filt += f";[3]format=rgba[w];[b][w]overlay={wx}:{wy}:shortest=1[o0]"
    else:
        filt += ";[b]null[o0]"
    # TikTok et Instagram repassent la vidéo à 30 i/s en sautant des images (saccades) : on livre nous-mêmes du 30 i/s,
    # chaque image fusionnant 2 images du rendu à 60 i/s (léger flou de bouger, mouvement plus doux). YouTube garde le 60 i/s.
    out_fps = FPS  # 60 i/s partout, en 1080x1920 (choix de Mikail)
    filt += f";[o0]tmix=frames=2:weights='1 1',fps={out_fps}[o]" if out_fps != FPS else ";[o0]null[o]"
    gop = max(1, out_fps // 2)
    subprocess.run(inputs + ["-filter_complex", filt, "-map", "[o]", "-map", "0:a?",
                             # réglages recommandés par Instagram : profil High, 2 B-frames, GOP fermé = moitié des i/s, débit élevé
                             "-c:v", "libx264", "-preset", "fast", "-crf", "15", "-profile:v", "high", "-bf", "2",
                             "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-flags", "+cgop",
                             "-maxrate", "20M", "-bufsize", "40M", "-pix_fmt", "yuv420p", "-r", str(out_fps),
                             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                             "-shortest", "-movflags", "+faststart", str(dst)], check=True)
    if png:
        png.unlink()
    mask.unlink()


# GitHub refuse les fichiers de plus de 100 Mo sur la branche media : on vise 95 Mo pour garder une marge
MAX_BYTES = 95 * 1024 * 1024


def fit_size(mp4, dur):
    """Compression minimale, seulement si la vidéo dépasse MAX_BYTES : même qualité CRF 19,
    encodeur plus efficace (preset medium) et débit plafonné juste ce qu'il faut pour passer sous la limite.
    Une vidéo déjà assez légère n'est pas touchée."""
    size = mp4.stat().st_size
    if size <= MAX_BYTES:
        return
    tmp = mp4.with_name(mp4.stem + "_fit.mp4")
    audio_kbps = 192
    budget = 0.97  # le plafond est une moyenne : petite marge en plus
    for _ in range(4):
        kbps = int(MAX_BYTES * 8 / 1000 / max(dur, 1) * budget) - audio_kbps
        subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-i", str(mp4), "-map", "0:v", "-map", "0:a?",
                        "-c:v", "libx264", "-preset", "fast", "-crf", "19",
                        "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k", "-pix_fmt", "yuv420p",
                        "-c:a", "copy", "-g", "15", "-bf", "2", "-flags", "+cgop", "-movflags", "+faststart", str(tmp)], check=True)
        if tmp.stat().st_size <= MAX_BYTES:
            print(f"Compression : {mp4.name} {size / 2**20:.1f} Mo -> {tmp.stat().st_size / 2**20:.1f} Mo (plafond {kbps} kb/s)")
            tmp.replace(mp4)
            return
        budget *= 0.9
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"{mp4.name} reste au-dessus de {MAX_BYTES // 2**20} Mo même compressée")


TEASERS = ["WAIT FOR IT", "WATCH THE END", "IT ENDS LIKE THIS", "DON'T SCROLL"]
# formats qui explosent : on coupe 1 image AVANT l'explosion (boucle ouverte, la réponse est à la fin)
BURST_TEASERS = ["WAIT FOR IT", "IT'S ABOUT TO BLOW", "DON'T BLINK", "3 SECONDS LEFT"]
TEASER_LEN = 0.9
USE_TEASER = False  # mini hook d'ouverture désactivé pour le moment
BURST_MODES = ("stamps", "twin", "blender", "hunters", "spinners", "chompers")


def add_teaser(page, mp4, at, texts=None, dur=None):
    """Accroche : une seconde du moment le plus fort, avec un texte, puis coupe franche vers le début.
    La fin se fond dans cette même image (texte compris) : la dernière image = la première, boucle parfaite."""
    png = mp4.with_name(mp4.stem + "_teaser.png")
    png.write_bytes(base64.b64decode(page.evaluate("t=>__exp.teaserPng(t)", random.choice(texts or TEASERS)).split(",")[1]))
    out = mp4.with_name(mp4.stem + "_hook.mp4")
    lp = 0.8  # durée du fondu final (même valeur que dans le moteur)
    # l'extrait est lu à part (2e entrée) : pas besoin de garder toute la vidéo en mémoire
    filt = (f"[2:v]setpts=PTS-STARTPTS[tv];[tv][1]overlay=0:0:shortest=1[tvo];"
            f"[2:a]asetpts=PTS-STARTPTS,afade=t=out:st={TEASER_LEN-0.15:.2f}:d=0.15[ta];"
            f"[3]format=rgba,fade=t=in:st={max(0, dur - lp):.3f}:d={lp}:alpha=1[tx];[0:v][tx]overlay=0:0:shortest=1[mv];"
            f"[tvo][ta][mv][0:a]concat=n=2:v=1:a=1[v][au]")
    subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-i", str(mp4), "-loop", "1", "-i", str(png),
                    "-ss", f"{at:.3f}", "-t", f"{TEASER_LEN:.3f}", "-i", str(mp4),
                    "-loop", "1", "-framerate", str(FPS), "-t", f"{dur + 0.5:.3f}", "-i", str(png), "-filter_complex", filt,
                    "-map", "[v]", "-map", "[au]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)], check=True)
    png.unlink()
    out.replace(mp4)


def take_idea(mode):
    """Idée de la communauté pour ce format (ideas.json), créditée dans la vidéo et la légende."""
    if not IDEAS.exists():
        return None
    ideas = json.loads(IDEAS.read_text())
    for it in ideas:
        if not it.get("used") and it.get("mode") == mode and it.get("by"):
            return it
    return None


def mark_idea_used(idea):
    ideas = json.loads(IDEAS.read_text())
    for it in ideas:
        if it == idea:
            it["used"] = True
            break
    IDEAS.write_text(json.dumps(ideas, indent=2, ensure_ascii=False))


def find_seed(page, mode, opts, tries=40):
    best, best_score = None, -1
    seeds = random.sample(range(1, 100000), tries)
    for i, s in enumerate(seeds):
        info = page.evaluate("([m,s,o])=>__exp.stats(m,s,90,o)", [mode, s, opts])
        score = interesting(mode, info)
        if score is not None and score > best_score:
            best, best_score = (s, info), score
        if best_score >= 7 and i >= 7:
            break
    if best is None:
        raise RuntimeError(f"Aucune partie valable trouvée pour {mode}")
    return best


MUSIC_DIR = ROOT / "musiques"
MUSIC_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


def pick_user_music(state):
    """Un morceau du dossier musiques/ (pas le même que les dernières fois). Début du passage à utiliser :
    musiques/debuts.json -> {"mon_morceau.mp3": 45.5}. MUSIC=off pour ne pas en mettre, MUSIC=fichier pour en imposer un."""
    env = os.environ.get("MUSIC", "")
    if env == "off" or not MUSIC_DIR.is_dir():
        return None
    files = sorted(f.name for f in MUSIC_DIR.iterdir() if f.suffix.lower() in MUSIC_EXT)
    if not files:
        return None
    recent = state.setdefault("music_recent", [])
    name = env if env in files else random.choice([f for f in files if f not in recent[-max(1, len(files) // 2):]] or files)
    recent.append(name); del recent[:-30]
    starts = json.loads((MUSIC_DIR / "debuts.json").read_text()) if (MUSIC_DIR / "debuts.json").exists() else {}
    return {"music": str(MUSIC_DIR / name), "music_start": float(starts.get(name, 0))}


def mix_user_music(wav, music, start, marks, dur):
    """Envelope nette/étouffée à partir des repères de la simulation, puis mélange avec les bruitages."""
    opens, cur = [], None
    for t, v in marks:
        if v and cur is None:
            cur = t
        elif not v and cur is not None:
            opens.append((cur, t)); cur = None
    if cur is not None:
        opens.append((cur, dur))
    opens = [(a, max(b, a + 1.0)) for a, b in opens]  # même un passage par 1 seul trou : ~1 s de musique nette
    # montée quasi instantanée (20 ms), retombée douce (150 ms)
    env = "+".join(f"clip((t-{a:.3f})/0.02,0,1)*clip(({b:.3f}-t)/0.15,0,1)" for a, b in opens) or "0"
    E = f"min(1,{env})"
    tmp = wav.with_suffix(".mix.wav")
    filt = (f"[1:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,aresample=44100,aformat=channel_layouts=stereo,asplit[c][m];"
            f"[m]lowpass=f=520,lowpass=f=520,volume=0.62,volume='1-{E}':eval=frame[mm];"
            f"[c]volume=1.25,volume='{E}':eval=frame[cc];"
            f"[0:a]volume=0.75[fx];[fx][mm][cc]amix=inputs=3:normalize=0:duration=first,"
            f"afade=t=out:st={max(0, dur - .8):.3f}:d=0.8,alimiter=limit=0.89")
    subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-i", str(wav), "-ss", f"{start}", "-i", str(music),
                    "-filter_complex", filt, "-ac", "2", "-ar", "44100", str(tmp)], check=True)
    tmp.replace(wav)


def render(page, mode, seed, opts, out_mp4, hue_shift):
    page.evaluate("([m,s,o])=>__exp.start(m,s,o)", [mode, seed, opts])
    tmp_v = out_mp4.with_suffix(".v.mp4")
    vf = ["-vf", f"hue=h={hue_shift}"] if hue_shift else []
    ff = subprocess.Popen(
        [FFMPEG, "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg",
         "-i", "-", *vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", str(tmp_v)],
        stdin=subprocess.PIPE)
    n = 0
    while True:
        r = page.evaluate(f"__exp.frame({FPS})")
        ff.stdin.write(base64.b64decode(r["img"].split(",")[1]))
        n += 1
        if r["done"] or n > FPS * 75:
            break
    ff.stdin.close()
    ff.wait()
    dur = n / FPS
    wav = out_mp4.with_suffix(".wav")
    wav.write_bytes(base64.b64decode(page.evaluate(f"__exp.audio({dur})")))
    if opts.get("music"):  # musique perso : étouffée dans le nid, nette et plus forte quand la bille passe dans les trous
        mix_user_music(wav, opts["music"], opts.get("music_start", 0), page.evaluate("__exp.mix()"), dur)
    subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-i", str(tmp_v), "-i", str(wav), "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out_mp4)], check=True)
    tmp_v.unlink()
    wav.unlink()
    return dur


def captions(mode, ep, opts, info, override=None):
    # Une battle d'actualité remplace le mot-clé, la question et les hashtags (noms des combattants)
    m = dict(MODES[mode], **(override or {}))
    question = m["question"]
    tags = list(dict.fromkeys((override or {}).get("tags", []) + MODES[mode]["tags"]))
    # Les mots-clés recherchés en première ligne (référencement), puis la série et la question
    caption = f"{m['keyword']} | {m['series']} Nº{ep}\n\n{question}\n\n" + " ".join(tags)
    title = f"{m['keyword']} | {m['series']} Nº{ep}"
    return caption, title[:92] + " #shorts"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=list(MODES))
    ap.add_argument("--out", default=str(ROOT / "out"))
    ap.add_argument("--no-state", action="store_true", help="ne pas mettre à jour state.json (essai)")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    state = load_state()
    # Les battles passent uniquement par battles.json : une idée « battle » n'a pas de combattants
    pending = [it for it in (json.loads(IDEAS.read_text()) if IDEAS.exists() else [])
               if not it.get("used") and it.get("mode") in MODES and it.get("mode") != "battle" and it.get("by")]
    battle = None if a.mode and a.mode != "battle" else due_battle(state, forced=a.mode == "battle")
    forced = a.mode or ("battle" if battle else None) or next((it["mode"] for it in pending if it["mode"] not in state["history"][-1:]), None)
    mode = pick_mode(state, forced)
    if mode == "battle":
        if not battle:
            raise SystemExit("Aucune battle à publier dans battles.json (toutes utilisées ou fichier vide)")
        names = [str(f.get("name", "")).strip() for f in battle.get("fighters", [])]
        if not 2 <= len(names) <= 6 or not all(names):
            raise SystemExit(f"Battle « {battle.get('title', '')} » : il faut de 2 à 6 combattants, chacun avec un nom")
    opts = pick_options(mode, state)
    ep = state["episodes"].get(mode, 0) + 1
    opts.update({"ep": ep, "handle": HANDLE, "cta": end_cta(ep, mode)})
    override = None
    if mode == "battle":
        opts["battle"] = {"title": battle.get("title", ""), "fighters": battle["fighters"]}
        opts["hook"] = battle.get("hook") or f"{' vs '.join(names)}. Pick a side before it starts"
        # Appel à l'action propre aux battles (posé après celui par défaut pour ne pas être écrasé)
        opts["cta"] = random.choice(["Who were you rooting for?", "Rematch? Comment below", "Was it fair? Comment"])
        override = {"keyword": battle.get("keyword") or f"{' vs '.join(names)} ball battle simulation",
                    "question": battle.get("question", "Who were you rooting for?"),
                    "tags": battle.get("tags", [])}
    if mode == "fill":
        sh = opts.pop("shape")
        override = {"keyword": random.choice([f"Multiplying balls inside a {sh['e']} (wait for the mosaic wave!)",
                                              f"1 Bounce = 2 Balls: how fast can they fill the {sh['e']}?",
                                              f"1 Ball vs {sh['e']}: watch the colors transform at 100%!"])}
    if mode in ("flagwar", "clubwar"):
        kind = {"gap": "last one inside the circle wins", "sumo": "sumo battle, the ring shrinks", "hp": "every hit hurts"}[opts["kind"]]
        override = {"keyword": f"{'Football clubs' if mode == 'clubwar' else 'Country flags'} battle, {kind}"}
    if mode == "escape":
        override = {"keyword": random.choice([f"1 ball breaks {opts['n']:,} rings to escape",
                                              f"{opts['n']:,} rings vs 1 ball, satisfying escape simulation",
                                              f"Can 1 ball escape {opts['n']:,} rings? Sound on"])}
    if opts.get("fun"):
        override = dict(override or {})
        override["note"] = f"🎵 {opts.pop('fun')}"
    else:
        opts.pop("fun", None)
    idea = None if mode == "battle" else take_idea(mode)
    if idea:
        by = str(idea["by"]).strip()
        by = by if by.startswith("@") else "@" + by
        opts["credit"] = f"Idea by {by}"
        if idea.get("hook"):
            opts["hook"] = idea["hook"]
    t0 = time.time()

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
        page = browser.new_page(viewport={"width": 500, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(ENGINE.as_uri())
        page.evaluate("()=>window.__assetsReady")
        page.evaluate("document.fonts.load('300 40px \"Montserrat\"')")
        page.wait_for_function("document.fonts.check('300 40px \"Montserrat\"')", timeout=20000)
        sig = opts.pop("_sig", None)
        seed, info = find_seed(page, mode, opts, tries=8 if mode == "overflow" else 40)
        if mode == "escape" and info.get("maxrun", 0) >= 150 and random.random() < .4:
            # le chiffre le plus fou de la partie en accroche
            opts["hook"] = random.choice([f"Wait for +{info['maxrun']:,} in ONE shot", f"It breaks {info['maxrun']:,} rings at once. Wait for it"])
            sig["hook"] = opts["hook"]
        hue = random.choice([0, 40, 80, 140, 200, 260]) if MODES[mode]["hue"] else 0
        stamp = time.strftime("%Y%m%d-%H%M")
        mp4 = out / f"subliminal_{stamp}_{mode}_{ep}.mp4"
        # moment montré en accroche : juste avant la fin (le plus spectaculaire), pris dans la durée connue
        teaser_at = round(max(3.0, float(info.get("dur", 20)) * 0.8), 2)
        if mode in BURST_MODES:
            # le teaser montre l'explosion finale
            # explosion à dur - 3,8 s : l'extrait s'arrête une image avant
            teaser_at = round(float(info["dur"]) - 3.8 - TEASER_LEN - 2 / FPS, 3)
        if USE_TEASER:
            opts["teaserAt"] = teaser_at
        dur = render(page, mode, seed, opts, mp4, hue)
        if USE_TEASER and teaser_at + TEASER_LEN < dur - 1:
            add_teaser(page, mp4, teaser_at, BURST_TEASERS if mode in BURST_MODES else None, dur)
            dur += TEASER_LEN
        files = {}
        for plat, h in HANDLES.items():
            dst = mp4.with_name(f"{mp4.stem}_{plat}.mp4")
            platform_version(page, mp4, h, dst, plat)
            files[plat] = dst.name
        browser.close()
        for f in [mp4, *(out / n for n in files.values())]:
            fit_size(f, dur)
        if errors:
            raise RuntimeError("Erreurs dans le moteur : " + "; ".join(errors))

    caption, title = captions(mode, ep, opts, info, override)
    post = {"mode": mode, "episode": ep, "seed": seed, "options": opts, "hue": hue, "duration": round(dur, 1),
            "result": info, "file": mp4.name, "caption": caption, "title": title,
            "files": files, "captions": platform_captions(mode, ep, opts["hook"], override)}
    if idea:
        for k in post["captions"]:
            post["captions"][k] = post["captions"][k].replace("\n\n", f"\n\n{opts['credit']} 💜 Drop yours in the comments.\n\n", 1)
    if opts.get("win"):  # plan de montage CapCut : où la musique est nette / étouffée
        bt = info.get("brk") or []
        net = []
        for a0, b0 in opts["win"]:
            inside = [t for t in bt if a0 - .05 <= t <= b0 + .6]
            if inside:
                net.append([round(inside[0] - .15, 2), round(inside[-1] + .3, 2)])
        fin = [t for t in bt if t >= opts["fin"] - .05]
        if fin:
            net.append([round(fin[0] - .15, 2), round(dur, 2)])
        mm = lambda x: f"{int(x // 60)}:{x % 60:05.2f}"
        lines = ["Chanson : Happy – Pharrell Williams (à ajouter dans CapCut / TikTok)",
                 "Place le début de la chanson à 0:19 (la fin du 1er couplet) au tout début de la vidéo.",
                 "Musique NETTE (balle dans les trous) :"]
        lines += [f"  {mm(x)} → {mm(y)}" for x, y in net]
        lines += ["Tout le reste : effet étouffé / « sous l'eau »."]
        post["capcut"] = {"song": "Happy – Pharrell Williams", "song_start": "0:19", "net": net}
        (out / "montage.txt").write_text("\n".join(lines) + "\n")
    (out / "post.json").write_text(json.dumps(post, indent=2, ensure_ascii=False))

    if not a.no_state:
        if idea:
            mark_idea_used(idea)
        if mode == "battle" and battle:
            mark_battle_used(battle)
            state["battle_day"] = time.strftime("%Y-%m-%d")
        state["history"] = (state["history"] + [mode])[-30:]
        state["episodes"][mode] = ep
        if mode == "escape" and sig:
            state["escape_recent"] = (state.get("escape_recent", []) + [sig])[-40:]
        if mode == "reveal":
            state["words"] = (state["words"] + [opts["secret"]])[-40:]
        STATE.write_text(json.dumps(state, indent=2))
    print(json.dumps({k: post[k] for k in ("mode", "episode", "duration", "file", "result")}, ensure_ascii=False))
    print(f"Terminé en {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
