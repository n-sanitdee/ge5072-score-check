#!/usr/bin/env python3
"""Build scores.enc.json for the GE5072 Score Check page.

Reads the pseudonymised extract (Code + scores, no names, no student IDs) that
ge5072_pseudonymise.py writes, and encrypts each student's row with a key
derived from that student's own code. The published file therefore holds no
readable scores: the page can open a row only when someone types its code.

    python3 build_scores.py           # rebuild scores.enc.json
    python3 build_scores.py --push    # rebuild, commit, push (Pages redeploys)

It first runs ge5072_pseudonymise.py --if-changed (which pulls the current score file
from OneDrive and regenerates the extract if it changed). The page's "อัปเดตล่าสุด" time is
the score file's last save.
"""
import argparse
import base64
import csv
import datetime as dt
import hashlib
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ONEDRIVE = Path.home() / "Library/CloudStorage/OneDrive-UniversityoftheThaiChamberofCommerce"
SRC = ONEDRIVE / "Pseudonymisation/shareable/GE5072_Scores_Analysis.csv"
MASTER = ONEDRIVE / "GE5072 (Aj.Mew) Scores.xlsx"
PSEUDO = ONEDRIVE / "Pseudonymisation"
GEN_PY = "/opt/homebrew/bin/python3.11"
HERE = Path(__file__).resolve().parent
OUT = HERE / "scores.enc.json"

ITERATIONS = 150_000
ALPHABET = set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")

# key in the page -> column in the extract (header text as the generator writes it)
COLUMNS = {
    "att": "Attendance (10%)",
    "eval": "Evaluation (2.5%)",
    "a1": "Assignment 1 (2.5%)",
    "a2": "Assignment 2 (2.5%)",
    "a3": "Assignment 3 (2.5%)",
    "fp": "Final Projects (10%)",
    "quiz": "Quiz (5%)",
    "busuu": "Busuu (10%)",
    "partA": "Bonus Points (Part A)",
    "partB": "Bonus Points (Part B: 75)",
}
# Final Projects (10%) = Company Profile & Describing Trend /8 + presentation /2.
# Since 2 Dec 2026 the tracker column holds the full /10. FP_PRESENTATION_PENDING = True is the
# older mode (column = written /8 only, Presentation shown as "เร็ว ๆ นี้").
FP_PRESENTATION_PENDING = False
# Presentation points per code (no names/IDs), written by Pseudonymisation/fp_presentation_extract.py
# from the Final Project grading workbook. With it, the page splits the /10 into the two parts.
PRES_SRC = ONEDRIVE / "Pseudonymisation/shareable/GE5072_FP_Presentation.csv"

# Part A catalogue as announced in Teams on 26 Nov 2026: 65 points in all.
EXERCISES = {f"Ex {i}": (15 if i == 3 else 5) for i in range(1, 12)}
PART_A_TOTAL = 65
# Teams week channel each exercise was posted in (same table as EXERCISE_WEEKS in
# ge5072_pseudonymise.py, which labels the student view "Ex 1 (Wk 2)").
EXERCISE_WEEKS = {"Ex 1": 2, "Ex 2": 2, "Ex 3": 3, "Ex 4": 4, "Ex 5": 5, "Ex 6": 5,
                  "Ex 7": 6, "Ex 8": 7, "Ex 9": 9, "Ex 10": 10, "Ex 11": 11}

# Demo row so the teacher can try the live page without a student's code.
DEMO_CODE = "S-TEST"
DEMO = {"g": "TEST", "demo": True,
        "att": 9.5, "eval": None, "a1": 2.5, "a2": 2.5, "a3": None, "fp": 9.5, "fpPres": 2,
        "quiz": 4, "busuu": 10, "partA": 40, "partB": None,
        "ex": {"Ex 1": 5, "Ex 2": 5, "Ex 3": 15, "Ex 5": 5, "Ex 6": 5, "Ex 8": 5}}


def num(v):
    v = (v or "").strip()
    if not v:
        return None
    try:
        f = float(v)
    except ValueError:
        return v  # e.g. "Submitted" = handed in, not graded yet
    return int(f) if f.is_integer() else round(f, 2)


