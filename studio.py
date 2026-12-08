"""
STORY STUDIO - kantor virtual AI gratis untuk Page Facebook luar negeri (bahasa Inggris)

Meniru cara kerja bot Bumi Terkini & YH Short Misteri, tapi untuk penonton luar negeri:
  NICHE=karma   -> kisah karma / revenge (Page "Karma Never Misses")
  NICHE=creepy  -> cerita horor / creepy pendek

Karyawan AI:
  1. Perencana  (Gemini)          -> memilih ide kisah baru
  2. Penulis    (Gemini)          -> menulis naskah, adegan, caption (bahasa Inggris)
  3. Pemeriksa  (Gemini)          -> QC naskah, minta revisi kalau perlu
  4. Ilustrator (Cloudflare FLUX) -> membuat gambar tiap adegan (comic book / sinematik / dll)
  5. Narator    (Gemini TTS, cadangan edge-tts) -> membacakan kisah
  6. Editor     (ffmpeg)          -> merakit video vertikal + subtitle (tema hijau zamrud + emas)
  7. Pengunggah (Facebook API)    -> memposting Reels ke Page

Mode (diatur dari GitHub Actions):
  MODE=uji      -> hanya membuat video, TIDAK diposting (untuk dicek dulu)
  MODE=posting  -> membuat video lalu langsung memposting ke Page
"""

import asyncio
import base64
import difflib
import glob
import json
import math
import os
import random
import re
import subprocess
import sys
import textwrap
import time

import requests
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- pengaturan
MODE = os.environ.get("MODE", "uji").strip().lower()
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
CF_ACCOUNT = os.environ.get("CF_ACCOUNT_ID", "").strip()
CF_TOKEN = os.environ.get("CF_API_TOKEN", "").strip()
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
FB_TOKEN = os.environ.get("FB_PAGE_TOKEN", "").strip()

# NICHE: "karma" (kisah karma/revenge, bawaan) atau "creepy" (horor pendek)
NICHE = (os.environ.get("NICHE", "").strip().lower() or "karma")
if NICHE not in ("karma", "creepy"):
    NICHE = "karma"
RIWAYAT = f"riwayat_{NICHE}.json"

NAMA_PAGE = os.environ.get("NAMA_PAGE", "").strip()
WATERMARK = os.environ.get("WATERMARK", "").strip()  # teks tambahan (opsional)
LOGO = os.environ.get("LOGO", "").strip() or f"logo_{NICHE}.png"  # logo di tengah bagian atas


def cari_logo():
    """Cari file logo walau namanya sedikit berbeda (Logo_Karma.PNG, logo_karma (1).png, dll)."""
    if os.path.exists(LOGO):
        return LOGO
    induk = os.path.splitext(os.path.basename(LOGO))[0].lower()  # mis. "logo_karma"
    calon = []
    for nama in os.listdir("."):
        n = nama.lower()
        if not n.endswith((".png", ".jpg", ".jpeg", ".webp")) or not n.startswith(induk):
            continue
        sisa = n[len(induk):]
        if sisa[:1] in ("_", "-") and sisa[1:2].isalpha():
            continue
        calon.append(nama)
    calon.sort()
    return calon[0] if calon else None


# ---------------------------------------------------------------- TEMA WARNA
# Hijau zamrud + emas. Ganti angka (R, G, B) di sini kalau mau warna lain.
EMAS = (226, 184, 72)            # bingkai, label episode, kata yang sedang diucapkan
EMAS_TERANG = (245, 214, 125)    # judul pada tata letak bingkai
ZAMRUD_GELAP = (4, 52, 40)       # kotak judul & kotak subtitle
TEKS_LABEL = (6, 40, 30)         # tulisan di dalam label emas
PIL_LOGO = (250, 244, 222)       # "pil" krem di belakang logo
GARIS_EMAS = True                # garis tipis emas di tepi kotak judul
WARNA_LATAR = [                  # latar polos tiap adegan (tata letak bingkai)
    (6, 78, 59), (4, 66, 52), (10, 90, 68), (5, 58, 46),
    (12, 84, 64), (3, 70, 55), (8, 62, 50),
]
if NICHE == "creepy":
    WARNA_LATAR = [
        (3, 34, 27), (2, 28, 22), (5, 40, 31), (2, 24, 20),
        (4, 36, 29), (3, 30, 24), (6, 42, 33),
    ]


# TATA LETAK: "bingkai" (bingkai emas + judul serif di tengah atas) atau
# "kotak" (label emas + judul dalam kotak di kiri atas, subtitle dalam kotak huruf kapital).
# Bawaan: karma = bingkai, creepy = kotak. Atur lewat variabel TATA_LETAK_KARMA / TATA_LETAK_CREEPY.
TATA_LETAK = (os.environ.get("TATA_LETAK", "").strip().lower()
              or ("kotak" if NICHE == "creepy" else "bingkai"))
if TATA_LETAK not in ("bingkai", "kotak"):
    TATA_LETAK = "bingkai"
# Teks besar di tengah layar pada 3 detik pertama. Bawaan MATI (menutupi gambar).
# Nyalakan dengan variabel HOOK_TENGAH_KARMA / HOOK_TENGAH_CREEPY = ya
HOOK_TENGAH = os.environ.get("HOOK_TENGAH", "").strip().lower() in ("ya", "yes", "1", "true", "on")


def ass_warna(rgb, alpha=0):
    """Warna (R,G,B) -> format subtitle ASS &HAABBGGRR."""
    r, g, b = rgb
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


# Mesin suara: auto = coba Gemini TTS (lebih ekspresif), kalau gagal pakai edge-tts
MESIN_SUARA = os.environ.get("MESIN_SUARA", "auto").strip().lower() or "auto"
SUARA_GEMINI = (os.environ.get("SUARA_GEMINI", "").strip()
                or ("Charon" if NICHE == "creepy" else "Orus"))  # narator pria
MODEL_SUARA = [
    m.strip()
    for m in (os.environ.get("MODEL_SUARA", "").strip() or
              "gemini-3.8-flash-tts,gemini-3.1-flash-tts-preview,gemini-2.5-flash-preview-tts"
              ).split(",")
    if m.strip()
]
SUARA = os.environ.get("SUARA", "").strip() or "en-US-ChristopherNeural"  # cadangan edge-tts (pria)

# Model Gemini dicoba berurutan; yang pertama berhasil dipakai.
MODEL_GEMINI = [
    m.strip()
    for m in os.environ.get(
        "MODEL_GEMINI",
        "gemini-3.8-flash,gemini-flash-latest,gemini-3.5-flash-lite,gemini-flash-lite-latest,"
        "gemini-3.6-flash,gemma-4-26b-a4b-it",
    ).split(",")
    if m.strip()
]
MODEL_WHISPER = os.environ.get("MODEL_WHISPER", "").strip() or "base.en"
MODEL_GAMBAR = os.environ.get("MODEL_GAMBAR", "@cf/black-forest-labs/flux-1-schnell")

FOLDER = "hasil"
# Target durasi video (detik). Atur lewat variabel GitHub DURASI_DETIK_KARMA / DURASI_DETIK_CREEPY (30-180).
try:
    DURASI = int(os.environ.get("DURASI_DETIK", "").strip() or 75)
except ValueError:
    DURASI = 75
DURASI = max(30, min(DURASI, 180))
# narasi bahasa Inggris dibaca sekitar 2,4-2,7 kata per detik
KATA_MIN, KATA_MAKS = round(DURASI * 2.3), round(DURASI * 2.6)
ADEGAN_MIN = max(3, min(round(DURASI / 10), 12))
ADEGAN_MAKS = ADEGAN_MIN + 1
TEKS_DURASI = f"Total narration {KATA_MIN}-{KATA_MAKS} words (about {DURASI} seconds when read aloud)"
TEKS_ADEGAN = f"{ADEGAN_MIN} or {ADEGAN_MAKS} scenes"
W, H = 1080, 1920          # ukuran video vertikal Reels
FPS = 30
UKURAN_GAMBAR = 1000        # gambar ilustrasi persegi di tengah layar (tata letak bingkai)

# GAYA VISUAL: komik (comic book), sinematik, ilustrasi, miniatur.
# Bawaan: karma = komik, creepy = sinematik. Atur lewat variabel GAYA_VISUAL_KARMA / GAYA_VISUAL_CREEPY.
GAYA_VISUAL = (os.environ.get("GAYA_VISUAL", "").strip().lower()
               or ("sinematik" if NICHE == "creepy" else "komik"))
if GAYA_VISUAL not in ("komik", "sinematik", "ilustrasi", "miniatur"):
    GAYA_VISUAL = "komik"
LAYAR_PENUH = True  # semua gaya memakai tata letak layar penuh (gambar memenuhi layar)
# Gambar berganti sekitar tiap 8 detik untuk gaya komik & sinematik.
# (Dulu tiap 5 detik = 16 gambar per video: jatah gratis Cloudflare habis sebelum posting terakhir hari itu.)
if GAYA_VISUAL in ("komik", "sinematik"):
    ADEGAN_MIN = max(6, min(round(DURASI / 8), 12))
    ADEGAN_MAKS = ADEGAN_MIN + 1
    TEKS_ADEGAN = (f"{ADEGAN_MIN} or {ADEGAN_MAKS} scenes (the picture changes every scene, "
                   "so keep each scene to 1-2 sentences)")
