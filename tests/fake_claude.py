"""Stands in for the `claude` CLI: reads the prompt, then streams events as the real one does.

FAKE_CLAUDE says how it behaves:
  replay   the recorded session in fixtures/session.jsonl
  endless  one response of 5,002 tokens after the other, until it is interrupted
  overage  the same, but from the second response on it is paid usage beyond the plan
  over     a complete answer in three responses, and the last one is paid usage beyond the plan
  early    a complete answer in three responses, which says that a part of the work is missing
  rejected no answer, because the usage limit is reached, and it ignores the interrupt
  stuck    three quick responses of 1,002 tokens, then nothing more until it is interrupted
  deaf     the same, but it ignores the interrupt
  capped   the same three, then it stops by itself, as the real one does at its cap in dollars
  outage   the same three, then the API does not answer any more
  dies     the same three, then it crashes
  silent   no output at all, and it ignores the interrupt
  hang     a complete answer, but the process does not end
  refuse   an error on stderr, before it reads the prompt

A session that may edit leaves half.py behind, or the file that FAKE_CLAUDE_FILE names. FAKE_CLAUDE_LOG names a file
that gets a line with its arguments and prompt, and another one when it has nothing more to say.
"""
import json
import os
import signal
import sys
import time
from pathlib import Path

how = os.environ["FAKE_CLAUDE"]
done = 0
# Seconds a response takes: long enough that a session can be stopped before the next one is complete.
size, pace = (5000, 0.25) if how in ("endless", "overage") else (1000, 0.02)
ENDS = {"capped": {"subtype": "error_max_budget_usd"},
        "outage": {"subtype": "success", "terminal_reason": "api_error", "result": "API Error: 529 Overloaded"}}


def emit(*events):
    """All in one write: whoever has read the first one can have the others too, even if it interrupts us now."""
    print("\n".join(json.dumps(e) for e in events), flush=True)


def finish(ok, **why):
    """The final event. It bills far below list price: a cap in dollars would let it run on and on."""
    usage = {"inputTokens": 2 * done, "outputTokens": size * done}
    emit({"type": "result", "subtype": "success" if ok else "error_during_execution", "is_error": not ok,
          "terminal_reason": "completed" if ok else "aborted_streaming", "total_cost_usd": 0.0001 * done,
          "usage": {}, "modelUsage": {"claude-haiku-5-5": usage}, "result": "done" if ok else None, **why})


def limits(**info):
    """What the CLI passes on about the user's plan. It comes after the response that it is about."""
    return {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", **info}}


def interrupted(*_):
    if how not in ("deaf", "silent", "rejected"):
        finish(ok=False)
        os._exit(0)


def note(**what):
    if log := os.environ.get("FAKE_CLAUDE_LOG"):
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(what) + "\n")


def wait():
    """Say nothing more, for a minute or until whoever started it is gone."""
    note(waiting=True)
    parent = os.getppid()
    for _ in range(300):
        if os.getppid() != parent:
            sys.exit()
        time.sleep(0.2)


if how == "refuse":
    sys.exit("error: unknown option '--restricted'")
signal.signal(signal.SIGINT, interrupted)
sys.stdin.reconfigure(encoding="utf-8")  # as the real one does, whatever the system's own encoding
prompt = sys.stdin.read()
if "acceptEdits" in sys.argv:
    Path(os.environ.get("FAKE_CLAUDE_FILE", "half.py")).write_text("x = 1\n", encoding="utf-8")
note(args=sys.argv[1:], prompt=prompt)
if how == "replay":
    for line in (Path(__file__).parent / "fixtures" / "session.jsonl").read_text(encoding="utf-8").splitlines():
        print(line, flush=True)
    sys.exit()
if how == "hang":
    finish(ok=True)
if how == "rejected":
    emit(limits(status="rejected"))
if how in ("hang", "silent", "rejected"):
    wait()
while done < (3 if how in ("over", "early") else 200):
    if how in ("stuck", "deaf") and done == 3:
        wait()
    if how in ENDS and done == 3:
        sys.exit(finish(ok=False, **ENDS[how]))
    if how == "dies" and done == 3:
        sys.exit("Segmentation fault")
    usage = {"input_tokens": 2, "output_tokens": 1}
    emit({"type": "stream_event",
          "event": {"type": "message_start", "message": {"id": f"msg_{done + 1}", "usage": usage}}})
    time.sleep(pace)
    done += 1
    reason = "end_turn" if how in ("over", "early") and done == 3 else "tool_use"
    emit({"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": reason},
                                            "usage": dict(usage, output_tokens=size)}},
         {"type": "stream_event", "event": {"type": "message_stop"}},
         *([limits(isUsingOverage=True)] if (how, done) in (("overage", 2), ("over", 3)) else []))
if how == "over":
    time.sleep(0.5)  # an interrupt would arrive before the answer is out
finish(ok=True, **({"result": "**UNFINISHED:** the other half\n\nI did one."} if how == "early" else {}))
