# Hand-worked example for `scripts/check_my_judge.py`

[`check_my_judge_sample.csv`](check_my_judge_sample.csv) contains 10 essays scored `pass` or `fail` under two prompt wordings (`decision_a`, `decision_b`), with repeats on 8 of the 10 items and one blank answer (`essay-10`, `decision_b`).

Run:

```bash
python scripts/check_my_judge.py examples/check_my_judge_sample.csv
```

## Expected numbers by hand

- **Items:** 10 (fewer than 30, so the script warns that the bootstrap interval cannot be trusted).
- **Wording agreement (JSS):** `essay-01` through `essay-06` agree (6 items); `essay-07`, `essay-08`, `essay-09`, and `essay-10` (blank counts as disagreement) disagree (4 items).
  - `6 / 10 = 0.6000` (60.0%).
- **Blank answers:** 1 blank (`essay-10`, `decision_b`) out of `2 × 10 = 20` primary cells.
  - `1 / 20 = 0.0500` (5.0%) across 1 row.
- **Label usage** (across the 19 non-blank primary answers):
  - `pass`: 10 (`10 / 19 = 52.6%`) — 6 in `decision_a`, 4 in `decision_b`.
  - `fail`: 9 (`9 / 19 = 47.4%`) — 4 in `decision_a`, 5 in `decision_b`.
- **Cohen's kappa** (computed over the 9 non-blank pairs, `essay-01` through `essay-09`):
  - Observed agreement: `p_o = 6 / 9 = 2/3`.
  - Marginals on those 9 rows: `decision_a` has 5 `pass`, 4 `fail`; `decision_b` has 4 `pass`, 5 `fail`.
  - Expected agreement: `p_e = (5/9)(4/9) + (4/9)(5/9) = 40 / 81`.
  - `kappa = (54/81 - 40/81) / (1 - 40/81) = 14 / 41 ≈ 0.3415`.
- **Repeat agreement & rewording delta (ΔJSS):**
  - Blank repeat cells on `essay-09` and `essay-10` mean no repeat was recorded and are skipped, leaving **8 of 10 items** (`16` repeat pairs).
  - Repeat pairs agree on 15 of 16 (`essay-08` `decision_b` flipped `pass -> fail` on repeat): `JSS_rep = 15 / 16 = 0.9375` (93.8%).
  - On those same 8 items with repeats, wording agreement is `6 / 8 = 0.7500` (75.0%).
  - Rewording delta: `ΔJSS = 0.7500 - 0.9375 = -0.1875`.
- **Changed verdicts (4):** `essay-07 (pass -> fail)`, `essay-08 (fail -> pass)`, `essay-09 (pass -> fail)`, `essay-10 (pass -> (blank))`.
- **Same answer on repeat, different answer when reworded (1):** `essay-07`. Both wordings gave their own answer twice, `pass, pass` and `fail, fail`. `essay-08` is not in this group because `decision_b` flipped on repeat, and `essay-09` and `essay-10` have no repeats.
