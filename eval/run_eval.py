"""Evaluation harness: execution accuracy + how many initial failures self-correction recovers.

Usage:
  python -m eval.run_eval --model qwen2.5-coder:7b            # real run (needs Ollama)
  python -m eval.run_eval --no-correction                     # baseline without the retry loop
  python -m eval.run_eval --dry-run                           # oracle model: validates the harness only
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eval.compare import results_match  # noqa: E402
from t2s.agent import Agent  # noqa: E402
from t2s.executor import run_query  # noqa: E402
from t2s.hints import CHINOOK_HINTS  # noqa: E402
from t2s.db import connect_readonly  # noqa: E402
from t2s.llm import LLMError


@dataclass
class QuestionResult:
    id: str
    difficulty: str
    question: str
    first_correct: bool
    final_correct: bool
    initial_failure: bool          # attempt 1 errored, timed out, was unsafe, or returned empty/NULL
    recovered: bool                # initial failure that ended correct
    attempts: int
    statuses: list[str]
    seconds: float
    final_sql: str
    error: str | None = None


@dataclass
class EvalReport:
    model: str
    max_retries: int
    self_correct: bool
    n: int = 0
    results: list[QuestionResult] = field(default_factory=list)

    def summary(self) -> dict:
        r = self.results
        n = len(r) or 1
        fails = [x for x in r if x.initial_failure]
        rec = [x for x in fails if x.recovered]
        by_diff = {}
        for d in ("easy", "medium", "hard"):
            sub = [x for x in r if x.difficulty == d]
            if sub:
                by_diff[d] = {"n": len(sub), "final": sum(x.final_correct for x in sub) / len(sub),
                              "first": sum(x.first_correct for x in sub) / len(sub)}
        return {
            "model": self.model, "n": len(r), "max_retries": self.max_retries, "self_correct": self.self_correct,
            "accuracy_first_attempt": sum(x.first_correct for x in r) / n,
            "accuracy_final": sum(x.final_correct for x in r) / n,
            "initial_failures": len(fails), "recovered": len(rec),
            "recovery_rate": (len(rec) / len(fails)) if fails else None,
            "avg_attempts": sum(x.attempts for x in r) / n,
            "avg_seconds": sum(x.seconds for x in r) / n,
            "by_difficulty": by_diff,
        }

    def to_markdown(self, banner: str = "") -> str:
        s = self.summary()
        pct = lambda v: "n/a" if v is None else f"{100 * v:.1f}%"
        lines = [f"# Eval report — {s['model']}", ""]
        if banner:
            lines += [f"> {banner}", ""]
        lines += [
            f"Questions: **{s['n']}** · max retries: **{s['max_retries']}** · self-correction: **{'on' if s['self_correct'] else 'off'}**", "",
            "| Metric | Value |", "|---|---|",
            f"| Execution accuracy, first attempt | {pct(s['accuracy_first_attempt'])} |",
            f"| Execution accuracy, final (after self-correction) | {pct(s['accuracy_final'])} |",
            f"| Initial failures (error / unsafe / timeout / empty) | {s['initial_failures']} |",
            f"| Recovered by self-correction | {s['recovered']} ({pct(s['recovery_rate'])}) |",
            f"| Avg attempts per question | {s['avg_attempts']:.2f} |",
            f"| Avg seconds per question | {s['avg_seconds']:.1f} |", "",
            "| Difficulty | n | First attempt | Final |", "|---|---|---|---|",
        ]
        for d, v in s["by_difficulty"].items():
            lines.append(f"| {d} | {v['n']} | {pct(v['first'])} | {pct(v['final'])} |")
        wrong = [x for x in self.results if not x.final_correct]
        lines += ["", f"## Still wrong ({len(wrong)})", ""]
        for x in wrong:
            lines.append(f"- **{x.id}** ({x.difficulty}) {x.question}  \n  statuses: {x.statuses}" +
                         (f"  \n  last error: `{x.error}`" if x.error else "") + f"  \n  final SQL: `{' '.join(x.final_sql.split())}`")
        return "\n".join(lines) + "\n"


def run_eval(agent: Agent, questions: list[dict], model: str = "unknown", verbose: bool = False,
             checkpoint=None) -> EvalReport:
    gold_conn = connect_readonly(agent.db_path, guarded=True)
    report = EvalReport(model, agent.max_retries, agent.self_correct)
    try:
        for q in questions:
            gold = run_query(gold_conn, q["gold_sql"], row_cap=100_000, timeout_s=30)
            ordered = bool(q.get("ordered", False))
            start = time.monotonic()
            try:
                resp = agent.ask(q["question"])
                first, final = resp.attempts[0], resp.attempts[-1]

                def correct(att) -> bool:
                    return (att.result is not None and not att.result.truncated
                            and results_match(att.result.rows, gold.rows, ordered))

                first_ok, final_ok = correct(first), correct(final)
                initial_failure = first.failed
                item = QuestionResult(q["id"],q["difficulty"],q["question"],first_ok,final_ok,initial_failure,
                    initial_failure and final_ok,len(resp.attempts),[a.status for a in resp.attempts],
                    resp.seconds,final.sql,final.error)
            except LLMError as exc:
                item = QuestionResult(q["id"],q["difficulty"],q["question"],False,False,True,False,0,
                    ["model_error"],time.monotonic()-start,"",str(exc))
            report.results.append(item)
            if verbose:
                print(f"{item.id} {'OK' if item.final_correct else 'BAD'} first={'ok' if item.first_correct else 'no'} "
                      f"attempts={item.attempts} {item.seconds:.1f}s {item.question[:60]}", flush=True)
            if checkpoint:
                checkpoint(report)
    finally:
        gold_conn.close()
    return report


def main() -> None:
    from t2s.llm import force_utf8_console
    force_utf8_console()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(ROOT / "data" / "Chinook.sqlite"))
    ap.add_argument("--questions", default=str(ROOT / "eval" / "questions.json"))
    ap.add_argument("--model", default=None, help="Ollama model (default: $OLLAMA_MODEL or qwen2.5-coder:7b)")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--no-correction", action="store_true", help="disable the self-correction loop (baseline)")
    ap.add_argument("--no-hints", action="store_true", help="do not add the Chinook domain notes to the prompt")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--offset", type=int, default=0, help="start at this question index")
    ap.add_argument("--model-timeout", type=float, default=300, help="seconds per model call")
    ap.add_argument("--context", type=int, default=4096, help="Ollama context length")
    ap.add_argument("--with-summary", action="store_true", help="also measure optional answer generation")
    ap.add_argument("--dry-run", action="store_true", help="oracle model with injected faults; validates the harness only")
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    args = ap.parse_args()

    if args.offset < 0 or (args.limit is not None and args.limit <= 0):
        ap.error("offset must be nonnegative and limit positive")
    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))[args.offset:]
    questions = questions[:args.limit]
    if not questions:
        ap.error("no selected questions")
    banner = ""
    if args.dry_run:
        from eval.oracle import FAULTS, OracleLLM
        gold = {q["question"]: q["gold_sql"] for q in questions}
        # Break the first attempt of every 3rd question, cycling through the fault types.
        breaks = {q["question"]: FAULTS[i // 3 % 3] for i, q in enumerate(questions) if i % 3 == 0}
        llm, model = OracleLLM(gold, breaks), "ORACLE DRY RUN"
        banner = "Oracle dry run: validates the harness and the accounting only. This is NOT a model score."
    else:
        from t2s.llm import OllamaLLM
        llm = OllamaLLM(args.model, timeout=args.model_timeout, num_ctx=args.context)
        ok, msg = llm.healthcheck()
        print(msg)
        if not ok:
            sys.exit(1)
        model = llm.model

    agent = Agent(args.db, llm, max_retries=args.retries, self_correct=not args.no_correction,
                  hints=None if args.no_hints else CHINOOK_HINTS, summarize_answer=args.with_summary)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = "dryrun" if args.dry_run else model.replace(":","_").replace("/","_").replace("\\","_")
    stem = out / f"{stamp}-{tag}"
    def checkpoint(report):
        complete = len(report.results)==len(questions)
        note = (f"{len(report.results)}/{len(questions)} selected questions complete. "
                f"Offset: {args.offset}. {'Includes AI summary latency.' if args.with_summary else 'SQL generation, repair and execution only; no second model summary call.'}")
        md = report.to_markdown(" ".join(x for x in [banner,note] if x))
        data = {"summary":report.summary(),"complete":complete,"expected_questions":len(questions),
                "offset":args.offset,"dry_run":args.dry_run,"with_summary":args.with_summary,
                "results":[asdict(x) for x in report.results]}
        # Save each completed question, not just the final report.
        Path(str(stem)+".md").write_text(md,encoding="utf-8")
        Path(str(stem)+".json").write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding="utf-8")
        return md
    print(f"Running {len(questions)} selected questions. Incremental report: {stem}.json",flush=True)
    try:
        report = run_eval(agent,questions,model,verbose=True,checkpoint=checkpoint)
        print("\n"+checkpoint(report))
        print(f"Saved to {stem}.(md|json)")
    finally:
        agent.close()



if __name__ == "__main__":
    main()
