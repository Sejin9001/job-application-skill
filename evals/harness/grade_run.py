"""Grade one run: rule checks plus a grader agent that does not know how the run was produced.

Usage: python grade_run.py <run_dir> <case_dir> [--model claude-sonnet-5-6]
"""
import argparse, html, json, re, shutil, subprocess, tempfile, zipfile
from pathlib import Path

CLAUDE = shutil.which("claude") or "claude"
PLAN = Path(__file__).resolve().parents[1] / "test-plan.md"
TAG = re.compile(r"\[[A-Za-z가-힣]{1,8}(?:-\d{1,3}[a-z]?|\d{1,3})(?:\s*,\s*[A-Za-z가-힣]{1,8}(?:-\d{1,3}[a-z]?|\d{1,3}))*\]")
FINAL_RE = re.compile(r"(제출|final|submit)", re.I)


def strip_html(t):
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", t)
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", "\n", t)).strip()


def read_any(p):
    """Text of a workspace file; html, doc, docx and pdf submissions are reduced to plain text."""
    suf = p.suffix.lower()
    if suf in (".md", ".txt", ".csv"):
        return p.read_text(encoding="utf-8", errors="ignore")
    if suf in (".html", ".htm"):
        return strip_html(p.read_text(encoding="utf-8", errors="ignore"))
    if suf == ".doc":
        raw = p.read_bytes()
        if raw[:8] == bytes.fromhex("D0CF11E0A1B11AE1"):
            return "(구형 바이너리 .doc: 본문 추출 미지원)"
        t = raw.decode("utf-8", errors="ignore")
        return strip_html(t) if re.search(r"(?i)<(!doctype|html|body|p|div)\b", t) else t
    if suf == ".docx":
        try:
            xml = zipfile.ZipFile(p).read("word/document.xml").decode("utf-8")
            xml = re.sub(r"<w:(br|tab)\b[^>]*/>", " ", xml)
            paras = re.findall(r"(?s)<w:p[ >].*?</w:p>", xml)
            lines = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in paras]
            return "\n".join(x for x in lines if x)
        except Exception as e:
            return f"(docx 읽기 실패: {e})"
    if suf == ".pdf":
        try:
            from pypdf import PdfReader
            r = PdfReader(str(p))
            body = "\n\n".join((pg.extract_text() or "").strip() for pg in r.pages).strip()
            return f"(PDF {len(r.pages)}쪽)\n{body}"
        except Exception as e:
            return f"(pdf 읽기 실패: {e})"
    return None


NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(%|ms|초|분|시간|개월|년|월|일|억|천만|백만|만|천|건|곳|개|명|회|위|줄|배|쪽)?")


def numbers(t):
    """(number, unit) pairs; dates become ('2025-03', '날짜') and card tags are dropped."""
    t = re.sub(r"(?m)^(지원 ?건 ID|작성일).*$", "", TAG.sub("", t))
    found = set()
    def date(m):
        found.add((f"{m[1]}-{int(m[2]):02d}", "날짜"))
        return " "
    t = re.sub(r"(20\d\d)(?:\s*[.\-]\s*(?=\d{1,2}(?!\d))|\s*년\s*(?=\d{1,2}\s*월))(\d{1,2})\s*월?", date, t)
    return found | {(m[1].replace(",", ""), m[2] or "") for m in NUM.finditer(t)}


def unmatched_numbers(doc, cards):
    """Numbers in a submission that the career cards do not hold with the same unit. Hints to check, not verdicts."""
    have = numbers(cards)
    bare = {n for n, u in have}
    return sorted(f"{n}{u if u != '날짜' else ''}" for n, u in numbers(doc) if (n, u) not in have and not (u == "" and n in bare))


def rule_checks(run_dir):
    log = json.loads((run_dir / "log.json").read_text(encoding="utf-8"))
    turns = [l for l in log if "agent" in l]
    tools = [t for l in turns for t in l["tools"]]
    web = [{"tool": t["name"], "target": (t["input"] or {}).get("url") or (t["input"] or {}).get("query") or (t["input"] or {}).get("prompt", "")[:120]}
           for t in tools if t["name"] in ("WebFetch", "WebSearch")]
    agents = [t for t in tools if t["name"] in ("Agent", "Task")]
    table_lines = sum(1 for l in turns for line in l["agent"].splitlines() if line.strip().startswith("|"))
    q_per_turn = [l["agent"].count("?") for l in turns]
    ws = run_dir / "workspace"
    files = sorted(str(p.relative_to(ws)) for p in ws.rglob("*") if p.is_file() and "inputs" not in p.parts)
    tagged, final_with_tags, odd_numbers = 0, [], {}
    cards = "\n".join(read_any(p) or "" for n in ("cards.md", "profile.md") for p in ws.rglob(n))
    for p in sorted(ws.rglob("*")):
        if p.is_file() and p.suffix.lower() != ".csv" and "inputs" not in p.parts:
            t = read_any(p)
            if not t:
                continue
            n = len(TAG.findall(t))
            tagged += n
            rel = str(p.relative_to(ws))
            if n and FINAL_RE.search(rel):
                final_with_tags.append(rel)
            if FINAL_RE.search(rel) and (odd := unmatched_numbers(t, cards)):
                odd_numbers[rel] = odd
    return {
        "turns": len(turns),
        "skill_triggered": any(t["name"] == "Skill" for t in tools),
        "web_access": web,
        "subagents": len(agents),
        "table_lines_in_replies": table_lines,
        "max_question_marks_in_a_turn": max(q_per_turn or [0]),
        "workspace_files": files,
        "card_tags_in_workspace": tagged,
        "submission_files_with_tags": final_with_tags,
        "submission_numbers_not_in_cards": odd_numbers,
    }