KOMPOSISI = ("vertical portrait composition, main subject and characters placed in the CENTER of the image, "
             "important details in the middle third, ")

AMAN = "no blood, no gore, no weapons, no nudity, no text, no letters, no speech bubbles, no watermark"
if GAYA_VISUAL == "komik":
    if NICHE == "creepy":
        GAYA_GAMBAR = ("American horror comic book art, bold black ink outlines, halftone dot shading, "
                       "dramatic shadows, eerie green and sickly yellow lighting, suburban American setting, "
                       "expressive frightened faces, dark but clearly visible, " + AMAN)
    else:
        GAYA_GAMBAR = ("modern American comic book art, bold black ink outlines, cel shading, halftone texture, "
                       "vibrant saturated colors, dramatic lighting, expressive faces with strong emotions, "
                       "everyday American setting (suburban house, office, diner, wedding hall, courtroom), "
                       + AMAN)
    TOKOH = ("all characters are COMIC BOOK characters. Repeat the SAME exact description of each character in "
             "every prompt_gambar (example: \"a tall blonde woman in a red blazer\", "
             "\"a smug man with slicked-back black hair and a grey suit\").")
elif GAYA_VISUAL == "sinematik":
    if NICHE == "creepy":
        GAYA_GAMBAR = ("cinematic 2D anime-style illustration, rich colors, dramatic moody lighting, "
                       "eerie blue or green glow, full moon, fog, painterly detailed background, "
                       "American or European setting (old farmhouse, motel, forest road, empty hospital, "
                       "small town at night), expressive scared characters, dark but clearly visible, " + AMAN)
    else:
        GAYA_GAMBAR = ("cinematic 2D anime-style illustration, rich vibrant colors, warm dramatic lighting, "
                       "painterly detailed background, American setting, expressive emotional characters, " + AMAN)
    TOKOH = ("all characters are cinematic anime ILLUSTRATION characters. Repeat the SAME exact description of "
             "each character in every prompt_gambar (example: \"a young woman with long red hair and a green coat\").")
elif GAYA_VISUAL == "ilustrasi":
    GAYA_GAMBAR = ("cozy hand-drawn digital illustration, detailed storybook style, clean outlines, "
                   + ("night scene with cool blue shadows and a mysterious shadow figure, still well lit, "
                      if NICHE == "creepy" else "warm earthy palette, soft daylight, ")
                   + "expressive cartoon characters, " + AMAN)
    TOKOH = ("all characters are warm storybook ILLUSTRATION characters with consistent features in every scene "
             "(example: \"the husband wears a blue flannel shirt and glasses\").")
else:  # miniatur
    GAYA_GAMBAR = ("tiny miniature diorama, tilt-shift photography, handmade clay figurines, detailed miniature props, "
                   + ("spooky American house at night but clearly lit, shadow figure in the background, "
                      if NICHE == "creepy" else "American suburban home, soft warm lighting, bright colors, ")
                   + "shallow depth of field, high detail, " + AMAN)
    TOKOH = ("all characters are MINIATURE CLAY FIGURINES with consistent features in every scene "
             "(example: \"the mother figurine wears a yellow cardigan\").")
if NICHE == "creepy":
    TOKOH += " Characters show fear or shock; add a creepy element (shadow, glowing eyes, half-open door)."


def log(pesan):
    print(pesan, flush=True)


def wajib(nama, nilai):
    if not nilai:
        sys.exit(f"[GAGAL] Secret {nama} belum diisi di GitHub (Settings > Secrets > Actions).")


# ---------------------------------------------------------------- Gemini
# Kunci dikirim lewat header: cocok untuk format lama (AIza...) maupun baru (AQ....)
KEPALA_GEMINI = {"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"}
_model_aktif = None


def tanya_gemini(perintah, json_mode=True, suhu=0.9):
    """Kirim perintah ke Gemini, kembalikan teks (atau dict jika json_mode).
    Kalau satu model habis kuota / sudah dipensiunkan, otomatis pindah ke model lain."""
    global _model_aktif
    daftar = list(MODEL_GEMINI)
    if _model_aktif in daftar:
        daftar.remove(_model_aktif)
        daftar.insert(0, _model_aktif)
    catatan = []
    for model in daftar:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )
        body = {
            "contents": [{"role": "user", "parts": [{"text": perintah}]}],
            "generationConfig": {"temperature": suhu},
        }
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        for percobaan in range(3):
            try:
                # batas tunggu 60 detik: kalau server Gemini macet, cepat pindah ke model lain
                r = requests.post(url, json=body, headers=KEPALA_GEMINI, timeout=60)
            except requests.RequestException as e:
                log(f"  Model {model} tidak menjawab ({type(e).__name__}), pindah ke model lain...")
                catatan.append(f"{model}: koneksi gagal ({e})")
                break
            if r.status_code == 200:
                data = r.json()
                try:
                    teks = data["candidates"][0]["content"]["parts"][0]["text"]
                except (KeyError, IndexError):
                    catatan.append(f"{model}: jawaban kosong")
                    time.sleep(3)
                    continue
                if not json_mode:
                    _model_aktif = model
                    return teks.strip()
                try:
                    hasil = json.loads(teks)
                except json.JSONDecodeError:
                    # kadang ada teks/JSON tambahan di belakang: ambil objek JSON pertama saja
                    awal = teks.find("{")
                    try:
                        hasil, _ = json.JSONDecoder().raw_decode(teks[awal:]) if awal >= 0 else (None, 0)
                    except json.JSONDecodeError:
                        hasil = None
                    if not isinstance(hasil, dict):
                        catatan.append(f"{model}: jawaban bukan JSON")
                        continue
                if _model_aktif != model:
                    log(f"  (memakai model {model})")
                _model_aktif = model
                return hasil
            pesan = r.text[:400]
            if r.status_code == 429:
                if "PerDay" in pesan or "per day" in pesan.lower() or percobaan >= 1:
                    log(f"  Kuota model {model} habis, pindah ke model lain...")
                    catatan.append(f"{model}: kuota habis (429)")
                    break
                log(f"  Model {model} sedang dibatasi, tunggu 30 detik...")
                time.sleep(30)
                continue
            if r.status_code in (500, 503):
                if percobaan >= 1:
                    log(f"  Model {model} masih sibuk ({r.status_code}), pindah ke model lain...")
                    catatan.append(f"{model}: sibuk ({r.status_code})")
                    break
                log(f"  Server Gemini sibuk ({r.status_code}), tunggu 10 detik...")
                time.sleep(10)
                continue
            if r.status_code in (401, 403) and ("API key" in pesan or "UNAUTHENTICATED" in pesan
                                                 or "ACCESS_TOKEN" in pesan or "PERMISSION" in pesan):
                sys.exit("[GAGAL] Kunci Gemini ditolak. Pastikan secret GEMINI_API_KEY"
                         + ("_CREEPY (atau GEMINI_API_KEY)" if NICHE == "creepy" else "")
                         + " berisi kunci lengkap dari AI Studio (boleh diawali AIza... atau AQ.). "
                         f"Detail: {pesan[:300]}")
            if r.status_code == 400 and json_mode and "responseMimeType" in body["generationConfig"]:
                # sebagian model (mis. Gemma) tidak mendukung mode JSON: ulangi tanpa itu
                body["generationConfig"].pop("responseMimeType")
                continue
            # 404 = model sudah tidak ada, 400/403 = tidak boleh dipakai
            log(f"  Model {model} tidak tersedia ({r.status_code}), coba model lain...")
            catatan.append(f"{model}: {r.status_code}")
            break
    if all("kuota habis" in c for c in catatan if c.split(":")[0]):
        sys.exit("[GAGAL] Kuota gratis Gemini hari ini sudah habis untuk semua model. "
                 "Kuota biasanya pulih sekitar jam 14.00-15.00 WIB. Detail: " + " | ".join(catatan))
    sys.exit("[GAGAL] Gemini tidak menjawab. Detail: " + " | ".join(catatan))


# ---------------------------------------------------------------- Karyawan 1-3
def baca_riwayat():
    if os.path.exists(RIWAYAT):
        with open(RIWAYAT, encoding="utf-8") as f:
            return json.load(f)
    return []


TEMA_KARMA = [
    "a cheating husband who leaves his wife for someone richer, then loses everything",
    "an arrogant boss who humiliates a cleaner who turns out to be the new company owner",
    "a greedy sibling who steals the family inheritance and gets exposed at the will reading",
    "a mother-in-law who tries to ruin her son's wedding and her plan backfires",
    "a rich customer who mocks a waitress who later becomes the judge in her lawsuit",
    "a bully from high school who meets his former victim at a job interview",
    "a landlord who unfairly evicts an elderly tenant and faces the consequences",
    "a friend who steals a business idea and gets caught on camera",
    "a spoiled daughter who abandons her parents and later needs their help",
    "an entitled neighbor who keeps causing trouble until the HOA meeting goes wrong for her",
    "a fiancé who only wanted money and is exposed by a secret test",
    "a coworker who takes credit for someone else's work during a big presentation",
    "a son who puts his father in a nursing home to take the house, then learns the truth",
    "a stranger who is kind to a homeless man who turns out to be a millionaire",
]

