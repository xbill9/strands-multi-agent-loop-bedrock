"""Counts for results/batch.jsonl, computed here so the article quotes them.

python3 eval/summary.py [results/batch.jsonl]
"""

import json
import statistics
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "results/batch.jsonl"
with open(path) as fh:
    runs = [json.loads(line) for line in fh]
env = {", ".join(f"{k} {v}" for k, v in sorted(r["env"].items())) for r in runs}
print(f"runs: {len(runs)}  env: {' | '.join(sorted(env))}")

courses = [r for r in runs if r["course_chars"] > 0]
rounds = [len(r["verdicts"]) for r in runs]
print(f"course written: {len(courses)} of {len(runs)}")
print(f"remote failures: {sum(1 for r in runs if r['remote_failures'])} of {len(runs)}")
print(f"rounds per run: {dict(sorted((k, rounds.count(k)) for k in set(rounds)))}")
print(
    f"passed in round 1: {sum(1 for r in runs if r['verdicts'][:1] == ['pass'])} of {len(runs)}"
)
judge_calls = [ok for r in runs for ok in r["judge_json"]]
print(f"judge replies with a JSON verdict: {sum(judge_calls)} of {len(judge_calls)}")
verdicts = [v for r in runs for v in r["verdicts"]]
n = len(verdicts)
print(
    f"verdicts: pass {verdicts.count('pass')} of {n}, fail {verdicts.count('fail')} of {n}, error {verdicts.count('error')} of {n}"
)
research_calls = sum(r["order"].count("researcher") for r in runs)
searches = [len(r["searches"]) for r in runs]
print(
    f"researcher calls: {research_calls}, web_search calls: {sum(searches)}, runs with no search: {searches.count(0)}"
)
print(
    f"failed web_search calls: {sum(len(r.get('failed_searches', [])) for r in runs)}"
)
print(
    f"course has one H1 first: {sum(1 for r in courses if r['course_h1'])} of {len(courses)}"
)
print(
    f"course H2 sections: min {min(r['course_h2'] for r in courses)}, max {max(r['course_h2'] for r in courses)}"
)
cc = [r["course_chars"] for r in courses]
print(
    f"course characters: min {min(cc)}, median {round(statistics.median(cc), 1)}, max {max(cc)}"
)
tot = [r["total_s"] for r in runs]
print(
    f"total s per run: min {min(tot)}, median {round(statistics.median(tot), 1)}, max {max(tot)}"
)
for stage in ("researcher", "judge", "content_builder"):
    s = [t for r in runs for n, t in zip(r["order"], r["stage_s"]) if n == stage]
    print(
        f"{stage} s per call: n {len(s)}, min {min(s)}, median {round(statistics.median(s), 1)}, max {max(s)}"
    )
r1 = [r["total_s"] for r in runs if len(r["verdicts"]) == 1 and r["course_chars"]]
if r1:
    print(
        f"total s, one-round runs with a course: n {len(r1)}, median {round(statistics.median(r1), 1)}"
    )
print("per run:")
for r in runs:
    print(
        f"  {r['topic'][:48]:48s} rep {r['rep']}  {r['total_s']:6.1f} s  verdicts {r['verdicts']}  json {r['judge_json']}  searches {r['searches']}  course {r['course_chars']}"
    )
