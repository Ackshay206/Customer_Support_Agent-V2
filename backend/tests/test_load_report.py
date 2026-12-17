"""Tests for the load-test report: Locust's CSVs into one row per user count."""
import csv

from load.report import report_markdown, summaries

STATS_COLUMNS = ["Type", "Name", "Request Count", "Failure Count", "Requests/s", "50%", "95%"]


def write_csv(path, columns, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def stats_row(name, count, failures, rate, p50, p95):
    return {"Type": "SSE", "Name": name, "Request Count": count, "Failure Count": failures, "Requests/s": rate,
            "50%": p50, "95%": p95}


def write_run(tmp_path, users, failures=()):
    write_csv(tmp_path / f"u{users}_stats.csv", STATS_COLUMNS, [
        stats_row("POST /chat", 100, 0, 2.0, 10, 40),
        stats_row("policy: first token", 60, 0, 1.2, 2600, 2900),
        stats_row("policy: reply", 60, 2, 1.2, 2700, 3000),
        stats_row("credit: reply", 30, 0, 0.6, 5200, 5600),
        stats_row("interrupt: reply", 10, 0, 0.2, 3500, 3900),
    ])
    write_csv(tmp_path / f"u{users}_failures.csv", ["Method", "Name", "Error", "Occurrences"], list(failures))


def test_each_user_count_becomes_one_summary_in_numeric_order(tmp_path):
    for users in (100, 25):
        write_run(tmp_path, users)
    rows = summaries(tmp_path)
    assert [row["users"] for row in rows] == [25, 100]
    assert rows[0]["turns_per_second"] == 2.0
    assert rows[0]["failed"] == 2 / 100


def test_the_report_shows_reply_times_in_seconds_and_the_errors(tmp_path):
    write_run(tmp_path, 50, failures=[{"Method": "SSE", "Name": "policy: reply", "Error": "RuntimeError('busy')",
                                       "Occurrences": 2}])
    text = report_markdown(summaries(tmp_path))
    assert "| 50 | 2.0 | 2.0% | 2.7 / 3.0 | 5.2 / 5.6 | 3.5 / 3.9 | 40 |" in text
    assert "- 50 users: busy ×2" in text