TEMA_CREEPY = [
    "a night-shift gas station clerk who serves the same customer every night at 3:33 AM",
    "a babysitter who hears the baby monitor whispering her name",
    "a delivery driver sent to an address that burned down years ago",
    "a new tenant who finds a door in the basement that is not on the floor plan",
    "a truck driver who keeps passing the same hitchhiker on an empty highway",
    "a security guard who watches himself walk past on the CCTV",
    "a woman who receives voicemails from her own phone number",
    "a family whose smart doorbell records a visitor every night that nobody can see",
    "a camper who hears someone calling for help in a voice that sounds exactly like his friend",
    "an old photo in a thrift-store frame that changes a little every day",
    "a motel guest told never to open the door after midnight, no matter who knocks",
    "a nurse on the night shift who gets calls from a room that has been empty for years",
    "a kid who says his new imaginary friend lives in the attic",
    "a small town where everyone stays inside on one specific night every year",
]


def karyawan_perencana(riwayat):
    log("\n[1] PERENCANA: mencari ide kisah...")
    judul_lama = [r.get("judul", "") for r in riwayat[-40:]]
    if NICHE == "creepy":
        tema = random.choice(TEMA_CREEPY)
        perintah = f"""You plan content for an English-language Facebook Page of SHORT CREEPY / HORROR stories
for viewers in the USA, UK, Canada and Australia.
Create ONE new fictional story idea for a vertical Reels video of about {DURASI} seconds.
Today's theme direction: {tema}.

Rules:
- Everyday setting familiar to Western viewers (gas stations, motels, suburbs, night shifts, road trips, apartments).
- Builds suspense and goosebumps, with a shocking twist at the end.
- Scary through atmosphere and tension, NOT through blood or violence. No gore, no injuries, no suicide, no harm to children.
- No real people, real brands or specific real places. Do not claim it is a true story.
- Must not resemble these titles already made: {json.dumps(judul_lama, ensure_ascii=False)}

Answer JSON: {{"judul": "title in English", "ringkasan": "3-4 sentences of plot up to the twist", "twist": "1 sentence"}}"""
    else:
        tema = random.choice(TEMA_KARMA)
        perintah = f"""You plan content for an English-language Facebook Page of KARMA / INSTANT JUSTICE stories
for viewers in the USA, UK, Canada and Australia.
Create ONE new fictional story idea for a vertical Reels video of about {DURASI} seconds.
Today's theme direction: {tema}.

Rules:
- Everyday family, workplace or relationship drama familiar to Western viewers.
- A clear villain who treats someone badly, rising tension, and a deeply satisfying karma payoff / plot twist at the end.
- Justice comes through consequences, truth being revealed or the law, NOT through physical violence or revenge crimes.
- No graphic violence, no sexual content, no hate toward any group. No real people, real brands or real places.
- Do not claim it is a true story.
- Must not resemble these titles already made: {json.dumps(judul_lama, ensure_ascii=False)}

Answer JSON: {{"judul": "title in English", "ringkasan": "3-4 sentences of plot up to the twist", "pelajaran": "1 sentence lesson"}}"""
    ide = tanya_gemini(perintah)
    log(f"  Ide: {ide.get('judul')}")
    return ide


def karyawan_penulis(ide, catatan_revisi=None):
    log("\n[2] PENULIS: menulis naskah..." + (" (revisi)" if catatan_revisi else ""))
    revisi = ""
    if catatan_revisi:
        revisi = f"\nThis is a revision. Fix it according to the reviewer's notes: {catatan_revisi}\n"
    if NICHE == "creepy":
        gaya = ("a first-person (\"I\") creepy narration in natural spoken American English, suspenseful and gripping "
                "until the very last second")
        penutup = ("The last scene has the shocking twist, then a light call to comment "
                   "(example: \"Would you have opened that door?\").")
        aman = ("Scary through atmosphere; NO blood, injuries, gore, violence, suicide or harm to children. "
                "The FIRST scene must be the most eye-catching and intriguing.")
        tag = "4-6 relevant English hashtags (example: #creepystory #horrorstory #scarystories)"
    else:
        gaya = ("a third-person storytelling narration in natural spoken American English, emotional and dramatic, "
                "that makes viewers feel anger at the villain and satisfaction at the ending")
        penutup = ("The last scene has the karma payoff / twist and a short lesson, then a light call to comment "
                   "(example: \"What would you have done in her place?\").")
        aman = "No physical violence, no sexual content, no hate speech."
        tag = "4-6 relevant English hashtags (example: #karma #instantkarma #storytime)"
    perintah = f"""You write scripts for Facebook Reels: {gaya}.
Write the script based on this idea:
{json.dumps(ide, ensure_ascii=False)}
{revisi}
Script rules:
- {TEKS_DURASI}.
- The opening sentence (hook) must instantly create curiosity, max 12 words.
- hook_layar: 3-6 word on-screen teaser for the first 3 seconds (only shown if enabled). No fake clickbait.
- Split into {TEKS_ADEGAN}. Short, simple sentences that are easy to read aloud. Spell out numbers as words.
- {penutup}
- {aman}
- For each scene write prompt_gambar in ENGLISH: a short visual description (who, doing what, where),
  {TOKOH}
  Mention the characters' expressions/emotions. Never ask for text, signs or letters in the image.
- Facebook caption: 2-3 sentences that spark curiosity + a question to invite comments. No fake clickbait.
- {tag}.

Answer JSON:
{{"judul": "short title, max 7 words", "hook_layar": "...", "adegan": [{{"narasi": "...", "prompt_gambar": "..."}}],
  "caption": "...", "hashtag": ["#...", "#..."]}}"""
    return tanya_gemini(perintah)


def karyawan_pemeriksa(naskah):
    log("\n[3] PEMERIKSA: mengecek kualitas naskah...")
    jenis = "karma / instant justice stories" if NICHE == "karma" else "short creepy / horror stories"
    perintah = f"""You are the quality-control editor for an English Facebook Page of {jenis}
aimed at viewers in the USA, UK, Canada and Australia. Review this script carefully:
{json.dumps(naskah, ensure_ascii=False)}

Check:
1. Natural, correct spoken English that sounds native, easy to read aloud, no awkward sentences.
2. The plot makes sense, the hook is strong, the twist is clear{", the karma payoff feels satisfying" if NICHE == "karma" else ", the mood is tense and creepy"}.
3. Total narration length {KATA_MIN - 15}-{KATA_MAKS + 15} words, {ADEGAN_MIN}-{ADEGAN_MAKS} scenes.
4. Monetization-safe: no graphic violence, blood/injuries, suicide, sexual content, hate speech,
   harm to children, or misleading medical/legal claims.
5. Does not claim to be a true story, uses no real people or brands.
6. The caption is not deceptive clickbait.
7. Every prompt_gambar is in English and does not ask for text inside the image.

Answer JSON: {{"lolos": true/false, "skor": 1-10, "catatan": "what must be fixed (empty if it passes)"}}
Give lolos=true only if skor >= 7 and there are no safety problems."""
    hasil = tanya_gemini(perintah, suhu=0.2)
    log(f"  Skor: {hasil.get('skor')} | Lolos: {hasil.get('lolos')} | {hasil.get('catatan', '')}")
    return hasil


# ---------------------------------------------------------------- Karyawan 4
GAYA_GAMBAR_CADANGAN = {
    "komik": "simple comic book illustration, bold outlines, flat colors, no text",
    "sinematik": "colorful 2D anime illustration, dramatic lighting, detailed background, no text",
    "ilustrasi": "warm hand-drawn storybook illustration, soft colors, simple clean outlines, no text",
    "miniatur": "miniature diorama with small clay figurines, tilt-shift, soft lighting, colorful, no text",
}[GAYA_VISUAL]


def _minta_gambar(prompt, path, gaya=None):
    """Satu permintaan ke Cloudflare. Mengembalikan 'ok', 'tolak' (dianggap tidak aman) atau 'gagal'."""
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/{MODEL_GAMBAR}"
    gaya = GAYA_GAMBAR if gaya is None else gaya
    teks = f"{prompt}. Style: {gaya}" if gaya else prompt
    if LAYAR_PENUH:
        teks = KOMPOSISI + teks
    body = {"prompt": teks[:2000], "steps": 4}
    try:
        r = requests.post(url, headers={"Authorization": f"Bearer {CF_TOKEN}"}, json=body, timeout=120)
    except requests.RequestException as e:
        log(f"  Koneksi Cloudflare gagal: {e}")
        return "gagal"
    if r.status_code == 200:
        if r.headers.get("content-type", "").startswith("image/"):
            data = r.content
        else:
            data = base64.b64decode(r.json().get("result", {})["image"])
        with open(path, "wb") as f:
            f.write(data)
        return "ok"
    if r.status_code == 429 and "daily free allocation" in r.text:
        return "kuota"
    if r.status_code in (401, 403):
        sys.exit("[GAGAL] Token/Account ID Cloudflare salah, atau kuota gratis habis hari ini.")
    if "NSFW" in r.text or "3030" in r.text or "8007" in r.text:
        log(f"  Ditolak filter: {r.text[:160]}")
        return "tolak"
    log(f"  Cloudflare error {r.status_code}: {r.text[:200]}")
    return "gagal"


