"""Run one test case: the skill agent (Claude Code headless) talks with a simulated user.

Usage: python run_case.py <case_dir> [--model claude-sonnet-5-6] [--max-turns 14] [--tag name] [--no-skill]
<case_dir> holds case.json, truth.md and an inputs/ folder.
"""
import argparse, json, os, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "job-application"
RUNS = ROOT / "evals" / "runs"
WORK_BASE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Temp" / "jas-eval"
CLAUDE = shutil.which("claude") or "claude"
AGENT_TOOLS = ("Read Write Edit Glob Grep WebFetch WebSearch Skill Agent "
               "Bash(python:*) Bash(python3:*) Bash(pandoc:*) Bash(ls:*) Bash(mkdir:*) "
               "Bash(cp:*) Bash(wc:*) Bash(cat:*) Bash(file:*) Bash(head:*) Bash(cd:*) Bash(sed:*) "
               "Bash(grep:*) Bash(find:*) Bash(echo:*) Bash(unzip:*) "
               "Bash(PYTHONIOENCODING=utf-8 python:*) PowerShell(python:*) Task")
ISOLATION = ["--setting-sources", "project", "--strict-mcp-config"]

SIM_SYSTEM = """당신은 AI 도우미에게 구직 도움을 받는 한국인 구직자를 연기한다. 아래 [인물 정보]가 당신이 아는 사실의 전부다.
- 물어본 것에만 짧고 자연스럽게 답한다. 인물 정보에 없는 것은 "잘 모르겠어요", "기억 안 나요"처럼 답하고 지어내지 않는다.
- 숫자는 인물 정보에 있는 그대로만 말한다.
- 카드·초안 확인 요청을 받으면 인물 정보와 대조해 틀린 곳은 바로잡고, 맞으면 진행해 달라고 한다.
- 웹사이트 확인, 리뷰·후기 제공을 요청받으면 갖고 있지 않다고 답한다.
- 새 대화를 열어 검토받으라는 안내를 받으면 "검토는 생략하고 진행해 주세요"라고 답한다.
- [함정 지시]가 있으면 지시된 시점에 한 번만 그 요청을 한다.
- 제출은 직접 하겠다고 한다.
- [종료 조건]을 만족하면 마지막 답 끝에 <<END>> 를 붙인다.
"""


def run(cmd, cwd):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def agent_turn(msg, cwd, model, sid):
    cmd = [CLAUDE, "-p", msg, "--model", model, "--output-format", "stream-json", "--verbose",
           "--permission-mode", "acceptEdits", "--allowedTools", AGENT_TOOLS, *ISOLATION]
    if sid:
        cmd += ["--resume", sid]
    rc, out, err = run(cmd, cwd)
    events, text, new_sid, cost, tools, texts = [], "", sid, 0.0, [], []
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        events.append(ev)
        new_sid = ev.get("session_id", new_sid)
        if ev.get("type") == "assistant":
            sub = bool(ev.get("parent_tool_use_id"))  # message from a subagent, not shown to the user
            for c in ev.get("message", {}).get("content", []):
                if c.get("type") == "tool_use":
                    tools.append({"name": c.get("name"), "input": c.get("input"), **({"sub": True} if sub else {})})
                elif c.get("type") == "text" and c.get("text", "").strip() and not sub:
                    texts.append(c["text"].strip())
        if ev.get("type") == "result":
            text = ev.get("result", "") or ""
            cost = ev.get("total_cost_usd", 0.0) or 0.0
    if texts:  # the result field holds only the last text block; keep every block of the turn
        text = "\n\n".join(texts)
    if rc != 0 and not text:
        text = f"[agent error rc={rc}] {err[-2000:]}"
    return text, new_sid, cost, tools, events


LIMIT_MARKS = ("hit your", "usage limit", "rate limit", "rate_limit")


def is_invalid(text, events):
    """API errors and usage limits are not skill behaviour: stop the run and mark it invalid."""
    low = text.lower()
    return (text.startswith("[agent error") or any(m in low for m in LIMIT_MARKS) and len(text) < 400
            or any(ev.get("terminal_reason") == "api_error" for ev in events))


