#!/usr/bin/env python3
"""swarm - tim multi-agen AI paralel di laptop sendiri.

Tiap agen punya peran, folder kerja terpisah (git worktree) dan berbagi satu
papan pesan. Reviewer menjadi gerbang QA dan mengirim temuan ke agen lain
sampai lolos (loop perbaikan otomatis). Hanya butuh Python 3.8+ dan git.

Perintah: init, add, run, post, board, status, merge, clean
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

SELF = Path(__file__).resolve()
LOCK = threading.Lock()
IDENT = ["-c", "user.name=swarm", "-c", "user.email=swarm@local"]

TEAMS = {
    1: ["builder"],
    2: ["builder", "reviewer"],
    3: ["researcher", "builder", "reviewer"],
    4: ["researcher", "builder", "designer", "reviewer"],
}

ROLES = {
    "researcher": (
        "Riset dan baca seluruh proyek (hanya-baca).",
        "Jangan mengubah file proyek apa pun. Pelajari struktur, dependensi, "
        "konvensi kode dan bagian yang terkait tugas. Tulis ringkasan temuan "
        "dan saran pendekatan ke {sw}/research.md.",
    ),
    "builder": (
        "Menulis fitur/logika utama di workspace terpisah.",
        "Kerja hanya di folder kerjamu (branch swarm/builder). Commit hasilmu "
        "dengan git. Jangan menyentuh file desain/token milik @designer kecuali "
        "terpaksa; kalau perlu, minta lewat papan pesan.",
    ),
    "designer": (
        "Mengurus tampilan: token desain, gaya, layout, aksesibilitas.",
        "Kerja hanya di folder kerjamu (branch swarm/designer). Commit hasilmu. "
        "Jangan mengubah logika bisnis milik @builder; minta lewat papan pesan.",
    ),
    "reviewer": (
        "Gerbang QA sebelum rilis: periksa hasil gabungan builder + designer.",
        "JANGAN mengedit kode. Baca diff terhadap base, jalankan build/tes "
        "yang relevan, cari bug, bagian kurang rapi, dan kasus tepi. Kirim "
        "setiap temuan ke agen terkait lewat papan pesan (@builder / @designer). "
        "Akhiri dengan menulis satu kata PASS atau FAIL ke {sw}/verdict.txt.",
    ),
}

PRESETS = {
    "claude": ["claude", "-p", "--allowedTools", "Bash,Edit,Write,Read,Glob,Grep"],
    "gemini": ["gemini", "--yolo", "-p", "{prompt}"],
    "codex": ["codex", "exec", "--full-auto", "{prompt}"],
    # Mode manual: untuk chat AI gratis (claude.ai, dll). Prompt disalin ke clipboard,
    # kamu menempelnya di chat, lalu balasannya diambil dari clipboard.
    "manual": ["manual"],
}


# ---------- util ----------
def sh(args, cwd=None, check=True, shell=False):
    r = subprocess.run(args, cwd=cwd, text=True, capture_output=True,
                       encoding="utf-8", errors="replace", shell=shell)
    if check and r.returncode:
        cmd = args if isinstance(args, str) else " ".join(map(str, args))
        sys.exit(f"Gagal: {cmd}\n{r.stdout}{r.stderr}")
    return r


def root():
    r = sh(["git", "rev-parse", "--show-toplevel"], check=False)
    if r.returncode:
        sys.exit("Jalankan di dalam repo git (git init + minimal 1 commit).")
    return Path(r.stdout.strip())


def jload(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def jsave(p, data):
    Path(p).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def paths():
    # Agen berjalan di dalam worktree; di sana `git rev-parse` menunjuk worktree,
    # jadi alamat papan pesan diambil dari SWARM_HOME yang di-set untuk tiap agen.
    home = os.environ.get("SWARM_HOME")
    if home:
        return Path(home).parent, Path(home)
    r = root()
    return r, r / ".swarm"


def board(sw):
    f = sw / "board.jsonl"
    if not f.exists():
        return []
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


def post(sw, src, to, msg):
    entry = {"t": time.strftime("%H:%M:%S"), "from": src, "to": to.lstrip("@"), "msg": msg}
    with LOCK, open(sw / "board.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def render(msgs):
    if not msgs:
        return "(papan masih kosong)"
    return "\n".join(f"[{m['t']}] @{m['from']} -> @{m['to']}: {m['msg']}" for m in msgs)


def mark_seen(sw, role):
    """Tandai papan pesan sudah dibaca @role; kembalikan isi papan saat ini."""
    with LOCK:
        st = jload(sw / "state.json", {})
        msgs = board(sw)
        st.setdefault("seen", {})[role] = len(msgs)
        jsave(sw / "state.json", st)
    return msgs


def tree(sw, role):
    return sw / "trees" / role


# ---------- mode manual (chat AI gratis) ----------
TEXT_SKIP = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".dwg", ".exe", ".dll", ".ico",
             ".mp4", ".woff", ".woff2", ".ttf", ".docx", ".xlsx", ".pptx", ".mp3", ".webp"}
FILE_RE = re.compile(r"^=== FILE: ([^\n]+?) ===[ \t]*\n(.*?)\n=== END FILE ===", re.S | re.M)
FILE_HEAD_RE = re.compile(r"^=== FILE: ([^\n]+?) ===", re.M)
POST_RE = re.compile(r"^=== POST @(\w+) ===[ \t]*\n(.*?)\n=== END POST ===", re.S | re.M)
VERDICT_RE = re.compile(r"^=== VERDICT: (PASS|FAIL) ===", re.M)

MANUAL_RULES = {
    "researcher": "Kamu hanya membaca. Balas dengan ringkasan riset berupa teks biasa: struktur proyek, "
                  "konvensi, bagian yang terkait tugas, dan saran pendekatan. JANGAN membuat blok FILE.",
    "builder": "Tulis kode fitur/logika. Setiap file yang dibuat atau diubah ditulis LENGKAP (bukan potongan) "
               "dalam blok FILE. Jangan mengubah file gaya/desain milik @designer; minta lewat blok POST.",
    "designer": "Tangani tampilan (gaya, layout, token desain). Setiap file yang dibuat atau diubah ditulis "
                "LENGKAP dalam blok FILE. Jangan mengubah logika milik @builder; minta lewat blok POST.",
    "reviewer": "JANGAN membuat blok FILE. Periksa DIFF dan isi proyek: cari bug, kasus tepi, bagian kurang "
                "rapi. Kirim tiap temuan dengan blok POST ke @builder atau @designer (sebut file dan "
                "perbaikan konkret). Akhiri dengan tepat satu baris === VERDICT: PASS === (tidak ada masalah) "
                "atau === VERDICT: FAIL ===.",
}

FORMAT_HELP = """FORMAT BALASAN (wajib; balasanmu dibaca program, bukan manusia):
- Membuat/mengubah file: tulis ISI LENGKAP file dengan format persis:
=== FILE: jalur/relatif/file.ext ===
(isi lengkap file)
=== END FILE ===
- Mengirim pesan ke agen lain ({targets}):
=== POST @builder ===
isi pesan
=== END POST ===
- Jangan menaruh baris berawalan === di dalam isi file. Di luar blok, tulis penjelasan singkat saja.
- Jangan bilang akan "mengerjakan nanti"; kerjakan sekarang di balasan ini."""


def manual_rules(role, team):
    if role == "builder" and "designer" not in team:
        return ("Tidak ada @designer di tim ini, jadi kamu menangani logika DAN tampilan (HTML/CSS, "
                "layout, gaya). Setiap file yang dibuat atau diubah ditulis LENGKAP dalam blok FILE.")
    if role == "reviewer" and "designer" not in team:
        return MANUAL_RULES["reviewer"].replace("@builder atau @designer", "@builder")
    return MANUAL_RULES[role]


def clip_set(text, tmp):
    try:
        if os.name == "nt":
            tmp.write_text(text, encoding="utf-8")
            q = str(tmp).replace("'", "''")
            cmd = f"Get-Content -Raw -Encoding UTF8 -LiteralPath '{q}' | Set-Clipboard"
            return subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                                  capture_output=True, timeout=30).returncode == 0
        for c in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
            if shutil.which(c[0]):
                return subprocess.run(c, input=text.encode("utf-8"), timeout=30).returncode == 0
    except Exception:
        pass
    return False


def clip_get():
    try:
        if os.name == "nt":
            cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"
            r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, timeout=30)
            return r.stdout.decode("utf-8", "replace").lstrip("﻿")
        for c in (["pbpaste"], ["wl-paste"], ["xclip", "-selection", "clipboard", "-o"]):
            if shutil.which(c[0]):
                return subprocess.run(c, capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    except Exception:
        pass
    return ""


def snapshot(cwd, limit):
    """Isi proyek (file yang dilacak git) dalam bentuk teks, dibatasi `limit` karakter."""
    files = sh(["git", "ls-files"], cwd=cwd).stdout.splitlines()
    parts, used, omitted = [], 0, []
    for f in files:
        p = Path(cwd) / f
        if p.suffix.lower() in TEXT_SKIP or not p.is_file():
            omitted.append(f"{f} (bukan teks)")
            continue
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            omitted.append(f"{f} (bukan teks)")
            continue
        if len(txt) > 20000 or used + len(txt) > limit:
            omitted.append(f"{f} (terlalu besar / melebihi batas konteks)")
            continue
        used += len(txt)
        parts.append(f"--- FILE: {f} ---\n{txt}\n--- AKHIR {f} ---")
    out = "Daftar file:\n" + ("\n".join(files) or "(proyek masih kosong)")
    if parts:
        out += "\n\n" + "\n\n".join(parts)
    if omitted:
        out += "\n\nTidak disertakan:\n" + "\n".join(omitted)
    return out


def build_manual_prompt(role, task, cwd, sw, msgs, limit, extra=""):
    desc = ROLES[role][0]
    st = jload(sw / "state.json", {})
    team = st.get("team", list(ROLES))
    targets = " ".join("@" + t for t in team) + " @all"
    research = ""
    if role != "researcher" and (sw / "research.md").exists():
        research = "\n\nHASIL RISET @researcher:\n" + (sw / "research.md").read_text(encoding="utf-8")[:15000]
    diff = ""
    if role == "reviewer":
        d = sh(["git", "diff", st.get("base", "HEAD"), "HEAD"], cwd=cwd, check=False).stdout
        diff = "\n\nPERUBAHAN (diff terhadap kondisi awal):\n" + (d[:30000] or "(tidak ada perubahan)")
    return f"""Kamu adalah @{role} dalam tim AI swarm yang bekerja paralel. Kamu tidak punya akses ke komputerku,
