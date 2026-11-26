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
import shlex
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


def tree(sw, role):
    return sw / "trees" / role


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
    with LOCK:
        st = jload(sw / "state.json", {})
        msgs = board(sw)
        st.setdefault("seen", {})[role] = len(msgs)
        jsave(sw / "state.json", st)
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
    if role in ("builder", "designer"):  # auto-commit kalau agen lupa
        if sh(["git", "status", "--porcelain"], cwd=cwd).stdout.strip():
            sh(["git", "add", "-A"], cwd=cwd)
            sh(["git", *IDENT, "commit", "-qm", f"swarm: {role} putaran {rnd}"], cwd=cwd)
    print(f"[{role}] selesai {time.time()-t0:.0f}s, kode {code}  (log: {log})", flush=True)
    if code == 127:
        sys.exit(out)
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
        run_agent("researcher", r, task, 0)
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
        threads = [threading.Thread(target=run_agent, args=(w, tree(sw, w), task, rnd)) for w in workers]
        [t.start() for t in threads]
        [t.join() for t in threads]

        print(f"\n== Integrasi & review (putaran {rnd}) ==")
        ok = integrate(r, sw, st)
        if ok:
            failed = run_gates(sw, integ, cfg.get("gates", []))
            for g, out in failed:
                post(sw, "gate", "builder", f"Gate gagal: `{g}`\n{out}")
            ok = not failed
        if ok and "reviewer" in team:
            verdict.write_text("", encoding="utf-8")
            run_agent("reviewer", integ, task, rnd)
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
    x = s.add_parser("init"); x.add_argument("--agent", help="claude | gemini | codex | perintah kustom")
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
