#!/usr/bin/env python3
"""Agen palsu untuk uji coba swarm TANPA AI sungguhan.
Pakai:  python swarm.py init --agent "python fake_agent.py"
Builder sengaja membuat bug di putaran 1; reviewer menolak; builder memperbaiki di putaran 2.
"""
import os, subprocess, sys
from pathlib import Path

prompt = sys.stdin.read()
role = os.environ["SWARM_AGENT"]
sw = Path(os.environ["SWARM_HOME"])
me = [sys.executable, os.environ["SWARM_SELF"], "post", "--from", role]

if role == "researcher":
    (sw / "research.md").write_text("Proyek kecil, satu modul app.py. Tambahkan fungsi total().\n")
elif role == "builder":
    fix = "FIX:" in prompt or "Gate gagal" in prompt
    Path("app.py").write_text(f"def total(a, b):\n    return a {'+' if fix else '-'} b\n")
elif role == "designer":
    Path("style.css").write_text(":root { --warna-utama: #1d4ed8; }\n")
elif role == "reviewer":
    bug = "a - b" in Path("app.py").read_text()
    if bug:
        subprocess.run(me + ["@builder", "FIX: total() mengurangi, seharusnya menjumlah"], check=True)
    (sw / "verdict.txt").write_text("FAIL" if bug else "PASS")
print(f"{role} selesai")