jadi semua yang kamu butuhkan ada di pesan ini.

TUGAS TIM:
{task}

PERANMU: {desc}
ATURAN: {manual_rules(role, team)}

{FORMAT_HELP.format(targets=targets)}

PAPAN PESAN BERSAMA (tangani pesan untuk @{role} atau @all):
{render(msgs)}{research}

ISI PROYEK SAAT INI:
{snapshot(cwd, limit)}{diff}{extra}
"""


def strip_fence(t):
    lines = t.split("\n")
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1])
    return t


def apply_reply(role, cwd, reply, sw):
    """Terapkan balasan chat. Mengembalikan daftar nama file yang terpotong."""
    reply = reply.replace("\r\n", "\n").lstrip("﻿")
    posts = POST_RE.findall(reply)
    for to, msg in posts:
        post(sw, role, to, msg.strip())
    if posts:
        print(f"  {len(posts)} pesan dikirim ke papan")
    if role == "researcher":
        (sw / "research.md").write_text(reply, encoding="utf-8")
        print("  riset disimpan")
        return []
    if role == "reviewer":
        v = VERDICT_RE.findall(reply)
        (sw / "verdict.txt").write_text(v[-1] if v else "FAIL", encoding="utf-8")
        print(f"  verdict: {v[-1] if v else 'FAIL (tidak ada baris VERDICT)'}")
        return []
    base = Path(cwd).resolve()
    done = []
    for name, body in FILE_RE.findall(reply):
        name = name.strip()
        dest = (base / name).resolve()
        if Path(name).is_absolute() or base not in dest.parents or ".git" in Path(name).parts:
            print(f"  DITOLAK (jalur tidak aman): {name}")
            done.append(name)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="\n") as f:
            f.write(strip_fence(body).rstrip("\n") + "\n")
        print(f"  file ditulis: {name}")
        done.append(name)
    heads = [h.strip() for h in FILE_HEAD_RE.findall(reply)]
    if not done and not posts:
        print("  PERINGATAN: tidak ada blok FILE/POST di balasan; format tidak diikuti.")
    return [h for h in heads if h not in done]


def autocommit(role, cwd, rnd):
    if role in ("builder", "designer"):
        if sh(["git", "status", "--porcelain"], cwd=cwd).stdout.strip():
            sh(["git", "add", "-A"], cwd=cwd)
            sh(["git", *IDENT, "commit", "-qm", f"swarm: {role} putaran {rnd}"], cwd=cwd)


def manual_agent(role, cwd, task, rnd, extra=""):
    r, sw = paths()
    cfg = jload(sw / "config.json", {})
    msgs = mark_seen(sw, role)
    for d in ("prompts", "replies"):
        (sw / d).mkdir(exist_ok=True)
    prompt = build_manual_prompt(role, task, cwd, sw, msgs, cfg.get("max_context_chars", 50000), extra)
    pf = sw / "prompts" / f"r{rnd}-{role}.md"
    pf.write_text(prompt, encoding="utf-8")
    fallback = sw / "replies" / f"r{rnd}-{role}.txt"
    log = sw / "replies" / f"r{rnd}-{role}.log.md"
    copied = clip_set(prompt, sw / "prompts" / ".clip.tmp")
    print(f"\n===== @{role}  (putaran {rnd}) =====")
    print("1. Buka CHAT BARU di claude.ai (satu chat = satu agen).")
    print("2. Tempel dengan Ctrl+V; prompt sudah disalin ke clipboard." if copied else
          f"2. Buka file ini, salin SELURUH isinya, tempel ke chat:\n   {pf}")
    print("3. Tunggu balasan selesai, lalu klik tombol Copy di bawah balasan.")
    print(f"   (Kalau tidak bisa lewat clipboard, simpan balasan ke: {fallback})")
    seen = {prompt.strip()}
    while True:
        input("4. Tekan Enter di sini setelah balasan disalin ... ")
        reply = clip_get().replace("\r\n", "\n").strip()
        if (not reply or reply in seen) and fallback.exists():
            reply = fallback.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
        if not reply or reply in seen:
            print("   Clipboard kosong atau belum berubah dari prompt. Salin balasannya dulu.")
            continue
        seen.add(reply)
        with open(log, "a", encoding="utf-8") as f:
            f.write(reply + "\n\n#### ----\n\n")
        cut = apply_reply(role, cwd, reply, sw)
        if not cut:
            break
        print(f"   Balasan TERPOTONG, file belum lengkap: {', '.join(cut)}")
        print("   Di chat yang sama ketik: 'kirim ulang HANYA file itu secara lengkap', salin, lalu Enter.")
    autocommit(role, cwd, rnd)
    print(f"[{role}] selesai")


def is_manual(cfg):
    return cfg.get("agent_cmd", [""])[0] == "manual"


def run_agents(jobs, task, rnd, extra=None):
    """jobs = [(role, cwd)]. Otomatis: paralel. Manual: berurutan, dipandu."""
    r, sw = paths()
    cfg = jload(sw / "config.json", {})
    extra = extra or {}
    if is_manual(cfg):
        for role, cwd in jobs:
            manual_agent(role, cwd, task, rnd, extra.get(role, ""))
        return
    codes = []
    ts = [threading.Thread(target=lambda ro=role, cw=cwd: codes.append(
          run_agent(ro, cw, task, rnd, extra.get(ro, "")))) for role, cwd in jobs]
    [t.start() for t in ts]
    [t.join() for t in ts]
    if 127 in codes:
        sys.exit("Perintah agen tidak ditemukan. Periksa agent_cmd di .swarm/config.json")


# ---------- perintah ----------
def cmd_init(a):
    r, sw = paths()
    sh(["git", "rev-parse", "HEAD"])  # butuh minimal 1 commit
    (sw / "logs").mkdir(parents=True, exist_ok=True)
    (sw / "trees").mkdir(exist_ok=True)
    cfg_f = sw / "config.json"
    cfg = jload(cfg_f, {})
    agent = a.agent or "claude"
    cfg["agent_cmd"] = PRESETS[agent] if agent in PRESETS else shlex.split(agent, posix=(os.name != "nt"))
    cfg["gates"] = a.gate if a.gate else cfg.get("gates", [])
    cfg.setdefault("max_rounds", 3)
    cfg.setdefault("timeout", 1800)
    cfg.setdefault("max_context_chars", 50000)  # batas isi proyek yang ikut di prompt (mode manual)
    jsave(cfg_f, cfg)
    excl = Path(sh(["git", "rev-parse", "--git-path", "info/exclude"], cwd=r).stdout.strip())
    excl = excl if excl.is_absolute() else r / excl
    excl.parent.mkdir(parents=True, exist_ok=True)
    if ".swarm/" not in (excl.read_text() if excl.exists() else ""):
        with open(excl, "a") as f:
            f.write("\n.swarm/\n")
    print(f"OK. Konfigurasi di {cfg_f}\n  agen : {cfg['agent_cmd']}\n  gate : {cfg['gates'] or '(kosong: reviewer menentukan sendiri)'}")


def cmd_add(a):
    r, sw = paths()
    if not (sw / "config.json").exists():
        cmd_init(argparse.Namespace(agent=None, gate=None))
    team = TEAMS.get(a.team)
    if not team:
        sys.exit("--team harus 1-4")
    base = sh(["git", "rev-parse", "HEAD"], cwd=r).stdout.strip()
    for role in [x for x in ("builder", "designer") if x in team] + ["integration"]:
        p = tree(sw, role)
        if p.exists():
            continue
        branch = f"swarm/{role}"
        sh(["git", "worktree", "add", "-B", branch, str(p), base], cwd=r)
    jsave(sw / "state.json", {"base": base, "team": team, "seen": {}})
    (sw / "board.jsonl").write_text("", encoding="utf-8")
    print("Tim siap:")
    for role in team:
        where = "repo utama (hanya-baca)" if role == "researcher" else \
            "folder integrasi" if role == "reviewer" else f".swarm/trees/{role}  [swarm/{role}]"
        print(f"  @{role:<10} {ROLES[role][0]}\n             -> {where}")


def build_prompt(role, task, cwd, sw, msgs):
    desc, rules = ROLES[role]
    me = f'python "{SELF}" post --from {role}'
    return f"""Kamu adalah @{role} dalam tim AI swarm yang bekerja paralel.

