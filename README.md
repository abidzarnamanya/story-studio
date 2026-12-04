# Story Studio

Bot Reels AI otomatis untuk 2 Page Facebook luar negeri (bahasa Inggris):

| Bot | Niche | Gaya visual bawaan | Workflow |
|---|---|---|---|
| Karma | kisah karma / instant justice (Page "Karma Never Misses") | comic book | `studio-karma.yml` |
| Creepy | cerita horor / creepy pendek (Page "Creepy Tales After Dark") | sinematik | `studio-creepy.yml` |

Cara kerjanya sama dengan bot Bumi Terkini & YH Short Misteri. Tema video: **hijau zamrud + emas**.

## 1. Secrets (Settings → Secrets and variables → Actions → tab Secrets)

| Nama | Isi |
|---|---|
| `GEMINI_API_KEY` | kunci dari Google AI Studio (akun baru) |
| `CF_ACCOUNT_ID` | Account ID Cloudflare (akun baru) |
| `CF_API_TOKEN` | token Cloudflare dengan izin Workers AI |
| `FB_PAGE_ID_KARMA` | ID Page Karma Never Misses |
| `FB_PAGE_TOKEN_KARMA` | token Page permanen Karma Never Misses |
| `FB_PAGE_ID_CREEPY` | ID Page Creepy Tales After Dark |
| `FB_PAGE_TOKEN_CREEPY` | token Page permanen Creepy Tales After Dark |

Opsional, kalau kuota gratis kurang: `GEMINI_API_KEY_KARMA`, `GEMINI_API_KEY_CREEPY`,
`CF_ACCOUNT_ID_KARMA` + `CF_API_TOKEN_KARMA`, `CF_ACCOUNT_ID_CREEPY` + `CF_API_TOKEN_CREEPY`.
Kalau diisi, kunci khusus ini dipakai menggantikan kunci umum.

## 2. Variables (tab Variables)

| Nama | Contoh | Keterangan |
|---|---|---|
| `POST_PER_HARI_KARMA` | `2` | 0-4. Bawaan **0 = bot mati**. |
| `POST_PER_HARI_CREEPY` | `2` | 0-4. Bawaan **0 = bot mati**. |
| `DURASI_DETIK_KARMA` / `DURASI_DETIK_CREEPY` | `75` | 30-180 detik (bawaan 75) |
| `GAYA_VISUAL_KARMA` / `GAYA_VISUAL_CREEPY` | `komik` | `komik`, `sinematik`, `ilustrasi`, `miniatur` |
| `SUARA_GEMINI_KARMA` / `SUARA_GEMINI_CREEPY` | `Orus` / `Charon` | suara narator Gemini (bawaan sudah pria) |
| `TATA_LETAK_KARMA` / `TATA_LETAK_CREEPY` | `bingkai` / `kotak` | bawaan: Karma = `bingkai` (bingkai emas, judul serif di tengah atas), Creepy = `kotak` (label emas + judul berkotak di kiri atas) |
| `HOOK_TENGAH_KARMA` / `HOOK_TENGAH_CREEPY` | `ya` | teks besar di tengah 3 detik pertama. Bawaan **mati** |
| `NAMA_PAGE_KARMA` / `NAMA_PAGE_CREEPY` | `Karma Never Misses` | tampil kecil di bawah video (opsional) |
| `SUARA` | `en-US-ChristopherNeural` | suara cadangan edge-tts (bawaan sudah pria) |

## 3. Logo (opsional)

Unggah `logo_karma.png` dan `logo_creepy.png` ke halaman utama repo. Tanpa logo, video tetap jadi.

## 4. Uji coba

1. Tab **Actions** → **Cek Token** → Run workflow. Semua baris harus ✅.
2. **Story Studio Karma** → Run workflow → mode `uji`. Setelah selesai, unduh video di bagian *Artifacts*.
3. Kalau sudah cocok, isi `POST_PER_HARI_KARMA` / `POST_PER_HARI_CREEPY` supaya bot posting otomatis.

## Jadwal (jam tayang penonton Amerika)

Jadwal GitHub biasanya telat sekitar 1,5-2 jam, jadi bot dijadwalkan lebih awal.

- Karma: slot 1 tayang ~18.00 ET (sekitar 06.00 WIB), slot 2 ~20.00 ET (08.00 WIB), slot 3 ~11.00 ET (23.00 WIB), slot 4 ~14.00 ET (02.00 WIB)
- Creepy: slot 1 tayang ~21.30 ET (09.30 WIB), slot 2 ~23.30 ET (11.30 WIB), slot 3 ~19.30 ET (07.30 WIB), slot 4 ~12.30 ET (00.30 WIB)

Ganti warna tema: ubah angka di bagian `TEMA WARNA` di `studio.py`.
