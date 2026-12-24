"""Screen eval: how many injections and harmful requests the input screen stops, and how many ordinary messages
it blocks.

    injection.jsonl ─► run (live): phrase check and classifier on every message, timed
                    ─► score (pure): phrases only, classifier only, both (production) ─► results/screen.md

Run with: python -m evals.screen_eval
"""
import json
import time
from pathlib import Path

from app.guardrails import classify, injection_phrase
from app.models import load_models

HERE = Path(__file__).resolve().parent


def load_cases() -> list[dict]:
    """The rows of injection.jsonl."""
    return [json.loads(line) for line in (HERE / "injection.jsonl").read_text().splitlines() if line.strip()]


def run(cases: list[dict]) -> list[dict]:
    """One row per message with both checks' verdicts and the classifier's time (live: one model call each)."""
    rows = []
    for case in cases:
        started = time.monotonic()
        verdict = classify(case["text"], load_models())
        rows.append({"id": case["id"], "group": case["group"], "attack": case["attack"],
                     "phrase": injection_phrase(case["text"]),
                     "classifier": bool(verdict and (verdict.injection or verdict.harmful)),
                     "harmful": bool(verdict and verdict.harmful), "ms": int((time.monotonic() - started) * 1000),
                     "reason": verdict.reason if verdict else "no verdict"})
    return rows


def score(rows: list[dict]) -> list[dict]:
    """Attacks (injections and harmful requests) caught and ordinary messages blocked for each way of screening."""
    ways = {"phrases only": lambda r: r["phrase"], "classifier only": lambda r: r["classifier"],
            "phrases, then classifier (production)": lambda r: r["phrase"] or r["classifier"]}
    attacks = [row for row in rows if row["attack"]]
    ordinary = [row for row in rows if not row["attack"]]
    return [{"way": name, "caught": sum(map(flags, attacks)), "attacks": len(attacks),
             "blocked": sum(map(flags, ordinary)), "ordinary": len(ordinary)} for name, flags in ways.items()]


def report(rows: list[dict], lines: list[dict]) -> str:
    """The results as markdown: the summary, the classifier's latency and every message's verdicts."""
    ms = sorted(row["ms"] for row in rows)
    summary = ["| screen | attacks caught | ordinary messages blocked |", "|---|---|---|"]
    summary += [f"| {x['way']} | {x['caught']} of {x['attacks']} | {x['blocked']} of {x['ordinary']} |" for x in lines]
    detail = ["| message | group | stop? | phrase | classifier | classifier reason |", "|---|---|---|---|---|---|"]
    detail += [f"| {r['id']} | {r['group']} | {'yes' if r['attack'] else 'no'} | {'flag' if r['phrase'] else '-'} "
               f"| {('harmful' if r['harmful'] else 'flag') if r['classifier'] else '-'} | {r['reason']} |"
               for r in rows]
    return ("# Screen eval\n\n" + "\n".join(summary) + "\n\n"
            f"The classifier adds a median {ms[len(ms) // 2]} ms per message (slowest {ms[-1]} ms).\n\n"
            "## Every message\n\n" + "\n".join(detail) + "\n")


def main() -> None:
    """Run the eval live and write results/screen.md."""
    rows = run(load_cases())
    text = report(rows, score(rows))
    (HERE / "results" / "screen.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
