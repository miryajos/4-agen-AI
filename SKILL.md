---
name: multi-agent-swarm
description: Jalankan tugas besar (fitur + desain + QA) dengan tim 4 agen paralel memakai swarm.py, lalu laporkan hasil dan temuan reviewer.
---

# Multi-Agent Swarm

Gunakan skill ini saat tugas cukup besar sehingga satu percakapan akan kelebihan konteks
(fitur + desain + QA sekaligus).

## Peran
- **@researcher**: hanya-baca; menulis `.swarm/research.md`.
- **@builder**: logika/fitur, worktree sendiri (`swarm/builder`).
- **@designer**: tampilan/token desain, worktree sendiri (`swarm/designer`).
- **@reviewer**: tidak mengedit kode; menjalankan build/tes, mengirim temuan lewat papan pesan, menulis PASS/FAIL ke `.swarm/verdict.txt`.

## Langkah koordinator
1. Pastikan repo git bersih dan punya commit. Jika `.swarm/` belum ada: `python swarm.py init --agent claude --gate "<perintah tes>"`.
2. `python swarm.py add --team 4`
3. `python swarm.py run "<tugas>"` — tunggu sampai selesai (bisa lama).
4. `python swarm.py board` untuk membaca temuan. Jika LOLOS, tinjau `git diff` lalu `python swarm.py merge`.
5. Jika batas putaran habis, ringkas temuan yang tersisa ke pengguna; jangan merge diam-diam.

## Aturan tiap agen
- Hanya bekerja di folder sendiri; jangan menyentuh worktree agen lain.
- Komunikasi lewat `python swarm.py post --from <peran> @target "pesan"`.
- Baca papan pesan sebelum mulai dan tangani pesan untuk `@peran` atau `@all`.
- Commit hasil di branch sendiri.