def gambar_cadangan(path):
    """Kalau semua usaha gagal: gambar polos lembut, supaya video tetap jadi."""
    img = Image.new("RGB", (1024, 1024), (250, 240, 225))
    d = ImageDraw.Draw(img)
    d.ellipse([462, 300, 562, 400], outline=(0, 0, 0), width=10)          # kepala
    d.line([512, 400, 512, 620], fill=(0, 0, 0), width=10)                # badan
    d.line([512, 460, 420, 560], fill=(0, 0, 0), width=10)                # tangan
    d.line([512, 460, 604, 560], fill=(0, 0, 0), width=10)
    d.line([512, 620, 440, 760], fill=(0, 0, 0), width=10)                # kaki
    d.line([512, 620, 584, 760], fill=(0, 0, 0), width=10)
    img.save(path)


GAMBAR_CADANGAN_DIPAKAI = 0
GAMBAR_JADI = []          # gambar AI yang sudah berhasil dibuat untuk video ini
MIN_GAMBAR_ULANG = 4      # kalau jatah habis di tengah video, minimal sekian gambar jadi boleh dipakai ulang
GAMBAR_JADI_ULANG = []


def karyawan_ilustrator(prompt, path):
    global GAMBAR_CADANGAN_DIPAKAI
    if NICHE == "creepy":
        aman = "a scared person in a dim hallway looking at a half-open door, a shadow behind it, spooky mood"
    else:
        aman = "a thoughtful person standing by a window in a cozy American living room, emotional mood"
    percobaan = [
        (prompt, GAYA_GAMBAR, "gaya utama"),
        (prompt, GAYA_GAMBAR_CADANGAN, "gaya cadangan"),
        (aman, GAYA_GAMBAR_CADANGAN, "adegan umum"),
    ]
    for p, gaya, label in percobaan:
        hasil = _minta_gambar(p, path, gaya)
        if hasil == "ok":
            if label != "gaya utama":
                log(f"  (gambar dibuat dengan {label})")
            GAMBAR_JADI.append(path)
            return
        if hasil == "kuota":
            if len(GAMBAR_JADI) >= MIN_GAMBAR_ULANG:
                # Jatah habis di tengah video: pakai ulang gambar yang sudah jadi supaya tetap bisa posting.
                import shutil
                sumber = GAMBAR_JADI[len(GAMBAR_JADI_ULANG) % len(GAMBAR_JADI)]
                GAMBAR_JADI_ULANG.append(path)
                shutil.copyfile(sumber, path)
                log(f"  Jatah gambar Cloudflare habis, adegan ini memakai ulang {os.path.basename(sumber)}.")
                return
            sys.exit("[BERHENTI] Jatah gambar gratis Cloudflare hari ini sudah habis "
                     "(pulih tiap jam 07.00 WIB). Tidak ada yang diposting.")
        if hasil == "gagal":
            time.sleep(5)
    GAMBAR_CADANGAN_DIPAKAI += 1
    log("  [PERINGATAN] Semua percobaan gambar gagal, memakai gambar polos cadangan.")
    gambar_cadangan(path)


# ---------------------------------------------------------------- Karyawan 5
# Arahan gaya baca. Bawaan: KOSONG, karena model TTS Gemini terbaru sering ikut
# membacakan arahan. Karakter suara cukup diatur lewat SUARA_GEMINI.
# Variabel GAYA_SUARA sengaja DIABAIKAN: arahan apa pun bisa ikut dibacakan narator.
GAYA_BACA = ""


def perkiraan_detik(teks):
    """Perkiraan lama narasi dibaca pelan: sekitar 2,2 kata per detik."""
    return len(teks.split()) / 2.4


def tts_gemini(teks, path_wav):
    """Suara ekspresif dari Gemini TTS (gratis, kuota harian terbatas). True jika berhasil."""
    # percobaan 1: dengan arahan gaya; percobaan 2: teks polos (kalau arahan ikut terbaca)
    pilihan = (True, False) if GAYA_BACA else (False,)
    for pakai_gaya in pilihan:
        hasil = _tts_gemini_sekali(teks, path_wav, pakai_gaya)
        if hasil == "ok":
            return True
        if hasil != "kepanjangan":
            return False
    return False


def tts_gemini_polos(teks, path_wav):
    return _tts_gemini_sekali(teks, path_wav, False) == "ok"


def _tts_gemini_sekali(teks, path_wav, pakai_gaya):
    isi = f"{GAYA_BACA}\n{teks}" if pakai_gaya else teks
    for model in MODEL_SUARA:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )
        body = {
            "contents": [{"parts": [{"text": isi}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": SUARA_GEMINI}}
                },
            },
        }
        for percobaan in range(2):
            try:
                r = requests.post(url, json=body, headers=KEPALA_GEMINI, timeout=300)
            except requests.RequestException as e:
                log(f"  Gemini TTS koneksi gagal: {e}")
                time.sleep(5)
                continue
            if r.status_code == 200:
                try:
                    bagian = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                except (KeyError, IndexError):
                    log(f"  Gemini TTS ({model}) tidak mengirim audio.")
                    break
                pcm = base64.b64decode(bagian["data"])
                rate = 24000
                cocok = re.search(r"rate=(\d+)", bagian.get("mimeType", ""))
                if cocok:
                    rate = int(cocok.group(1))
                mentah = path_wav + ".pcm"
                with open(mentah, "wb") as f:
                    f.write(pcm)
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(rate),
                     "-ac", "1", "-i", mentah, path_wav],
                    check=True,
                )
                os.remove(mentah)
                lama = durasi(path_wav)
                batas_atas = perkiraan_detik(teks) * 1.25 + 3
                if lama > batas_atas:
                    log(f"  Audio {lama:.0f} dtk, terlalu panjang (maks {batas_atas:.0f}): "
                        "kemungkinan arahan ikut terbaca. Ulangi tanpa arahan gaya.")
                    return "kepanjangan"
                if lama > 10:
                    log(f"  Suara dari Gemini TTS ({model}, suara {SUARA_GEMINI}).")
                    return "ok"
                log("  Audio Gemini terlalu pendek, coba lagi...")
                continue
            if r.status_code == 429:
                log(f"  Kuota Gemini TTS ({model}) habis/sibuk.")
                break
            if r.status_code in (500, 503):
                time.sleep(15)
                continue
            log(f"  Gemini TTS ({model}) tidak tersedia: {r.status_code}")
            break
    return "gagal"


async def _tts_edge(teks, path):
    import edge_tts

    await edge_tts.Communicate(teks, SUARA, rate="-6%", pitch="-2Hz").save(path)


def tts_edge(teks, path_wav):
    mp3 = path_wav.replace(".wav", "_edge.mp3")
    for percobaan in range(3):
        try:
            asyncio.run(_tts_edge(teks, mp3))
            if os.path.getsize(mp3) > 1000:
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", mp3, "-ar", "24000",
                     "-ac", "1", path_wav],
                    check=True,
                )
                log(f"  Suara dari edge-tts ({SUARA}).")
                return True
        except Exception as e:  # noqa: BLE001
            log(f"  edge-tts gagal ({e}), coba lagi...")
            time.sleep(4)
    return False


def rapikan_suara(path_wav, jumlah_kata):
    """Buang bunyi aneh di ujung rekaman, perlambat kalau terlalu cepat, beri fade-out halus."""
    import wave

    import numpy as np

    with wave.open(path_wav) as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    langkah = int(sr * 0.02)
    n = len(x) // langkah
    if n < 10:
        return
    rms = np.sqrt((x[: n * langkah].reshape(n, langkah) ** 2).mean(axis=1))
    bunyi = rms > max(0.01, rms.max() * 0.03)
    # tutup celah sunyi yang sangat pendek (<= 60 ms) supaya satu bunyi tidak terpecah
    i = 0
    while i < n:
        if not bunyi[i]:
            j = i
            while j < n and not bunyi[j]:
                j += 1
            if 0 < i and j < n and j - i <= 3:
                bunyi[i:j] = True
            i = j
        else:
            i += 1

    # potong sunyi di awal
    awal = int(np.argmax(bunyi))
    awal = max(awal - 5, 0)
    # buang "bunyi pendek" di ujung yang terpisah oleh jeda (artefak TTS), maksimal 2 kali
    akhir = n
    for _ in range(2):
        idx = np.where(bunyi[:akhir])[0]
        if len(idx) == 0:
            break
        ujung = idx[-1] + 1
        mulai_ekor = ujung
        while mulai_ekor > 0 and bunyi[mulai_ekor - 1]:
            mulai_ekor -= 1
        panjang_ekor = (ujung - mulai_ekor) * 0.02
        jeda = 0
        j = mulai_ekor - 1
        while j >= 0 and not bunyi[j]:
            jeda += 1
            j -= 1
        ekor_keras = rms[mulai_ekor:ujung].mean() > 2.5 * np.median(rms[:ujung][bunyi[:ujung]])
        if (panjang_ekor < 0.3 and jeda * 0.02 >= 0.15 and j > 0
                and (ekor_keras or panjang_ekor < 0.12)):
            log(f"  Membuang bunyi aneh {panjang_ekor:.2f} dtk di ujung rekaman.")
            akhir = j + 1
        else:
            akhir = ujung
            break
    akhir = min(akhir + 8, n)
    potong = x[awal * langkah: akhir * langkah]
    lama = len(potong) / sr

    # terlalu cepat? (narasi Inggris enak didengar sekitar 2,5-2,9 kata per detik)
    kecepatan = jumlah_kata / max(lama, 1)
    tempo = 1.0
    if kecepatan > 3.1:
        tempo = max(2.8 / kecepatan, 0.8)
        log(f"  Narasi terlalu cepat ({kecepatan:.1f} kata/dtk), diperlambat ke {tempo:.2f}x.")

    sementara = path_wav + ".tmp.wav"
    with wave.open(sementara, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(potong, -1, 1) * 32767).astype(np.int16).tobytes())
    lama_baru = lama / tempo
    filt = []
    if tempo != 1.0:
        filt.append(f"atempo={tempo:.3f}")
    filt.append(f"afade=t=out:st={max(lama_baru - 0.25, 0):.2f}:d=0.25")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", sementara, "-af", ",".join(filt),
         "-ar", str(sr), "-ac", "1", path_wav],
        check=True,
    )
    os.remove(sementara)