def derive(code, salt):
    bits = hashlib.pbkdf2_hmac("sha256", code.encode(), salt, ITERATIONS, dklen=48)
    return bits[:32], bits[32:].hex()  # AES key, lookup id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="commit and push after building")
    ap.add_argument("--no-regen", action="store_true",
                    help="use the extract as it is (skip ge5072_pseudonymise.py --if-changed)")
    args = ap.parse_args()

    if not MASTER.exists():
        sys.exit(f"Missing {MASTER}")
    # The local master is an OneDrive placeholder: until something reads it, it keeps an
    # old size and date. Reading it pulls the current cloud copy, so its modified time is
    # then the score file's real last save, which is what the page shows as "updated".
    with MASTER.open("rb") as f:
        while f.read(1 << 20):
            pass
    master_mtime = MASTER.stat().st_mtime
    if not args.no_regen:
        r = subprocess.run([GEN_PY, "ge5072_pseudonymise.py", "--if-changed"], cwd=PSEUDO,
                           capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("ge5072_pseudonymise.py failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])
        if MASTER.stat().st_mtime != master_mtime:
            sys.exit("The score file changed while building; run again.")
    if not SRC.exists():
        sys.exit(f"Missing {SRC}")
    if args.no_regen and master_mtime > SRC.stat().st_mtime + 120:
        print("WARNING: the score file is newer than the extract; the page may show old scores.")

    with SRC.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    header = rows[0].keys() if rows else []
    missing = [c for c in list(COLUMNS.values()) + list(EXERCISES) if c not in header]
    if missing:
        sys.exit(f"Extract is missing column(s): {missing}")
    extra_ex = [c for c in header if c.startswith("Ex ") and c not in EXERCISES]
    assert set(EXERCISE_WEEKS) == set(EXERCISES), "EXERCISE_WEEKS must list every exercise"
    if extra_ex:
        sys.exit(f"New exercise column(s) {extra_ex}: update EXERCISES / PART_A_TOTAL "
                 "(and the 26 Nov post, which says 65) before rebuilding.")

    records = {}
    for r in rows:
        code = r["Code"].strip().upper()
        if not (code.startswith("S-") and len(code) == 6 and set(code[2:]) <= ALPHABET):
            sys.exit(f"Unexpected code format: {code!r}")
        rec = {"g": r["Group_Reg"].strip()}
        for k, col in COLUMNS.items():
            rec[k] = num(r[col])
        rec["ex"] = {e: num(r[e]) for e in EXERCISES if num(r[e]) not in (None, 0)}
        # Class Participation points added by the teacher in reg (tracker column "CP Adjustment").
        if num(r.get("CP Adjustment")):
            rec["cpAdj"] = num(r["CP Adjustment"])
        records[code] = rec
    if DEMO_CODE in records:
        sys.exit("A real student holds S-TEST; pick another demo code.")
    over8 = [c for c, rec in records.items() if isinstance(rec["fp"], (int, float)) and rec["fp"] > 8]
    if FP_PRESENTATION_PENDING and over8:
        sys.exit(f"{len(over8)} Final Project mark(s) are above 8, so presentation points look entered. "
                 "Set FP_PRESENTATION_PENDING = False in build_scores.py, then rebuild.")
    fp_pres = False
    if not FP_PRESENTATION_PENDING and PRES_SRC.exists():
        with PRES_SRC.open(encoding="utf-8-sig") as f:
            pres = {r["Code"].strip().upper(): num(r["Presentation"]) for r in csv.DictReader(f)}
        bad = []
        for code, rec in records.items():
            p = pres.get(code)
            fp = rec["fp"]
            if isinstance(fp, (int, float)):
                if p is None or p > fp or fp - p > 8:
                    bad.append((code, fp, p))
                rec["fpPres"] = p
            elif p not in (None, 0):
                bad.append((code, fp, p))
        if bad:
            sys.exit(f"{len(bad)} Final Project total(s) do not fit their presentation points "
                     f"(run fp_presentation_extract.py after grading changes): {bad[:5]}")
        fp_pres = True

    # A column nobody has a non-zero mark in has not been entered yet (e.g. the
    # course evaluation, pasted at the end of semester): show it as pending, not 0.
    pending = [k for k in COLUMNS
               if not any(isinstance(rec[k], (int, float)) and rec[k] != 0 for rec in records.values())]
    records[DEMO_CODE] = DEMO

    # Every build uses a fresh salt, so the file always changes. Skip the rebuild
    # when the scores themselves are unchanged (hash kept locally, not published).
    updated = dt.datetime.fromtimestamp(master_mtime).strftime("%Y-%m-%dT%H:%M")
    digest = hashlib.sha256(json.dumps([records, pending, FP_PRESENTATION_PENDING, fp_pres, updated, EXERCISE_WEEKS], sort_keys=True).encode()).hexdigest()
    stamp = HERE / ".last_data_hash"
    if OUT.exists() and stamp.exists() and stamp.read_text().strip() == digest:
        print("Scores unchanged since the last build; nothing to do.")
        return

    salt = secrets.token_bytes(16)
    out = {}
    for code, rec in records.items():
        key, rid = derive(code, salt)
        iv = secrets.token_bytes(12)
        ct = AESGCM(key).encrypt(iv, json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode(), None)
        out[rid] = [base64.b64encode(iv).decode(), base64.b64encode(ct).decode()]

    doc = {"v": 1, "updated": updated, "iter": ITERATIONS,
           "salt": base64.b64encode(salt).decode(), "pending": pending, "fpSplit": FP_PRESENTATION_PENDING,
           "fpPres": fp_pres,
           "exercises": EXERCISES, "weeks": EXERCISE_WEEKS, "partATotal": PART_A_TOTAL,
           "records": dict(sorted(out.items()))}
    OUT.write_text(json.dumps(doc, separators=(",", ":")) + "\n")
    stamp.write_text(digest + "\n")
    print(f"{len(records) - 1} students (+ demo {DEMO_CODE}) -> {OUT.name}; "
          f"data as of {updated}; pending: {', '.join(pending) or 'none'}")

    if args.push:
        os.chdir(HERE)
        subprocess.run(["git", "add", "scores.enc.json"], check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            print("Nothing changed; not pushing.")
            return
        subprocess.run(["git", "commit", "-m", f"Update scores (data as of {updated})"], check=True)
        subprocess.run(["git", "push"], check=True)
        print("Pushed. GitHub Pages redeploys in about a minute.")


if __name__ == "__main__":
    main()
