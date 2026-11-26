# Swarm Kit — tim multi-agen AI di laptop sendiri

Satu perintah, empat agen bekerja paralel, saling kirim pesan, dan dicek reviewer sebelum selesai.

```
@researcher  baca seluruh proyek (hanya-baca) -> .swarm/research.md
@builder     kerja di worktree sendiri  (branch swarm/builder)
@designer    kerja di worktree sendiri  (branch swarm/designer)
@reviewer    gerbang QA atas hasil gabungan; kirim temuan ke papan pesan
```

Alur `run`: researcher -> builder + designer paralel -> gabung di folder integrasi
-> gate (build/tes) -> reviewer -> kalau FAIL, temuan dikirim ke papan pesan dan
agen terkait memperbaiki (maks. 3 putaran) -> PASS -> `merge`.

## Kebutuhan
Python 3.8+ dan git (repo sudah punya minimal 1 commit). Mode otomatis butuh satu CLI agen AI;
mode manual cukup akun chat gratis.

## Mode MANUAL: pakai Claude gratis (claude.ai) tanpa Claude Code
Paket Claude gratis tidak punya Claude Code, jadi swarm memandu kamu: ia menyiapkan prompt tiap
agen, kamu menempelnya di chat claude.ai, lalu balasannya diambil dan diterapkan ke file otomatis.

```bash
cd proyek-kamu                      # repo git, minimal 1 commit
python swarm.py init --agent manual
python swarm.py add --team 3        # mulai kecil: 2 atau 3 agen
python swarm.py run "tugas kamu"
```
Untuk setiap agen, program berhenti dan menampilkan 4 langkah:
1. Buka **chat baru** di claude.ai (satu chat = satu agen, supaya konteksnya terpisah).
2. Tempel (Ctrl+V): prompt sudah disalin ke clipboard otomatis (berisi tugas, isi proyek, papan pesan).
3. Tunggu balasan selesai, klik tombol **Copy** di bawah balasan (jangan blok manual).
4. Kembali ke jendela cmd, tekan **Enter**. File, pesan, dan verdict diterapkan otomatis.

Catatan mode manual:
- Claude membalas dalam format khusus (blok `=== FILE: ... ===`); prompt sudah menjelaskannya. Kalau
  balasan terpotong, program memberi tahu file mana; ketik di chat yang sama "kirim ulang HANYA file
  itu secara lengkap", salin, lalu Enter.
- Isi proyek yang ikut di prompt dibatasi `max_context_chars` (default 50000) dan file > 20000
  karakter dilewati. Cocok untuk proyek kecil. Untuk proyek besar, beri tugas yang sempit.
- Claude gratis punya batas pesan harian. Tiap agen per putaran = 1 chat, jadi tim 4 agen dengan
  2-3 putaran bisa 8-12 chat. Mulai dari `--team 2` (builder + reviewer).
- Gate (tes/build) tetap dijalankan otomatis di laptop kamu, dan hasilnya ikut ke reviewer.
- Salin/tempel clipboard memakai PowerShell di Windows (pbcopy/xclip di Mac/Linux). Kalau gagal,
  program memberi tahu file mana yang dipakai sebagai gantinya (simpan balasan ke file `.txt` itu).
- Mode ini juga jalan dengan chat AI lain (Gemini, ChatGPT gratis) karena hanya salin-tempel.

## Pakai (mode otomatis, butuh CLI agen)
```bash
cd proyek-kamu                      # repo git
python swarm.py init --agent claude --gate "npm test" --gate "npm run build"
python swarm.py add --team 4        # 1-4 agen
python swarm.py run "Bangun fitur checkout + desain + QA"
python swarm.py board               # lihat papan pesan
python swarm.py merge               # gabungkan hasil yang lolos ke branch aktif
python swarm.py clean               # bersihkan worktree & branch swarm
```
Salin `swarm.py` ke folder mana pun; boleh juga ditaruh di proyek lalu dijalankan dari sana.

`--agent` bisa `claude`, `gemini`, `codex`, atau perintah sendiri. Atur lengkapnya di
`.swarm/config.json` (`agent_cmd`, `gates`, `max_rounds`, `timeout`). Kalau `agent_cmd`
memuat `{prompt}`, prompt dikirim sebagai argumen; kalau tidak, lewat stdin.
Flag tiap CLI berbeda antarversi, cek `claude --help` / `gemini --help` / `codex exec --help`.

## Coba tanpa AI sungguhan
```bash
python swarm.py init --agent "python fake_agent.py" --gate "python -c \"import app; assert app.total(2,3)==5\""
python swarm.py add --team 4
python swarm.py run "Buat fungsi total(a,b)"
```
Builder sengaja membuat bug; gate/reviewer menolak; builder memperbaiki di putaran 2.

## Catatan keamanan
Agen menjalankan perintah dan mengedit file otomatis di worktree. Jalankan hanya di repo
yang sudah di-commit/di-backup. Hasil tidak masuk branch utama sebelum kamu menjalankan `merge`.