def karyawan_narator(teks, path_wav):
    """Membacakan SELURUH kisah sekaligus supaya intonasinya mengalir alami."""
    log("  Narator: membacakan kisah...")
    jadi = MESIN_SUARA in ("auto", "gemini") and tts_gemini(teks, path_wav)
    if not jadi:
        if MESIN_SUARA == "gemini":
            log("  Gemini TTS gagal, pakai cadangan edge-tts.")
        jadi = tts_edge(teks, path_wav)
    if not jadi:
        sys.exit("[GAGAL] Suara narasi tidak berhasil dibuat.")
    try:
        rapikan_suara(path_wav, len(teks.split()))
    except Exception as e:  # noqa: BLE001
        log(f"  (merapikan suara dilewati: {e})")


# ---------------------------------------------------------------- Karyawan 6
def cari_font(tebal=True):
    pola = ["*Bold.ttf", "*-Bold.ttf"] if tebal else ["*Regular.ttf", "DejaVuSans.ttf"]
    for p in pola:
        for folder in ("/usr/share/fonts", "/usr/local/share/fonts"):
            hasil = sorted(glob.glob(f"{folder}/**/{p}", recursive=True))
            dejavu = [h for h in hasil if "DejaVuSans" in h or "Liberation" in h]
            if dejavu:
                return dejavu[0]
            if hasil:
                return hasil[0]
    return None


FONT_TEBAL = cari_font(True)
_serif = sorted(glob.glob("/usr/share/fonts/**/DejaVuSerif-Bold.ttf", recursive=True))
FONT_JUDUL = _serif[0] if _serif else FONT_TEBAL  # judul pakai huruf serif supaya beda dari Page lama


def font_judul(ukuran):
    if FONT_JUDUL:
        return ImageFont.truetype(FONT_JUDUL, ukuran)
    return font(ukuran)


def font(ukuran):
    if FONT_TEBAL:
        return ImageFont.truetype(FONT_TEBAL, ukuran)
    return ImageFont.load_default(size=ukuran)


def durasi(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out)


def tulis_tengah(draw, teks, y, fnt, lebar_maks_karakter, warna, bayangan=True, jarak=1.25):
    baris = textwrap.wrap(teks, width=lebar_maks_karakter)
    tinggi = int(fnt.size * jarak)
    for b in baris:
        lebar = draw.textlength(b, font=fnt)
        x = (W - lebar) / 2
        if bayangan:
            draw.text((x + 3, y + 3), b, font=fnt, fill=(0, 0, 0))
        draw.text((x, y), b, font=fnt, fill=warna)
        y += tinggi
    return y


def buat_latar(judul, warna, path):
    """Latar 1080x1920: judul di atas, bingkai gambar di tengah. Subtitle ditempel belakangan."""
    img = Image.new("RGB", (W, H), warna)
    d = ImageDraw.Draw(img)
    tulis_tengah(d, judul.upper(), 165, font(52), 30, EMAS_TERANG)
    x0 = (W - UKURAN_GAMBAR) // 2
    y0 = 330
    d.rounded_rectangle(
        [x0 - 8, y0 - 8, x0 + UKURAN_GAMBAR + 8, y0 + UKURAN_GAMBAR + 8],
        radius=24, fill=EMAS,
    )
    if NAMA_PAGE:
        tulis_tengah(d, NAMA_PAGE, H - 110, font(34), 40, (220, 220, 220), bayangan=False)
    file_logo = cari_logo()
    if file_logo:
        # logo di tengah bagian atas, di atas "pil" krem supaya tetap terbaca di latar gelap
        logo = Image.open(file_logo).convert("RGBA")
        if logo.getbbox():
            logo = logo.crop(logo.getbbox())
        lebar_logo = 250
        logo = logo.resize((lebar_logo, round(logo.height * lebar_logo / logo.width)), Image.LANCZOS)
        pad = 14
        lapisan = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dl = ImageDraw.Draw(lapisan)
        x, y = (W - (logo.width + pad * 2)) // 2, 30  # tengah bagian atas
        dl.rounded_rectangle([x, y, x + logo.width + pad * 2, y + logo.height + pad * 2],
                             radius=22, fill=PIL_LOGO + (225,))
        lapisan.alpha_composite(logo, (x + pad, y + pad))
        img = Image.alpha_composite(img.convert("RGBA"), lapisan).convert("RGB")
    if WATERMARK:
        # watermark teks semi-transparan di sudut kanan atas
        lapisan = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dl = ImageDraw.Draw(lapisan)
        fw = font(32)
        lebar = dl.textlength(WATERMARK, font=fw)
        x, y = W - 40 - lebar, 40
        dl.text((x + 2, y + 2), WATERMARK, font=fw, fill=(0, 0, 0, 110))
        dl.text((x, y), WATERMARK, font=fw, fill=(255, 255, 255, 170))
        img = Image.alpha_composite(img.convert("RGBA"), lapisan).convert("RGB")
    img.save(path)
    return x0, y0


EPISODE = 0
LABEL_NICHE = {"karma": "KARMA STORY", "creepy": "CREEPY TALES"}
LABEL_KOTAK = {"karma": "KARMA STORY", "creepy": "CREEPY STORY"}


