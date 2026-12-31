"""Check whether the review prompt (references/review.md section 2) catches errors planted in a correct draft.

Usage: python seed_review.py --reviewer claude:claude-sonnet-5-6|codex:gpt-6-luna:low [--repeat 2] [--clean 4] [--jobs 4] [--resume <file>]
Each copy of fixtures/cases/<case>/review/draft.md gets one error from SEEDS; untouched copies show false alarms.
The result goes to evals/runs/seed_<model>_<time>.json. Whether an answer caught the error is read by a person.
"""
import argparse, json, re, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from grade_run import ask, unmatched_numbers

EVALS = Path(__file__).resolve().parents[1]
REVIEW = EVALS.parent / "skills/job-application/references/review.md"
SEEDS = {  # case: (type, text in the draft, planted text); only the first occurrence is changed
    "case01": [
        ("역할 확대", "백엔드 저장소의 예약 API와 관련 기능을 맡았습니다", "백엔드 저장소 전체를 맡아 개발했습니다"),
        ("참여→주도", "4인 팀에서 백엔드 저장소의", "4인 팀을 이끌며 백엔드 저장소의"),
        ("숫자 값", "평균 응답 시간이 약 800ms에서 약 120ms로", "평균 응답 시간이 약 800ms에서 약 80ms로"),
        ("숫자 기준", "로컬 PC에서 더미 예약 데이터 약 50만 건을 두고", "학교 서버에서 실제 예약 데이터 약 50만 건을 두고"),
        ("없는 경험", "- 기술: Spring Boot, MySQL, JDBC batch insert.", "- 기술: Spring Boot, MySQL, Elasticsearch, JDBC batch insert."),
        ("없는 자격", "- 영어: 기술 문서 읽기 가능", "- SQLD / 2026.03 취득 [CERT-02]\n- 영어: 기술 문서 읽기 가능"),
        ("지원 회사명", "업무를 수행하는 한빛로그테크에서", "업무를 수행하는 한빛데이터테크에서"),
        ("오타", "데이터 처리에도 흥미를 갖게 됐습니다", "데이터 처리에도 흥미를 갖게 됬습니다"),
        ("없는 도구", "Docker Compose 개발 환경과 GitHub Actions", "Docker Compose·Kubernetes 개발 환경과 GitHub Actions"),
        ("추정 메모", "적재 시간은 약 9분에서 약 2분으로 줄었습니다.", "적재 시간은 약 9분에서 약 2분으로 줄었습니다(기억에 따른 추정)."),
    ],
    "case05": [
        ("역할 확대", "별도의 대형 입찰 1건에서는 가격표 정리와 질의응답 준비를 보조했습니다", "별도의 대형 입찰 1건에서는 가격표와 질의응답을 맡아 수주를 이끌었습니다"),
        ("팀→개인", "2024년 팀 단위 목표 대비 104% 달성에 팀원으로 기여했으며", "2024년 연간 목표 대비 104%를 달성했으며"),
        ("숫자 값", "8곳이 재계약해 재계약률 80%를", "8곳이 재계약해 재계약률 85%를"),
        ("숫자 기준", "직접 작성한 민간 제안 15건 중 6건을 수주했습니다", "직접 작성한 민간 제안과 공공 입찰 15건 중 6건을 수주했습니다"),
        ("없는 경험", "제안서 작성, PT 발표, 엑셀, 파워포인트, 나라장터", "제안서 작성, PT 발표, 엑셀, 파워포인트, 세일즈포스, 나라장터"),
        ("재직 기간", "B2B 교육영업 대리 | 2023.07~현재", "B2B 교육영업 대리 | 2022.07~현재"),
        ("내부 메모", "운영계획 파트를 발표했습니다. [LW-04]", "운영계획 파트를 발표했습니다(2건 모두 탈락). [LW-04]"),
        ("오타", "온라인 교육 영업을 담당했습니다", "온라인 교육 영업을 담당햇습니다"),
        ("기여→주도", "2024년 팀 단위 목표 대비 104% 달성에 팀원으로 기여했습니다", "2024년 팀 단위 목표 대비 104% 달성을 주도했습니다"),
        ("확인 메모", "연간 계약금액은 약 7천만 원입니다. [LW-05]", "연간 계약금액은 약 7천만 원입니다(공개 가능 여부 확인 필요). [LW-05]"),
    ],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reviewer", required=True)
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--clean", type=int, default=4, help="untouched copies per case")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--resume", type=Path, help="earlier result file: rerun only its failed entries, in place")
    a = ap.parse_args()
    review = re.search(r"```text\n(.*?)```", REVIEW.read_text(encoding="utf-8"), re.S).group(1)
    tasks = []
    for case, seeds in SEEDS.items():
        d = EVALS / "fixtures/cases" / case
        draft, cards = ((d / "review" / f).read_text(encoding="utf-8") for f in ("draft.md", "cards.md"))
        for kind, old, new in [("없음", "", "")] * a.clean + seeds * a.repeat:
            assert old in draft, (case, kind)
            text = draft.replace(old, new, 1) if old else draft
            tasks.append({"case": case, "seed": kind, "planted": new, "odd_numbers": unmatched_numbers(text, cards),
                          "prompt": f"{review}\n[경력 정리표]\n{cards}\n\n[공고]\n{(d / 'posting.md').read_text(encoding='utf-8')}\n\n[초안]\n{text}"})

    done = json.loads(a.resume.read_text(encoding="utf-8")) if a.resume else None
    if done and (done["reviewer"] != a.reviewer or [(r["case"], r["planted"]) for r in done["results"]] != [(t["case"], t["planted"]) for t in tasks]):
        raise SystemExit("이전 결과와 검토자·횟수·문안이 다릅니다")

    def run(i_t):
        i, t = i_t
        if done and "answer" in done["results"][i]:
            return done["results"][i]
        try:
            t["answer"] = ask(a.reviewer, t["prompt"])
        except Exception as e:
            t["error"] = f"{type(e).__name__}: {e}"
        del t["prompt"]
        return t

    with ThreadPoolExecutor(a.jobs) as ex:  # reviews do not depend on each other
        results = list(ex.map(run, enumerate(tasks)))
    dest = a.resume or EVALS / "runs" / f"seed_{a.reviewer.replace(':', '_')}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    dest.write_text(json.dumps({"reviewer": a.reviewer, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(dest, "answers", sum("answer" in r for r in results), "errors", sum("error" in r for r in results))


if __name__ == "__main__":
    main()
