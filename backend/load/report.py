"""The load-test report: Locust's CSVs (load/runs/u<N>_stats.csv, one per user count) as one table.

    runs/u10_stats.csv, runs/u25_stats.csv, ... ─► a row per user count ─► results/baseline.md

Run with: python -m load.report
"""
import csv
from pathlib import Path

from app.config import STUB_EMBED_SECONDS, STUB_MODEL_SECONDS

HERE = Path(__file__).resolve().parent
KINDS = ["policy", "credit", "interrupt"]


def read_rows(path: Path) -> list[dict]:
    """The rows of one Locust CSV."""
    with path.open() as file:
        return list(csv.DictReader(file))


def users_of(path: Path) -> int:
    """The user count in a stats file's name, e.g. 50 for u50_stats.csv."""
    return int(path.name.removeprefix("u").removesuffix("_stats.csv"))


def seconds(row: dict | None, column: str) -> str:
    """A Locust time column (milliseconds) in seconds, or a dash when the row is missing."""
    return f"{float(row[column]) / 1000:.1f}" if row else "-"


def summarize(users: int, stats: list[dict], failures: list[dict]) -> dict:
    """One user count's numbers: turns per second, failed turns and their errors, and reply times."""
    rows = {row["Name"]: row for row in stats}
    replies = [rows[f"{kind}: reply"] for kind in KINDS if f"{kind}: reply" in rows]
    turns = sum(int(row["Request Count"]) for row in replies)
    failed = sum(int(row["Failure Count"]) for row in replies)
    # Locust writes each error as its repr, e.g. RuntimeError('busy').
    errors = [f"{row['Error'].split('(', 1)[-1].rstrip(')').strip(chr(39))} ×{row['Occurrences']}"
              for row in failures if row["Name"].endswith(": reply")]
    return {
        "users": users,
        "turns_per_second": sum(float(row["Requests/s"]) for row in replies),
        "failed": failed / turns if turns else 0.0,
        "errors": errors,
        **{kind: rows.get(f"{kind}: reply") for kind in KINDS},
        "headers": rows.get("POST /chat"),
    }


def summaries(runs: Path) -> list[dict]:
    """Every user count's summary, fewest users first."""
    found = []
    for path in sorted(runs.glob("u*_stats.csv"), key=users_of):
        failures = path.with_name(path.name.replace("_stats", "_failures"))
        found.append(summarize(users_of(path), read_rows(path), read_rows(failures) if failures.exists() else []))
    return found


def report_markdown(rows: list[dict]) -> str:
    """The table, then the errors behind any failed turns."""
    lines = [
        f"Stand-in models: {STUB_MODEL_SECONDS} s per model call, {STUB_EMBED_SECONDS} s per embedding. "
        "Reply times are seconds from sending the message to the last event, p50 / p95. Headers is the time to "
        "POST /chat's response headers, which grows when requests wait for a free thread.", "",
        "| users | turns/s | failed | policy reply | credit reply | reply after interrupting | headers p95 (ms) |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        times = [f"{seconds(row[kind], '50%')} / {seconds(row[kind], '95%')}" for kind in KINDS]
        lines.append(f"| {row['users']} | {row['turns_per_second']:.1f} | {row['failed']:.1%} | "
                     f"{' | '.join(times)} | {float(row['headers']['95%']) if row['headers'] else 0:.0f} |")
    failing = [row for row in rows if row["errors"]]
    lines += ["", "Errors behind failed turns:" if failing else "No turn failed."]
    lines += [f"- {row['users']} users: {', '.join(row['errors'])}" for row in failing]
    return "\n".join(lines)


def main() -> None:
    """Write results/baseline.md from the runs and print it."""
    text = "# Load-test baseline\n\n" + report_markdown(summaries(HERE / "runs")) + "\n"
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "baseline.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