def tempel_logo_bulat(lap, d, kanan=False):
    """Logo dalam lencana bulat kecil di pojok bawah (kiri, atau kanan kalau kanan=True)."""
    file_logo = cari_logo()
    if not file_logo:
        return
    logo = Image.open(file_logo).convert("RGBA")
    if logo.getbbox():
        logo = logo.crop(logo.getbbox())
    d_lingkar = 150
    isi = int(d_lingkar * 0.74)
    logo.thumbnail((isi, isi), Image.LANCZOS)
    cx, cy = (W - 60 - d_lingkar if kanan else 60), H - 60 - d_lingkar
    d.ellipse([cx, cy, cx + d_lingkar, cy + d_lingkar], fill=PIL_LOGO + (235,), outline=EMAS + (255,), width=4)
    lap.alpha_composite(logo, (cx + (d_lingkar - logo.width) // 2, cy + (d_lingkar - logo.height) // 2))


def buat_lapisan(judul, path):
    if TATA_LETAK == "kotak":
        _lapisan_kotak(judul, path)
    else:
        _lapisan_bingkai(judul, path)


def _lapisan_kotak(judul, path):
    """Tata letak "kotak": gradasi gelap atas & bawah, logo di tengah atas,
    label emas + judul dalam kotak hijau zamrud bergaris emas di kiri atas."""
    lap = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grad = Image.new("L", (1, H))
    for y in range(H):
        if y < 420:
            a = int(150 * (1 - y / 420))
        elif y > H - 620:
            a = int(170 * (y - (H - 620)) / 620)
        else:
            a = 0
        grad.putpixel((0, y), a)
    hitam = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    hitam.putalpha(grad.resize((W, H)))
    lap.alpha_composite(hitam)
    d = ImageDraw.Draw(lap)
    y = 70
    label = LABEL_KOTAK.get(NICHE, "STORY") + (f" #{EPISODE:02d}" if EPISODE else "")
    fl = font(28)
    lw = d.textlength(label, font=fl)
    d.rounded_rectangle([48, y, 48 + lw + 32, y + 46], radius=10, fill=EMAS + (255,))
    d.text((48 + 16, y + 23), label, font=fl, fill=TEKS_LABEL, anchor="lm")
    y += 62
    fj = font(50)
    baris = textwrap.wrap(judul, width=26)[:3]
    tinggi = int(fj.size * 1.22)
    lebar_maks = max(d.textlength(b, font=fj) for b in baris) if baris else 0
    d.rounded_rectangle([40, y - 10, 40 + lebar_maks + 36, y + tinggi * len(baris) + 14],
                        radius=14, fill=ZAMRUD_GELAP + (225,), outline=EMAS + (255,), width=3)
    for b in baris:
        d.text((58, y), b, font=fj, fill=(255, 255, 255))
        y += tinggi
    tempel_logo_bulat(lap, d, kanan=True)  # tata letak kotak: logo di kanan bawah
    if NAMA_PAGE:
        d.text((60, H - 82), NAMA_PAGE, font=font(28), fill=(235, 235, 225, 230), anchor="ls")
    lap.save(path)


def _lapisan_bingkai(judul, path):
    """Lapisan transparan tata letak "bingkai emas" (sengaja berbeda dari Page lama):
    bingkai emas tipis di tepi layar, label episode + judul serif di tengah atas,
    logo bulat kecil di kiri bawah. Bagian tengah layar dibiarkan bersih untuk gambar."""
    lap = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # gradasi kehijauan di atas & bawah supaya teks terbaca
    grad = Image.new("L", (1, H))
    for y in range(H):
        if y < 470:
            a = int(205 * (1 - y / 470) ** 1.4)
        elif y > H - 760:
            a = int(215 * ((y - (H - 760)) / 760) ** 1.3)
        else:
            a = 0
        grad.putpixel((0, y), a)
    gelap = Image.new("RGBA", (W, H), (ZAMRUD_GELAP[0] // 2, ZAMRUD_GELAP[1] // 2, ZAMRUD_GELAP[2] // 2, 255))
    gelap.putalpha(grad.resize((W, H)))
    lap.alpha_composite(gelap)
    d = ImageDraw.Draw(lap)
    # bingkai emas tipis
    d.rounded_rectangle([26, 26, W - 27, H - 27], radius=34, outline=EMAS + (235,), width=4)
    # label episode di tengah atas: "— KARMA STORY · EP 07 —"
    label = LABEL_NICHE.get(NICHE, "STORY") + (f"  ·  EP {EPISODE:02d}" if EPISODE else "")
    fl = font(27)
    lw = d.textlength(label, font=fl)
    y = 92
    d.text((W / 2, y), label, font=fl, fill=EMAS + (255,), anchor="mm")
    for arah in (-1, 1):
        x_dalam = W / 2 + arah * (lw / 2 + 22)
        d.line([x_dalam, y, x_dalam + arah * 70, y], fill=EMAS + (255,), width=3)
    # judul serif di tengah atas, maksimal 2 baris, tanpa kotak
    fj = font_judul(56)
    baris = textwrap.wrap(judul, width=24)[:2]
    y = 150
    for b in baris:
        d.text((W / 2 + 3, y + 3), b, font=fj, fill=(0, 0, 0, 150), anchor="ma")
        d.text((W / 2, y), b, font=fj, fill=(255, 250, 235, 255), anchor="ma")
        y += int(fj.size * 1.22)
    # garis emas pendek di bawah judul
    d.rounded_rectangle([W / 2 - 60, y + 12, W / 2 + 60, y + 18], radius=3, fill=EMAS + (255,))
    tempel_logo_bulat(lap, d)  # logo bulat kecil di kiri bawah (di dalam bingkai)
    if NAMA_PAGE:
        d.text((W - 70, H - 82), NAMA_PAGE, font=font(28), fill=(235, 235, 225, 230), anchor="rs")
    lap.save(path)


def rakit_klip_penuh(lapisan, gambar, frame, out, arah):
    """Gambar memenuhi layar 9:16 dan bergeser pelan (kiri->kanan atau sebaliknya) + lapisan teks."""
    awal, akhir = (0.2, 0.8) if arah else (0.8, 0.2)
    filt = (
        f"[0:v]scale={H}:{H},"
        f"crop={W}:{H}:x='(iw-ow)*({awal}+({akhir}-{awal})*n/{max(frame, 1)})':y=0[g];"
        f"[g][1:v]overlay=0:0,format=yuv420p[v]"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-loop", "1", "-framerate", str(FPS), "-i", gambar,
         "-loop", "1", "-framerate", str(FPS), "-i", lapisan,
         "-filter_complex", filt, "-map", "[v]",
         "-frames:v", str(frame),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", str(FPS),
         out],
        check=True,
    )


def pecah_kalimat(teks):
    bagian = re.split(r"(?<=[.!?])\s+", teks.strip())
    hasil = []
    for b in bagian:
        b = b.strip()
        if not b:
            continue
        # kalimat sangat panjang dipecah lagi di koma
        if len(b) > 110 and "," in b:
            potong = [p.strip() for p in b.split(",") if p.strip()]
            gabung = ""
            for p in potong:
                if len(gabung) + len(p) < 90:
                    gabung = f"{gabung}, {p}" if gabung else p
                else:
                    hasil.append(gabung + ",")
                    gabung = p
            if gabung:
                hasil.append(gabung)
        else:
            hasil.append(b)
    return hasil


def rakit_klip(latar, gambar, frame, pos, out):
    """Satu klip tanpa suara: latar + gambar yang pelan-pelan zoom, panjang = frame."""
    x0, y0 = pos
    s = UKURAN_GAMBAR
    filt = (
        f"[1:v]scale={s * 2}:{s * 2},"
        f"zoompan=z='min(zoom+0.0007,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frame}:s={s}x{s}:fps={FPS}[z];"
        f"[0:v][z]overlay={x0}:{y0},format=yuv420p[v]"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-loop", "1", "-framerate", str(FPS), "-i", latar,
         "-i", gambar,
         "-filter_complex", filt, "-map", "[v]",
         "-frames:v", str(frame),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-r", str(FPS),
         out],
        check=True,
    )


def bobot(kata):
    """Perkiraan lama sebuah kata dibacakan: jumlah huruf + jeda tanda baca."""
    jeda = 0
    if kata.endswith(","):
        jeda = 5
    elif kata[-1:] in ".!?":
        jeda = 10
    return len(kata) + 3 + jeda


def normal(kata):
    return re.sub(r"[^a-z0-9]", "", kata.lower())


_model_whisper = None


def dengarkan(suara):
    """Transkrip narasi dengan faster-whisper: list (kata_normal, mulai, selesai, kata_asli)."""
    global _model_whisper
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        log("  faster-whisper tidak terpasang, waktu subtitle pakai perkiraan.")
        return None
    try:
        if _model_whisper is None:
            log(f"  Memuat pendengar suara (whisper {MODEL_WHISPER})...")
            _model_whisper = WhisperModel(MODEL_WHISPER, device="cpu", compute_type="int8")
        # audio dibaca sendiri (tanpa PyAV) supaya tidak bentrok versi pustaka
        import wave

        import numpy as np

        sementara = suara + ".16k.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", suara, "-ar", "16000", "-ac", "1",
             "-c:a", "pcm_s16le", sementara],
            check=True,
        )
        with wave.open(sementara) as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        os.remove(sementara)
        segmen, _ = _model_whisper.transcribe(
            audio, language="en", word_timestamps=True, beam_size=1
        )
        hasil = [(normal(w.word), w.start, w.end, w.word.strip())
                 for s in segmen for w in (s.words or [])]
    except Exception as e:  # noqa: BLE001
        log(f"  Whisper gagal ({e}), waktu subtitle pakai perkiraan.")
        return None
    return [h for h in hasil if h[0]]


def selaraskan(kata_naskah, dengar):
    """Cocokkan kata naskah dengan kata yang terdengar.
    Mengembalikan (waktu_mulai_per_kata, laporan)."""
    a = [normal(k) for k in kata_naskah]
    b = [h[0] for h in dengar]
    waktu = [None] * len(a)
    cocok_b = []
    for blok in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_matching_blocks():
        for n in range(blok.size):
            waktu[blok.a + n] = dengar[blok.b + n][1]
            cocok_b.append(blok.b + n)
    laporan = {"cocok": len(cocok_b), "total": len(a)}
    if cocok_b:
        pertama, terakhir = min(cocok_b), max(cocok_b)
        laporan["ekstra_awal"] = pertama
        laporan["ekstra_akhir"] = len(b) - 1 - terakhir
        laporan["potong_awal"] = dengar[pertama][1]
        laporan["potong_akhir"] = dengar[terakhir][2]
        # rangkaian kata asing terpanjang di tengah narasi
        terpakai = set(cocok_b)
        terpanjang, kini = 0, 0
        for x in range(pertama, terakhir + 1):
            kini = 0 if x in terpakai else kini + 1
            terpanjang = max(terpanjang, kini)
        laporan["ekstra_tengah"] = terpanjang
        laporan["teks_awal"] = " ".join(h[3] for h in dengar[:pertama])
        laporan["teks_akhir"] = " ".join(h[3] for h in dengar[terakhir + 1:])
    return waktu, laporan


def potong_audio(path, mulai, selesai):
    sementara = path + ".potong.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", path,
         "-ss", f"{max(mulai, 0):.3f}", "-to", f"{selesai:.3f}",
         "-af", "afade=t=in:d=0.05", sementara],
        check=True,
    )
    os.replace(sementara, path)


