# GE5072 Score Check

Students type their own code (S-XXXX) and see their GE5072/GE072 คะแนนเก็บ (อาจารย์ไทย, เต็ม 45),
Bonus Part A/B, and the topped-up total (max 45), using the method announced in Teams on 26 Nov 2026.

## Privacy

- `scores.enc.json` holds no names, no student IDs and no readable scores. Each student's row is
  encrypted (AES-256-GCM) with a key derived from that student's own code (PBKDF2-SHA256), and
  the row's lookup id is derived from the same code. The page decrypts one row in the browser;
  nothing is sent anywhere.
- Codes are only 4 characters, so this stops casual browsing, not a determined brute-force attempt.
  The data is the same pseudonymised extract students already see in the shared student-view file.
- `S-TEST` is a demo row with made-up numbers.

## Updating the scores

    cd ~/ge5072-score-check
    /opt/homebrew/bin/python3.11 build_scores.py --push

The build first reads the score file (`GE5072 (Aj.Mew) Scores.xlsx`), which makes OneDrive bring
down the current version, then runs `ge5072_pseudonymise.py --if-changed` to refresh the extract.
The page's "อัปเดตล่าสุด" time is the score file's last save. If the Mac's copy looks stuck on an
old save (compare with the file's version history in OneDrive), restart OneDrive and build again.
GitHub Pages redeploys in about a minute. The build refuses to run if a new exercise column
(Ex 12+) appears, because the Part A total (65) and the 26 Nov post would then be out of date.

A column that nobody has a non-zero mark in yet (Course Evaluation, Part B, today) shows as
"รอบันทึก" instead of 0, and is left out of the total until it is entered.

Final Project: since 2 Dec 2026 the tracker's Final Projects column holds the full /10 (written /8 +
presentation /2). The page splits it into "Company Profile & Describing Trend" /8 and "Presentation" /2
using `Pseudonymisation/shareable/GE5072_FP_Presentation.csv` (Code + presentation points only), which
`Pseudonymisation/fp_presentation_extract.py` writes from the Final Project grading workbook. After any
grading change, run that script first, then the build; the build stops if a total does not fit its
presentation points. (`FP_PRESENTATION_PENDING = True` is the older mode: column = written /8 only,
Presentation shown as "เร็ว ๆ นี้".)

Busuu is shown with one decimal (6.0, 6.2, 10.0), as in the coordinator's Busuu file.
