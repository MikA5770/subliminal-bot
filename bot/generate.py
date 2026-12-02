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
FUN_MODES = {"rings", "escape", "grow", "pendulum", "bricks", "overflow", "fill", "split", "crusher", "press", "grinder",
             "stamps", "twin", "blender", "hunters", "spinners", "chompers"}
# formats abandonnés : les moins likés sur la chaîne (likes pour 100 vues)
DROPPED = {"multiply", "war", "glass", "trail", "flags", "piano", "maze", "reveal", "rings"}  # rings -> remplacé par escape
THEMES = ["night", "dusk", "ocean", "sunset", "mint", "rose", "sky"]
SHAPES = json.loads((Path(__file__).parent / "shapes.json").read_text())


# Désormais : uniquement les vidéos où la balle traverse les trous des cercles. Vider la liste pour revenir à la rotation.
ONLY_MODES = ["escape"]


def pick_mode(state, forced=None):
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
        # ESC_STYLE=silent : pas de mélodie (on ajoute un son tendance dans l'appli) ; cat : chaque cercle cassé fait miaou
        # le côté goofy plaît : par défaut chaque cercle cassé fait le cri d'un animal (par-dessus une musique étouffée/nette)
        style = os.environ.get("ESC_STYLE") or random.choice(["dog", "dog", "cat", "duck", "cow", "pig", "goat", "sheep", "frog"])
        tune = os.environ.get("TUNE") or random.choice(["elise", "ode", "mountain", "turkish", "entertainer", "jingle", "nachtmusik"])
        opts["inst"], opts["mel"] = random.choice(["marimba", "musicbox", "kalimba"]), tune  # pas de piano
        if style == "happy":
            # Calé sur le refrain de « Happy » (160 BPM, une phrase toutes les 6 s) : la vidéo démarre à 0:19 de la chanson,
            # chaque « Because I'm happy » (0:25, 0:31, 0:37) déclenche une grosse traversée, et à 0:43 c'est l'évasion finale.
            # La chanson n'est PAS intégrée : on l'ajoute dans CapCut / TikTok, en étouffant les passages dans le nid.
            opts["bgm"] = 0
            opts["n"] = random.randint(480, 600)
            opts["win"] = [[5.65, 7.8], [11.65, 13.8], [17.65, 19.8]]
            opts["fin"] = 23.65
            opts["hook"] = random.choice(["Turn your sound on. Wait for it...", "One ball. Wait for the chorus", "Sound on. Watch it escape"])
        elif style == "silent":
            opts["bgm"] = 0
            opts["hook"] = "One ball. 1000 rings. Will it escape?"
        else:
            opts["fun"] = TUNES[tune]
        CRIES = {"cat": "MEOW", "dog": "WOOF", "duck": "QUACK", "cow": "MOO", "pig": "OINK", "goat": "MEEH", "sheep": "BAA", "frog": "RIBBIT"}
        if style in CRIES:
            opts["brk"] = style
            cry = CRIES[style]
            opts["fun"] = f"{TUNES[tune]}, and every broken ring goes {cry.lower()}"
            opts["hook"] = random.choice([f"Every ring it breaks goes {cry}", f"1000 rings. 1000 {cry.lower()}s",
                                          f"Turn your sound on. Every ring is a {style}"])
    if mode in ("piano", "pendulum"):
        opts["mel"] = random.choice([x for x in MELODIES if x != "run"])
    elif mode == "glass":
        opts["inst"] = random.choice(["glass", "musicbox", "kalimba"])
        opts["mel"] = random.choice([x for x in MELODIES if x not in ("run", "canon")])
    else:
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
        seed, info = find_seed(page, mode, opts, tries=8 if mode == "overflow" else 40)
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
        if mode == "reveal":
            state["words"] = (state["words"] + [opts["secret"]])[-40:]
        STATE.write_text(json.dumps(state, indent=2))
    print(json.dumps({k: post[k] for k in ("mode", "episode", "duration", "file", "result")}, ensure_ascii=False))
    print(f"Terminé en {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
