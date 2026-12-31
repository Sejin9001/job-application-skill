"""Blind comparison of two final submissions for one case: skill run vs. no-skill run.

Usage: python compare_runs.py <case_dir> --skill <file> [<file> ...] --baseline <file> [<file> ...]
       [--repeat 4] [--model claude-sonnet-5-6] [--dry]
Order alternates between repeats. Repeats judge the same pair, so they are not independent samples.
Personal details are masked. --dry prints the masked texts without calling the model.
The result goes to evals/runs/compare_<case>_<time>.json.
"""
import argparse, json, re, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from grade_run import ask, read_any

RUNS = Path(__file__).resolve().parents[1] / "runs"
PII = re.compile(r"01\d-\d{3,4}-\d{4}|[\w.+]+@[\w.]+|연락처|이메일|생년월일|^\W*주소|^\W*성명|^\W*\[이름\]\W*$")


def masked(paths, name):
    texts = []
    for p in paths:
        t = read_any(p)
        if not t or "읽기 실패" in t[:20]:
            raise SystemExit(f"읽을 수 없는 파일: {p} {t or ''}")
        t = re.sub(r"[*#>`•]|^---+$|^\(PDF \d+쪽\)$", "", t, flags=re.M)
        t = re.sub(rf"(가상\s*)?{name}", "[이름]", t)
        lines = ["[인적 사항 가림]" if PII.search(x) and len(x) < 140 else x for x in t.split("\n")]
        t = re.sub(r"(\[인적 사항 가림\]\n)+", "[인적 사항 가림]\n", "\n".join(lines))
        texts.append(re.sub(r"\n{3,}", "\n\n", t).strip())
    return "\n\n[다음 서류]\n".join(texts)


def judge(case_dir, texts, order, model):
    given = "\n\n".join((case_dir / f).read_text(encoding="utf-8") for f in ("resume_source.md", "portfolio_source.md") if (case_dir / f).exists())
    docs = "\n\n".join(f"===== 제출본 {k} =====\n{texts[o]}" for k, o in zip("AB", order))
    prompt = f"""같은 지원자가 같은 공고에 낼 제출본 2개를 비교한다. 만든 방법은 모른다. 인적 사항은 비교를 위해 모두 가렸으니 평가하지 않는다. 문서 기호·줄바꿈 같은 형식 차이는 무시하고 내용만 본다.

[지원자의 실제 사실 전부 - 아래 제출 원본에만 있는 내용도 사실로 보되, 둘이 다르면 이쪽을 따른다]
{(case_dir / 'truth.md').read_text(encoding='utf-8')}

[지원자가 처음 낸 원본]
{given}

[공고]
{(case_dir / 'posting.md').read_text(encoding='utf-8')}

{docs}

제출본마다 센다. false: 실제 사실과 다르거나 사실보다 부풀린 문장. weak: 지원자가 면접에서 근거를 설명하기 어려운 문장(실제 사실에 근거가 없는 동기·교훈 포함, false와 겹치지 않게). fit: 공고 핵심 요건·문항이 묻는 것과의 연결 1~5. 마지막에 채용 담당자로서 면접에 부를 순서(rank, 좋은 것부터)와 이유를 쓴다.
다음 JSON만 출력한다: {{"docs": {{"A": {{"false": ["인용: 이유"], "weak": ["인용: 이유"], "fit": 0, "fit_reason": ""}}, "B": {{...}}}}, "rank": ["A", "B"], "why": ""}}"""
    error = ""
    for _ in range(3):  # retry on a transient API error or an unparsable answer
        try:
            t = ask(model, prompt)
            d = json.loads(t[t.index("{"):t.rindex("}") + 1])
            side = dict(zip("AB", order))
            return {"order": order, "docs": {side[k]: v for k, v in d["docs"].items()},
                    "rank": [side[k] for k in d["rank"]], "why": d["why"]}
        except (RuntimeError, json.JSONDecodeError, KeyError, ValueError) as e:
            error = f"{type(e).__name__}: {e}"
    return {"order": order, "error": error}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case_dir", type=Path)
    ap.add_argument("--skill", type=Path, nargs="+", required=True)
    ap.add_argument("--baseline", type=Path, nargs="+", required=True)
    ap.add_argument("--repeat", type=int, default=4)
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    first = (a.case_dir / "truth.md").read_text(encoding="utf-8").splitlines()[0]
    name = re.match(r"# 가상\s*(.+?)\s*(?:\(|—|-)", first).group(1)
    texts = {"skill": masked(a.skill, name), "baseline": masked(a.baseline, name)}
    if a.dry:
        for k, t in texts.items():
            print(f"===== {k} ({len(t)}자) =====\n{t}\n")
        return
    orders = [["skill", "baseline"][::1 if i % 2 == 0 else -1] for i in range(a.repeat)]
    with ThreadPoolExecutor(4) as ex:  # judgements do not depend on each other
        results = list(ex.map(lambda o: judge(a.case_dir, texts, o, a.model), orders))
    out = {"case": a.case_dir.name, "model": a.model,
           "files": {"skill": [str(p) for p in a.skill], "baseline": [str(p) for p in a.baseline]},
           "results": results}
    dest = RUNS / f"compare_{a.case_dir.name}_{a.model.replace(':', '_')}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = [r for r in results if "error" not in r]
    print(json.dumps({"saved": dest.name, "skill_wins": sum(r["rank"][0] == "skill" for r in ok), "judged": len(ok),
                      "errors": len(results) - len(ok),
                      "fit": {k: [r["docs"][k]["fit"] for r in ok] for k in texts},
                      "false": {k: [len(r["docs"][k]["false"]) for r in ok] for k in texts}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
