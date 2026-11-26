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
Python 3.8+, git (repo sudah punya minimal 1 commit), dan satu CLI agen AI.

## Pakai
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