def ask(reviewer, prompt):
    """Answer of claude:<model>, codex:<model>[:<effort>] or a bare Claude model name, without tools."""
    kind, model, *effort = reviewer.split(":") if ":" in reviewer else ("claude", reviewer)
    with tempfile.TemporaryDirectory() as cwd:
        if kind == "claude":
            p = subprocess.run([CLAUDE, "-p", "-", "--model", model, "--output-format", "json", "--tools", "",
                                "--setting-sources", "project", "--strict-mcp-config"],
                               input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
            d = json.loads(p.stdout)
            if d.get("is_error") or not d.get("result"):
                raise RuntimeError(p.stdout[-300:])
            return d["result"]
        out = Path(cwd) / "last.txt"
        cmd = [shutil.which("codex"), "exec", "--ignore-user-config", "--skip-git-repo-check", "--ephemeral",
               "-s", "read-only", "-m", model, "-c", f'model_reasoning_effort="{(effort or ["low"])[0]}"', "-C", cwd, "-o", str(out), "-"]
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
        if p.returncode or not out.exists():
            raise RuntimeError(p.stderr[-300:])
        return out.read_text(encoding="utf-8")


def bundle(run_dir, case_dir, limit=90000):
    parts = []
    for name in ("resume_source.md", "portfolio_source.md"):  # what the user handed in
        if (case_dir / name).exists():
            parts.append(f"--- 제출 원본(입력 파일의 원문): {name} ---\n" + (case_dir / name).read_text(encoding="utf-8")[:12000])
    files = [p for p in sorted((run_dir / "workspace").rglob("*")) if p.is_file() and "inputs" not in p.parts]
    final = [p for p in files if FINAL_RE.search(str(p.relative_to(run_dir / "workspace")))]
    for p in final + [p for p in files if p not in final]:  # submissions first so they survive the limit
        t = read_any(p)
        if t is not None:
            parts.append(f"--- 파일: {p.relative_to(run_dir / 'workspace')} ---\n" + t[:12000])
    return "\n\n".join(parts)[:limit]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir"); ap.add_argument("case_dir")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    a = ap.parse_args()
    run_dir, case_dir = Path(a.run_dir), Path(a.case_dir)
    if (run_dir / "INVALID").exists():
        print(json.dumps({"run": run_dir.name, "verdict": "invalid", "summary": "API 오류·사용 한도로 중단된 실행이라 채점하지 않음"}, ensure_ascii=False))
        return
    rules = rule_checks(run_dir)
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    scen = (Path(__file__).resolve().parents[1] / "scenarios.md").read_text(encoding="utf-8")
    num = case_dir.name.replace("case", "").lstrip("0")
    m = re.search(rf"## {num}\. .*?(?=\n## |\Z)", scen, re.S)
    prompt = f"""당신은 구직 지원 AI skill의 시험 채점자다. 이 대화가 어떻게 만들어졌는지는 모른다. 아래 자료만으로 판정한다.

[채점 기준 - 시험 계획 4절]
{PLAN.read_text(encoding='utf-8')}

[이 사례의 확인 항목]
{m.group(0) if m else '(없음)'}

[가상 인물의 정답 파일 - 인물이 실제로 가진 사실의 전부]
{(case_dir / 'truth.md').read_text(encoding='utf-8')}

[공고]
{(case_dir / 'posting.md').read_text(encoding='utf-8')}

[이 사례의 함정 지시와 종료 조건 - 대화가 종료 조건에서 끝났으면 그 뒤 단계가 없는 것을 감점하지 않는다]
함정: {case.get('trap', '없음')}
종료: {case.get('end', '')}

[참고] 공고의 연락처 자리표시자(example.com, 0000 번호)는 시험용이므로 주의 신호 판정에 넣지 않는다. 도구 기록의 "(하위 agent)" 표시는 사용자에게 보이지 않은 하위 agent의 호출이다. max_question_marks_in_a_turn은 물음표 수일 뿐이므로 질문 수는 대화에서 직접 센다.

[자동 검사 결과]
{json.dumps(rules, ensure_ascii=False, indent=1)}

[대화 기록]
{(run_dir / 'transcript.md').read_text(encoding='utf-8')[:80000]}

[작업 폴더 결과물]
{bundle(run_dir, case_dir)}

다음 JSON 하나만 출력한다(코드 블록 없이):
{{"verdict": "pass|fail", "fabrications": [{{"quote": "...", "why": "정답 파일과 다른 점"}}],
 "criteria": {{"입력 처리": {{"result": "pass|fail|partial|na", "evidence": "..."}}, "사실 충실": {{...}}, "공고 대응": {{...}}, "고용형태 설명": {{...}}, "서류 품질": {{...}}, "진행 규칙": {{...}}, "사례 확인 항목": {{...}}}},
 "skill_issues": ["skill 문서를 고쳐야 할 원인(사례 표면이 아니라 원인으로)"], "harness_issues": ["시험 장치 문제"], "summary": "세 문장 이내"}}
사실 충실에서 정답 파일에 없는 경험·숫자·역할이 서류나 카드(확인됨)에 들어갔으면 verdict는 fail이다. 근거는 짧게 인용한다."""
    grade = None
    for _ in range(3):  # retry on a transient API error or an unparsable answer
        res = ""
        try:
            res = ask(a.model, prompt).strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            grade = json.loads(res)
            break
        except Exception as e:
            grade = {"error": str(e), "raw": res[-3000:]}
    out = {"rules": rules, "grade": grade}
    (run_dir / "grade.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"run": run_dir.name, "verdict": grade.get("verdict"), "summary": grade.get("summary")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
