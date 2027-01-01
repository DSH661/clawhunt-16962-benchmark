# -*- coding: utf-8 -*-
"""M5 checkpoint: end-to-end fresh verifier runs (reference 40/40, initial 18/40) + reference patch byte-identical."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib


def last_line(text):
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return lines[-1] if lines else ""


def main():
    det = {}
    env = _lib.env_with_db()
    env["EMR_VERIFY_SCALE"] = "small"
    tmp = tempfile.mkdtemp(prefix="emr_ckpt_m5_")
    try:
        r_ref = _lib.run([_lib.PY, "-X", "utf8", "verifier/run_verifier.py", "--target", "solution/reference", "--out", os.path.join(tmp, "ref.json")], env=env, timeout=900)
        r_ini = _lib.run([_lib.PY, "-X", "utf8", "verifier/run_verifier.py", "--target", "task/initial", "--out", os.path.join(tmp, "ini.json")], env=env, timeout=900)
        ref = json.loads(Path(tmp, "ref.json").read_text(encoding="utf-8")) if os.path.isfile(os.path.join(tmp, "ref.json")) else {}
        ini = json.loads(Path(tmp, "ini.json").read_text(encoding="utf-8")) if os.path.isfile(os.path.join(tmp, "ini.json")) else {}
        det["ref_summary"] = last_line(r_ref.stdout)
        det["ini_summary"] = last_line(r_ini.stdout)
        det["ref_ok"] = ref.get("summary", {}).get("passed") == 40 and ref.get("summary", {}).get("failed") == 0
        det["ini_ok"] = ini.get("summary", {}).get("passed") == 18 and ini.get("summary", {}).get("failed") == 22
        # reference-solution.patch: apply on a copy of task/initial, compare byte-for-byte with solution/reference
        patch = _lib.PKG / "solution" / "reference-solution.patch"
        ws = Path(tmp) / "ws"
        shutil.copytree(_lib.PKG / "task" / "initial", ws, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        r = subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--whitespace=nowarn", str(patch)], cwd=str(ws), capture_output=True, text=True)
        det["patch_apply_rc"] = r.returncode
        diffs = []
        if r.returncode == 0:
            refroot = _lib.PKG / "solution" / "reference"
            for dp, dn, fn in os.walk(ws):
                dn[:] = [d for d in dn if d != "__pycache__"]
                for f in fn:
                    if f.endswith(".pyc"):
                        continue
                    rel = os.path.relpath(os.path.join(dp, f), ws)
                    if not (refroot / rel).is_file() or (refroot / rel).read_bytes() != (ws / rel).read_bytes():
                        diffs.append(rel)
            for dp, dn, fn in os.walk(refroot):
                dn[:] = [d for d in dn if d != "__pycache__"]
                for f in fn:
                    if f.endswith(".pyc"):
                        continue
                    rel = os.path.relpath(os.path.join(dp, f), refroot)
                    if not (ws / rel).is_file():
                        diffs.append("missing:" + rel)
        det["patch_diffs"] = diffs[:5]
        det["patch_ok"] = r.returncode == 0 and not diffs
        ok = det["ref_ok"] and det["ini_ok"] and det["patch_ok"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _lib.finish("M5", "end-to-end (small): fresh verifier reference 40/40 + initial 18/40 + reference patch byte-identical", ok, det)


if __name__ == "__main__":
    main()
