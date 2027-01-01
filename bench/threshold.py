"""Choose the meaning matcher's threshold on the calibration phrases of bench/examples.py, never
on the test sentences. A phrase gets its job only when its score is above the threshold.

The rule, fixed before any model is run: the lowest threshold at which no no-job phrase gets a
job. If that loses more than half of the right ones, it is reported as it is, and not loosened.
"""
import math

from rex.capabilities import CAPABILITIES


def _check(scored):
    scored = list(scored)
    for item in scored:
        if type(item) is not tuple or len(item) != 3:
            raise ValueError("each one is (score, job, right job)")
        score, job, right = item
        if type(score) not in (int, float) or not math.isfinite(score):
            raise ValueError("a score is a finite number")
        if job is not None and job not in CAPABILITIES or (
                right is not None and right not in CAPABILITIES):
            raise ValueError("a job is a name from the registry, or None")
    if not any(right is None for _, _, right in scored):
        raise ValueError("no no-job phrase")
    if all(right is None for _, _, right in scored):
        raise ValueError("no phrase with a right job")
    return scored


def _row(scored, threshold):
    row = dict.fromkeys(("right", "wrong", "missed", "no_job_kept", "no_job_given_a_job"), 0)
    for score, job, right in scored:
        given = job is not None and (threshold is None or score > threshold)
        if right is None:
            row["no_job_given_a_job" if given else "no_job_kept"] += 1
        else:
            row["missed" if not given else "right" if job == right else "wrong"] += 1
    return {"threshold": threshold, **row}


def choose(scored):
    """scored: (score, job, right job) for each calibration phrase. job is the matcher's nearest
    job, or None for no job; the right job is None for a no-job phrase. Gives the curve, a row
    with no threshold and then one at each score that has a job, and the chosen threshold."""
    scored = _check(scored)
    given = sorted({score for score, job, _ in scored if job is not None})
    curve = [_row(scored, threshold) for threshold in (None, *given)]
    no_job = [score for score, job, right in scored if right is None and job is not None]
    chosen = max(no_job) if no_job else None
    right = _row(scored, chosen)["right"]
    before = curve[0]["right"]
    return {"curve": curve, "threshold": chosen, "right": right,
            "right_with_no_threshold": before, "lost": before - right,
            "loses_half": before - right > before / 2}