def periksa_dan_selaraskan(kata, teks_narasi, suara):
    """Dengarkan ulang narasi: buang kalimat yang tidak ada di naskah (mis. arahan yang ikut
    terbaca) lalu kembalikan waktu mulai tiap kata. None = pakai perkiraan."""
    for putaran in range(3):
        dengar = dengarkan(suara)
        if not dengar or len(dengar) < len(kata) * 0.5:
            if dengar is not None:
                log("  Whisper hanya menangkap sedikit kata, waktu subtitle pakai perkiraan.")
            return None
        waktu, lap = selaraskan(kata, dengar)
        log("  Terdengar di awal: \"" + " ".join(h[3] for h in dengar[:12]) + " ...\"")
        log("  Terdengar di akhir: \"... " + " ".join(h[3] for h in dengar[-10:]) + "\"")
        log(f"  {lap['cocok']}/{lap['total']} kata cocok dengan suara.")
        if lap["cocok"] < lap["total"] * 0.4:
            return None
        if lap["ekstra_tengah"] >= 6 and putaran == 0:
            log(f"  Ada {lap['ekstra_tengah']} kata asing di tengah narasi. "
                "Suara dibuat ulang tanpa arahan gaya.")
            if tts_gemini_polos(teks_narasi, suara) or tts_edge(teks_narasi, suara):
                rapikan_suara(suara, len(kata))
                continue
        # Ucapan asing hanya dibuang kalau kata pertama/terakhir naskah memang sudah terdengar.
        # Kalau tidak, bisa jadi whisper cuma salah dengar kata naskah itu sendiri.
        if all(w is None for w in waktu[:2]):
            lap["ekstra_awal"] = 0
        if all(w is None for w in waktu[-2:]):
            lap["ekstra_akhir"] = 0
        # Akhir cerita tidak terdengar sama sekali? Mesin suara mungkin memotong narasi.
        hilang_akhir = all(w is None for w in waktu[-4:]) and lap["ekstra_akhir"] == 0
        if hilang_akhir and putaran < 2:
            log("  Kalimat terakhir naskah tidak terdengar: narasi kemungkinan terpotong. "
                "Suara dibuat ulang.")
            if tts_gemini_polos(teks_narasi, suara) or tts_edge(teks_narasi, suara):
                rapikan_suara(suara, len(kata))
                continue
        if lap["ekstra_awal"] >= 2 or lap["ekstra_akhir"] >= 2:
            if lap["ekstra_awal"] >= 2:
                log(f"  Membuang ucapan di luar naskah (awal): \"{lap['teks_awal'][:120]}\"")
            if lap["ekstra_akhir"] >= 2:
                log(f"  Membuang ucapan di luar naskah (akhir): \"{lap['teks_akhir'][:120]}\"")
            awal = lap["potong_awal"] - 0.15 if lap["ekstra_awal"] >= 2 else 0
            akhir = lap["potong_akhir"] + 0.35 if lap["ekstra_akhir"] >= 2 else durasi(suara)
            potong_audio(suara, awal, akhir)
            continue  # dengarkan lagi supaya waktunya tepat
        return waktu
    return None


def isi_waktu_kosong(kata, waktu, total):
    """Kata yang tidak tertangkap whisper diberi waktu di antara tetangganya (sesuai panjang kata)."""
    n = len(kata)
    waktu = list(waktu)
    if waktu[0] is None:
        waktu[0] = 0.0
    i = 0
    while i < n:
        if waktu[i] is not None:
            i += 1
            continue
        mulai = i
        while i < n and waktu[i] is None:
            i += 1
        kiri = waktu[mulai - 1]
        kanan = waktu[i] if i < n else total - 0.5
        b = [bobot(k) for k in kata[mulai - 1:i]]
        jumlah = sum(b)
        t = kiri
        for j, idx in enumerate(range(mulai, i)):
            t += (kanan - kiri) * b[j] / jumlah
            waktu[idx] = t
    # pastikan selalu maju
    for i in range(1, n):
        if waktu[i] <= waktu[i - 1]:
            waktu[i] = waktu[i - 1] + 0.05
    return waktu


def waktu_kata_perkiraan(kata, total):
    b = [bobot(k) for k in kata]
    jumlah = sum(b)
    waktu, t = [], 0.0
    for x in b:
        waktu.append(t)
        t += total * x / jumlah
    return waktu


def ass_waktu(detik):
    detik = max(detik, 0)
    j = int(detik // 3600)
    m = int(detik % 3600 // 60)
    d = detik % 60
    return f"{j}:{m:02d}:{d:05.2f}"


def kelompok_kata(kata):
    """Bagi kata jadi potongan pendek (maks 4 kata / 24 huruf), putus di tanda baca."""
    grup, kini = [], []
    for i, k in enumerate(kata):
        calon = " ".join(kata[x] for x in kini + [i])
        if kini and (len(kini) >= 4 or len(calon) > 24):
            grup.append(kini)
            kini = []
        kini.append(i)
        if k[-1:] in ".,!?;:":
            grup.append(kini)
            kini = []
    if kini:
        grup.append(kini)
    return grup


def buat_subtitle_ass(kata, mulai, total, path, hook=""):
    """Subtitle 'karaoke': potongan kalimat pendek tampil tenang,
    kata yang sedang diucapkan menyala emas."""
    nama_font = "DejaVu Sans"
    if FONT_TEBAL and "Liberation" in FONT_TEBAL:
        nama_font = "Liberation Sans"
    if TATA_LETAK == "kotak":
        # teks putih HURUF KAPITAL dalam kotak hijau zamrud gelap, kata yang diucapkan emas
        gaya_sub = (f"Style: Sub,{nama_font},66,&H00FFFFFF,&H00FFFFFF,{ass_warna(ZAMRUD_GELAP, 0x30)},&H00000000,"
                    "-1,0,0,0,100,100,1,0,3,16,0,2,80,80,250,1")
    else:
        # teks krem bergaris tebal hijau zamrud (tanpa kotak), kata yang diucapkan emas, di sepertiga bawah
        gaya_sub = (f"Style: Sub,{nama_font},64,&H00EBFAFF,&H00EBFAFF,{ass_warna(ZAMRUD_GELAP)},&H78000000,"
                    "-1,0,0,0,100,100,1,0,1,7,3,2,90,90,330,1")
    gaya_hook = (f"Style: Hook,{nama_font},94,{ass_warna(EMAS)},{ass_warna(EMAS)},{ass_warna(ZAMRUD_GELAP, 0x10)},"
                 "&H96000000,-1,0,0,0,100,100,2,0,3,22,0,8,60,60,720,1")
    kepala = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{gaya_sub}
{gaya_hook}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    kuning = "{\\c&H" + ass_warna(EMAS)[4:] + "&}"
    putih = r"{\c&HFFFFFF&}" if TATA_LETAK == "kotak" else r"{\c&HEBFAFF&}"
    baris = []
    for grup in kelompok_kata(kata):
        akhir_grup = mulai[grup[-1] + 1] if grup[-1] + 1 < len(kata) else total
        akhir_grup = min(akhir_grup, mulai[grup[-1]] + 1.6)
        bersih = [re.sub(r"[{}\\]", "", kata[i]) for i in grup]
        if TATA_LETAK == "kotak":
            bersih = [b.upper() for b in bersih]
        for n, i in enumerate(grup):
            awal = mulai[i]
            akhir = mulai[grup[n + 1]] if n + 1 < len(grup) else akhir_grup
            if akhir <= awal:
                continue
            potongan = []
            for m, teks in enumerate(bersih):
                potongan.append((kuning if m == n else putih) + teks)
            # efek muncul halus hanya saat potongan kalimat baru tampil
            masuk = r"{\fad(80,0)}" if n == 0 else ""
            baris.append(
                f"Dialogue: 0,{ass_waktu(awal)},{ass_waktu(akhir)},Sub,,0,0,0,,{masuk}" + " ".join(potongan)
            )
    # teks besar di tengah 3 detik pertama: hanya kalau HOOK_TENGAH dinyalakan
    hook = re.sub(r"[{}\\]", "", (hook or "").strip()).upper()
    if HOOK_TENGAH and hook:
        baris.insert(0, "Dialogue: 1,0:00:00.00,0:00:02.80,Hook,,0,0,0,,"
                        r"{\fad(0,250)\fscx60\fscy60\t(0,160,\fscx106\fscy106)\t(160,260,\fscx100\fscy100)}"
                        + hook)
    with open(path, "w", encoding="utf-8") as f:
        f.write(kepala + "\n".join(baris) + "\n")


def karyawan_editor(naskah):
    log("\n[4-6] ILUSTRATOR + NARATOR + EDITOR: membuat video...")
    os.makedirs(FOLDER, exist_ok=True)

    # 1. susun daftar kata beserta nomor adegannya
    kata, adegan_kata = [], []
    for i, adegan in enumerate(naskah["adegan"], start=1):
        for k in adegan["narasi"].split():
            kata.append(k)
            adegan_kata.append(i)

    # 2. suara: seluruh kisah dibaca sekali jalan
    suara = f"{FOLDER}/narasi.wav"
    karyawan_narator(" ".join(kata), suara)
    lama_suara = durasi(suara)
    total = lama_suara + 0.8

    # 3. waktu tiap kata (didengarkan ulang, atau diperkirakan)
    waktu = periksa_dan_selaraskan(kata, " ".join(kata), suara)
    lama_suara = durasi(suara)  # bisa berubah kalau ada bagian yang dibuang
    total = lama_suara + 0.8
    if waktu:
        mulai = isi_waktu_kosong(kata, waktu, lama_suara)
    else:
        mulai = waktu_kata_perkiraan(kata, lama_suara)

    # 4. satu klip per adegan, panjangnya mengikuti kapan adegan berikutnya mulai dibacakan
    jumlah_adegan = len(naskah["adegan"])
    awal_adegan = {}
    for idx, a in enumerate(adegan_kata):
        awal_adegan.setdefault(a, mulai[idx])
    awal_adegan[1] = 0.0
    batas = [awal_adegan.get(a, 0.0) for a in range(1, jumlah_adegan + 1)] + [total]
    frame_batas = [round(t * FPS) for t in batas]

    klip = []
    for a in range(1, jumlah_adegan + 1):
        log(f"  Adegan {a}/{jumlah_adegan}: membuat gambar...")
        gambar = f"{FOLDER}/gambar_{a}.jpg"
        karyawan_ilustrator(naskah["adegan"][a - 1]["prompt_gambar"], gambar)
        warna = WARNA_LATAR[(a - 1) % len(WARNA_LATAR)]
        latar = f"{FOLDER}/latar_{a}.png"
        frame = max(frame_batas[a] - frame_batas[a - 1], 1)
        out = f"{FOLDER}/klip_{a:03d}.mp4"
        if LAYAR_PENUH:
            buat_lapisan(naskah["judul"], latar)
            rakit_klip_penuh(latar, gambar, frame, out, arah=(a % 2 == 1))
        else:
            pos = buat_latar(naskah["judul"], warna, latar)
            rakit_klip(latar, gambar, frame, pos, out)
        klip.append(out)

    # 5. sambung klip, tempel subtitle per kata + suara
    daftar = f"{FOLDER}/daftar.txt"
    with open(daftar, "w") as f:
        for k in klip:
            f.write(f"file '{os.path.basename(k)}'\n")
    gambar_saja = f"{FOLDER}/gambar_saja.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", daftar, "-c", "copy", gambar_saja],
        check=True,
    )
    sub = f"{FOLDER}/subtitle.ass"
    buat_subtitle_ass(kata, mulai, total, sub, naskah.get("hook_layar", ""))
    hasil = f"{FOLDER}/video_final.mp4"
    filter_sub = "subtitles=subtitle.ass"
    if FONT_TEBAL:
        filter_sub += f":fontsdir={os.path.dirname(FONT_TEBAL)}"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-i", os.path.basename(gambar_saja), "-i", os.path.basename(suara),
         "-filter_complex", f"[0:v]{filter_sub}[v];[1:a]apad=pad_dur=1[a]",
         "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k",
         "-t", f"{durasi(gambar_saja):.2f}", "-movflags", "+faststart", os.path.basename(hasil)],
        check=True, cwd=FOLDER,
    )
    log(f"  Video jadi: {hasil} ({durasi(hasil):.1f} detik)")
    return hasil