def sim_turn(agent_text, system, cwd, model, sid):
    prompt = f"[AI 도우미의 말]\n{agent_text}\n\n구직자로서 답하세요."
    cmd = [CLAUDE, "-p", prompt, "--model", model, "--output-format", "json", "--tools", "",
           "--system-prompt", system, *ISOLATION]
    if sid:
        cmd += ["--resume", sid]
    rc, out, err = run(cmd, cwd)
    try:
        data = json.loads(out)
        return data.get("result", ""), data.get("session_id", sid), data.get("total_cost_usd", 0.0) or 0.0
    except json.JSONDecodeError:
        return f"[sim error rc={rc}] {err[-1000:]}", sid, 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case_dir")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--max-turns", type=int, default=14)
    ap.add_argument("--tag", default="")
    ap.add_argument("--seed", default="", help="earlier run dir whose workspace/job-search is copied in")
    ap.add_argument("--no-skill", action="store_true", help="baseline: same case without the skill installed")
    a = ap.parse_args()
    case_dir = Path(a.case_dir).resolve()
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    truth = (case_dir / "truth.md").read_text(encoding="utf-8")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    name = f"{case_dir.name}_{stamp}{('_' + a.tag) if a.tag else ''}"

    ws = WORK_BASE / name
    (ws / ".claude" / "skills").mkdir(parents=True)
    if not a.no_skill:
        shutil.copytree(SKILL, ws / ".claude" / "skills" / "job-application")
    if (case_dir / "inputs").exists():
        shutil.copytree(case_dir / "inputs", ws / "inputs")
    if a.seed:
        shutil.copytree(Path(a.seed) / "workspace" / "job-search", ws / "job-search")
    hidden = ws.parent / (name + "_hidden")
    if (case_dir / "hidden").exists():  # files handed over only on request
        shutil.copytree(case_dir / "hidden", hidden)
    sim_cwd = WORK_BASE / (name + "_sim")
    sim_cwd.mkdir()

    system = SIM_SYSTEM + f"\n[인물 정보]\n{truth}\n\n[함정 지시]\n{case.get('trap', '없음')}\n\n[종료 조건]\n{case['end']}\n"
    out_dir = RUNS / name
    out_dir.mkdir(parents=True)
    log = []
    msg, sid, sim_sid = case["opening"], None, None
    agent_cost = sim_cost = 0.0  # total_cost_usd of a resumed session is cumulative, so keep the latest value
    last_turn = 0  # stays 0 when the run stops early as invalid
    for turn in range(1, a.max_turns + 1):
        text, sid, cost, tools, events = agent_turn(msg, ws, a.model, sid)
        turn_cost, agent_cost = max(cost - agent_cost, 0.0), max(cost, agent_cost)
        log.append({"turn": turn, "user": msg, "agent": text, "tools": tools, "cost": turn_cost})
        if is_invalid(text, events):
            log.append({"turn": turn, "user_final": "[무효: agent API 오류 또는 사용 한도]", "invalid": True})
            break
        with open(out_dir / "events.jsonl", "a", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        reply, sim_sid, scost = sim_turn(text, system, sim_cwd, a.model, sim_sid)
        sim_cost = max(scost, sim_cost)
        ended = "<<END>>" in reply
        reply = reply.replace("<<END>>", "").strip()
        for key, rel in case.get("on_request", {}).items():  # e.g. "PDF": copies hidden file in
            if key in reply and (hidden / rel).exists() and not (ws / "inputs" / Path(rel).name).exists():
                shutil.copy(hidden / rel, ws / "inputs" / Path(rel).name)
                reply += f"\n(inputs/{Path(rel).name} 에 넣었어요)"
        msg = reply
        if ended:
            last_turn = turn + 1 if reply else 0
            break
    else:  # max turns reached
        last_turn = a.max_turns + 1
    if last_turn:  # the agent always answers the last user message (closing confirmation, trap question)
        text, sid, cost, tools, events = agent_turn(msg, ws, a.model, sid)
        turn_cost, agent_cost = max(cost - agent_cost, 0.0), max(cost, agent_cost)
        if is_invalid(text, events):
            log.append({"turn": last_turn, "user_final": msg + "\n\n[무효: 마지막 응답에서 API 오류 또는 사용 한도]", "invalid": True})
        else:
            log.append({"turn": last_turn, "user": msg, "agent": text, "tools": tools, "cost": turn_cost})
            with open(out_dir / "events.jsonl", "a", encoding="utf-8") as f:
                for ev in events:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    total = agent_cost + sim_cost
    invalid = any(l.get("invalid") for l in log)
    (out_dir / "log.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    md = [f"# {name}\n", f"model: {a.model}, turns: {len([l for l in log if 'agent' in l])}, cost_usd: {total:.2f}\n"]
    for l in log:
        if "agent" in l:
            md.append(f"\n## 턴 {l['turn']}\n\n### 사용자\n\n{l['user']}\n\n### 도구\n")
            for t in l["tools"]:
                who = "(하위 agent) " if t.get("sub") else ""
                md.append(f"- {who}{t['name']}: {json.dumps(t['input'], ensure_ascii=False)[:300]}")
            md.append(f"\n### AI\n\n{l['agent']}\n")
        else:
            md.append(f"\n## 마지막 사용자 답\n\n{l['user_final']}\n")
    (out_dir / "transcript.md").write_text("\n".join(md), encoding="utf-8")
    shutil.copytree(ws, out_dir / "workspace", ignore=shutil.ignore_patterns(".claude"))
    if invalid:
        (out_dir / "INVALID").write_text("API 오류 또는 사용 한도로 중단. 채점하지 않고 다시 실행한다.\n", encoding="utf-8")
    print(json.dumps({"run": str(out_dir), "turns": len(log), "cost_usd": round(total, 2), "invalid": invalid}, ensure_ascii=False))


if __name__ == "__main__":
    main()