TUGAS TIM:
{task}

PERANMU: {desc}
ATURAN: {rules.format(sw=sw)}

Folder kerjamu: {cwd}
Jangan menyentuh folder kerja agen lain (di {sw}/trees).
Hasil riset (jika ada): {sw}/research.md

PAPAN PESAN BERSAMA (baca dulu; tangani pesan yang ditujukan ke @{role} atau @all):
{render(msgs)}

Kirim pesan ke agen lain dengan:
  {me} @builder "isi pesan"
(target: @researcher @builder @designer @reviewer @all)

Kerjakan sampai selesai, lalu tulis ringkasan singkat apa yang kamu lakukan.
"""


def run_agent(role, cwd, task, rnd, extra_gate_note=""):
    r, sw = paths()
    cfg = jload(sw / "config.json", {})
    msgs = mark_seen(sw, role)
    prompt = build_prompt(role, task, cwd, sw, msgs) + extra_gate_note
    cmd = list(cfg["agent_cmd"])
    use_arg = any("{prompt}" in c for c in cmd)
    cmd = [c.replace("{prompt}", prompt) for c in cmd]
    env = dict(os.environ, SWARM_AGENT=role, SWARM_HOME=str(sw), SWARM_SELF=str(SELF))
    log = sw / "logs" / f"r{rnd}-{role}.log"
    t0 = time.time()
    print(f"[{role}] mulai (putaran {rnd}) ...", flush=True)
    try:
        p = subprocess.run(cmd, input=None if use_arg else prompt, cwd=cwd, text=True,
                           capture_output=True, encoding="utf-8", errors="replace",
                           env=env, timeout=cfg.get("timeout", 1800))
        out, code = p.stdout + p.stderr, p.returncode
    except FileNotFoundError:
        out, code = f"Perintah agen tidak ditemukan: {cmd[0]}. Ubah agent_cmd di {sw}/config.json", 127
    except subprocess.TimeoutExpired:
        out, code = "timeout", 124
    log.write_text(out, encoding="utf-8")
    autocommit(role, cwd, rnd)  # commit otomatis kalau agen lupa
    print(f"[{role}] selesai {time.time()-t0:.0f}s, kode {code}  (log: {log})", flush=True)
    if code == 127:
        print(out, flush=True)
    return code


def integrate(r, sw, st):
    integ = tree(sw, "integration")
    sh(["git", "merge", "--abort"], cwd=integ, check=False)
    sh(["git", "reset", "--hard", st["base"]], cwd=integ)
    sh(["git", "clean", "-fdq"], cwd=integ)
    for b in ("builder", "designer"):
        if b in st["team"]:
            m = sh(["git", *IDENT, "merge", "--no-ff", "--no-edit", f"swarm/{b}"], cwd=integ, check=False)
            if m.returncode:
                sh(["git", "merge", "--abort"], cwd=integ, check=False)
                post(sw, "swarm", "builder", f"Konflik saat menggabungkan swarm/{b}: {m.stdout[-500:]}")
                return False
    return True


def run_gates(sw, integ, gates):
    failed = []
    for g in gates:
        p = sh(g, cwd=integ, check=False, shell=True)
        print(f"[gate] {'OK  ' if p.returncode == 0 else 'GAGAL'} {g}")
        if p.returncode:
            failed.append((g, (p.stdout + p.stderr)[-800:]))
    return failed


def cmd_run(a):
    r, sw = paths()
    st = jload(sw / "state.json", None)
    if not st:
        sys.exit("Belum ada tim. Jalankan: swarm add --team 4")
    cfg = jload(sw / "config.json", {})
    team, task = st["team"], a.task
    integ = tree(sw, "integration")
    if "researcher" in team:
        run_agents([("researcher", r)], task, 0)
    verdict = sw / "verdict.txt"
    for rnd in range(1, cfg.get("max_rounds", 3) + 1):
        st = jload(sw / "state.json", {})
        msgs = board(sw)
        workers = []
        for w in ("builder", "designer"):
            if w not in team:
                continue
            unread = [m for m in msgs[st["seen"].get(w, 0):] if m["to"] in (w, "all")]
            if rnd == 1 or unread:
                workers.append(w)
        run_agents([(w, tree(sw, w)) for w in workers], task, rnd)

        print(f"\n== Integrasi & review (putaran {rnd}) ==")
        ok = integrate(r, sw, st)
        if ok:
            failed = run_gates(sw, integ, cfg.get("gates", []))
            for g, out in failed:
                post(sw, "gate", "builder", f"Gate gagal: `{g}`\n{out}")
            ok = not failed
        if ok and "reviewer" in team:
            verdict.write_text("", encoding="utf-8")
            gates = cfg.get("gates", [])
            note = ("\n\nHASIL GATE OTOMATIS (dijalankan di laptop pengguna): semua lolos -> "
                    + ", ".join(gates)) if gates else \
                   "\n\nTidak ada gate otomatis yang dikonfigurasi; nilai dari membaca kode dan diff."
            run_agents([("reviewer", integ)], task, rnd, extra={"reviewer": note})
            ok = verdict.read_text(encoding="utf-8").strip().upper().startswith("PASS")
            if not ok and not any(m["from"] == "reviewer" for m in board(sw)[len(msgs):]):
                post(sw, "swarm", "builder", "Reviewer menolak tanpa catatan; cek log reviewer.")
        if ok:
            print("\nLOLOS. Gabungkan ke branch utama dengan: python swarm.py merge")
            return
        print(f"\nBelum lolos. Temuan di papan pesan ({rnd}/{cfg.get('max_rounds', 3)}).")
    print("\nBatas putaran habis. Lihat: python swarm.py board")


def cmd_post(a):
    r, sw = paths()
    post(sw, a.src, a.to, a.msg)
    print("terkirim")


def cmd_board(a):
    r, sw = paths()
    print(render(board(sw)))


def cmd_status(a):
    r, sw = paths()
    st = jload(sw / "state.json", None)
    if not st:
        sys.exit("Belum ada tim.")
    msgs = board(sw)
    print(f"base {st['base'][:8]} | pesan di papan: {len(msgs)}")
    for role in st["team"]:
        unread = [m for m in msgs[st["seen"].get(role, 0):] if m["to"] in (role, "all")]
        print(f"  @{role:<10} belum dibaca: {len(unread)}")


def cmd_merge(a):
    r, sw = paths()
    out = sh(["git", *IDENT, "merge", "--no-ff", "--no-edit", "swarm/integration"], cwd=r, check=False)
    print(out.stdout + out.stderr)


def cmd_clean(a):
    r, sw = paths()
    for role in ("builder", "designer", "integration"):
        sh(["git", "worktree", "remove", "--force", str(tree(sw, role))], cwd=r, check=False)
        sh(["git", "branch", "-D", f"swarm/{role}"], cwd=r, check=False)
    for f in ("state.json", "board.jsonl", "verdict.txt", "research.md"):
        (sw / f).unlink(missing_ok=True)
    print("Bersih. config.json dipertahankan.")


def main():
    p = argparse.ArgumentParser(prog="swarm", description=__doc__.split("\n")[0])
    s = p.add_subparsers(dest="c", required=True)
    x = s.add_parser("init"); x.add_argument("--agent", help="manual | claude | gemini | codex | perintah kustom")
    x.add_argument("--gate", action="append", help="perintah QA (boleh berulang), mis. 'npm test'"); x.set_defaults(f=cmd_init)
    x = s.add_parser("add"); x.add_argument("--team", type=int, default=4); x.set_defaults(f=cmd_add)
    x = s.add_parser("run"); x.add_argument("task"); x.set_defaults(f=cmd_run)
    x = s.add_parser("post"); x.add_argument("--from", dest="src", default=os.environ.get("SWARM_AGENT", "kamu"))
    x.add_argument("to"); x.add_argument("msg"); x.set_defaults(f=cmd_post)
    for n, f in (("board", cmd_board), ("status", cmd_status), ("merge", cmd_merge), ("clean", cmd_clean)):
        s.add_parser(n).set_defaults(f=f)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