# ---------------------------------------------------------------- Karyawan 7
def siapkan_token_page():
    """Pastikan token yang dipakai adalah token PAGE. Kalau yang tersimpan token akun pribadi,
    coba tukar otomatis menjadi token Page."""
    global FB_TOKEN
    r = requests.get("https://graph.facebook.com/me",
                     params={"fields": "id,name", "access_token": FB_TOKEN}, timeout=30)
    if r.status_code != 200:
        sys.exit(f"[GAGAL] Token Facebook tidak valid / kedaluwarsa: {r.text[:300]}")
    saya = r.json()
    if saya.get("id") == FB_PAGE_ID:
        log(f"  Token Page OK ({saya.get('name')}).")
        return
    log(f"  Token yang tersimpan adalah token akun '{saya.get('name')}', bukan token Page. "
        "Mencoba mengambil token Page otomatis...")
    r = requests.get(f"https://graph.facebook.com/{FB_PAGE_ID}",
                     params={"fields": "access_token,name", "access_token": FB_TOKEN}, timeout=30)
    token = r.json().get("access_token") if r.status_code == 200 else None
    if not token:
        sys.exit("[GAGAL] Tidak bisa mengambil token Page. Pastikan FB_PAGE_ID benar dan token dibuat "
                 "dengan izin pages_show_list, pages_read_engagement, pages_manage_posts. "
                 f"Detail: {r.text[:300]}")
    FB_TOKEN = token
    log(f"  Berhasil memakai token Page '{r.json().get('name')}'.")


def karyawan_pengunggah(video, caption):
    log("\n[7] PENGUNGGAH: memposting Reels ke Page Facebook...")
    siapkan_token_page()
    base = f"https://graph.facebook.com/{FB_PAGE_ID}/video_reels"
    r = requests.post(base, data={"upload_phase": "start", "access_token": FB_TOKEN}, timeout=60)
    if r.status_code != 200:
        sys.exit(f"[GAGAL] Facebook menolak (start): {r.text[:500]}")
    mulai = r.json()
    video_id = mulai["video_id"]
    upload_url = mulai.get("upload_url") or f"https://rupload.facebook.com/video-upload/v21.0/{video_id}"
    ukuran = os.path.getsize(video)
    with open(video, "rb") as f:
        r = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {FB_TOKEN}",
                "offset": "0",
                "file_size": str(ukuran),
            },
            data=f,
            timeout=600,
        )
    if r.status_code != 200:
        sys.exit(f"[GAGAL] Upload video ke Facebook gagal: {r.text[:500]}")
    r = requests.post(
        base,
        data={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
            "access_token": FB_TOKEN,
        },
        timeout=60,
    )
    if r.status_code != 200 or not r.json().get("success", False):
        sys.exit(f"[GAGAL] Facebook menolak (finish): {r.text[:500]}")
    log(f"  Berhasil! ID video Reels: {video_id}")
    log("  Facebook masih memproses video beberapa menit sebelum muncul di Page.")
    return video_id


# ---------------------------------------------------------------- Bos
def main():
    log(f"=== STORY STUDIO mulai (mode: {MODE}, niche: {NICHE}, gaya: {GAYA_VISUAL}, tata letak: {TATA_LETAK}, target {DURASI} detik) ===")
    wajib("GEMINI_API_KEY", GEMINI_KEY)
    wajib("CF_ACCOUNT_ID", CF_ACCOUNT)
    wajib("CF_API_TOKEN", CF_TOKEN)
    if MODE == "posting":
        wajib("FB_PAGE_ID", FB_PAGE_ID)
        wajib("FB_PAGE_TOKEN", FB_TOKEN)

    file_logo = cari_logo()
    if file_logo:
        log(f"Watermark logo: {file_logo}")
    else:
        log(f"[PERINGATAN] File {LOGO} tidak ditemukan di gudang GitHub, video dibuat TANPA logo. "
            f"Isi folder: {', '.join(sorted(os.listdir('.')))}")
    riwayat = baca_riwayat()
    global EPISODE
    EPISODE = len(riwayat) + 1
    ide = karyawan_perencana(riwayat)

    naskah, catatan = None, None
    for putaran in range(3):
        naskah = karyawan_penulis(ide, catatan)
        qc = karyawan_pemeriksa(naskah)
        if qc.get("lolos"):
            break
        catatan = qc.get("catatan") or "perbaiki kualitas secara umum"
    else:
        sys.exit("[BERHENTI] Naskah tidak lolos QC setelah 3 kali revisi. Tidak ada yang diposting.")

    naskah["adegan"] = naskah["adegan"][:ADEGAN_MAKS + 1]
    video = karyawan_editor(naskah)

    tambahan = ["#fictionalstory", "#creepystory" if NICHE == "creepy" else "#karma"]
    daftar_tag = []
    for t in list(naskah.get("hashtag", [])) + tambahan:
        if t.lower() not in (x.lower() for x in daftar_tag):
            daftar_tag.append(t)
    hashtag = " ".join(daftar_tag)
    caption = (
        f"{naskah['caption']}\n\n"
        "📖 Fictional story. Illustrations and voice created with the help of AI.\n\n"
        f"{hashtag}"
    )
    os.makedirs(FOLDER, exist_ok=True)
    with open(f"{FOLDER}/caption.txt", "w", encoding="utf-8") as f:
        f.write(caption)
    with open(f"{FOLDER}/naskah.json", "w", encoding="utf-8") as f:
        json.dump(naskah, f, ensure_ascii=False, indent=2)

    if MODE == "posting" and GAMBAR_CADANGAN_DIPAKAI:
        sys.exit(f"[BERHENTI] {GAMBAR_CADANGAN_DIPAKAI} gambar memakai gambar polos cadangan, "
                 "kualitas kurang bagus. Video TIDAK diposting supaya Page tetap rapi.")
    if MODE == "posting":
        video_id = karyawan_pengunggah(video, caption)
        riwayat.append({"judul": naskah["judul"], "video_id": video_id,
                        "waktu": time.strftime("%Y-%m-%d %H:%M")})
        with open(RIWAYAT, "w", encoding="utf-8") as f:
            json.dump(riwayat[-200:], f, ensure_ascii=False, indent=2)
    else:
        log("\nMODE UJI: video TIDAK diposting. Unduh hasilnya di bagian 'Artifacts'.")

    log("\n=== SELESAI ===")
    log(f"Judul  : {naskah['judul']}")
    log(f"Caption:\n{caption}")


if __name__ == "__main__":
    main()
