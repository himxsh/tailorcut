"""Check that this checkout can run Tailorcut end to end. Costs a few SIE credits (well under $0.01).

  uv run python selfcheck.py            # everything
  uv run python selfcheck.py --offline  # no SIE calls
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

OK, BAD = "\033[32mok\033[0m", "\033[31mFAIL\033[0m"
failures = 0


def check(name: str, fn) -> None:
    global failures
    try:
        detail = fn()
        print(f"{OK}   {name}" + (f": {detail}" if detail else ""))
    except Exception as exc:  # report and carry on, so one run shows every problem
        failures += 1
        print(f"{BAD} {name}: {type(exc).__name__}: {exc}")


def rules():
    from tailorcut.config import load_rules

    r = load_rules()
    for key in ("call_patterns", "kinds", "gate", "rewrite", "before_model", "budget"):
        assert key in r, f"rules.yaml is missing {key}"
    return f"{len(r['kinds'])} kinds, gate {r['gate']['label_agreement']:.0%} for labels"


def scan_demo():
    from tailorcut.classify import classify
    from tailorcut.config import load_rules

    from tailorcut.scan import scan_path

    r = load_rules()
    out = []
    for app in ("helpdesk_app", "invoice_app"):
        sites, errors = scan_path(ROOT / "demo_apps" / app, r["call_patterns"])
        assert not errors, errors
        out.append(f"{app} {sum(classify(s, r).migrate for s in sites)}/{len(sites)} movable")
    return ", ".join(out)


def tests():
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT, capture_output=True, text=True)
    last = (proc.stdout.strip().splitlines() or ["no output"])[-1]
    assert proc.returncode == 0, last
    return last


def key():
    from tailorcut import sie

    sie.api_key()
    info = sie.balance()
    floor = sie.STOP_BELOW_USD
    assert info["usd"] >= floor, f"balance ${info['usd']:.2f} is below the ${floor:.0f} floor"
    return f"SIE balance ${info['usd']:.2f}"


def models():
    from tailorcut import catalog
    from tailorcut.config import load_rules

    r = load_rules()
    live = {m["name"]: m for m in catalog.live_models()}
    wanted = [r["before_model"], r["rewrite"]["first_model"], r["rewrite"]["escalation_model"]] + \
             [k["target_model"] for k in r["kinds"].values() if k.get("target_model")]
    missing = [m for m in dict.fromkeys(wanted) if m not in live]
    assert not missing, f"not served by SIE: {missing}"
    return f"{len(set(wanted))} models listed by SIE"


def helper():
    import importlib.util

    spec = importlib.util.spec_from_file_location("sie_client", ROOT / "src/tailorcut/templates/sie_client.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    r = mod.label("WIN A FREE CRUISE!!! Click now", instructions="Is this message spam?",
                  options={"spam": "ads, scams, phishing", "not_spam": "a genuine message"},
                  reply_as={"spam": "yes", "not_spam": "no"})
    assert r.choices[0].message.content == "yes", r.choices[0].message.content
    return f"Decide answered, {mod.take_meter()['credits']:.0f} credits"


def chat():
    from tailorcut import sie
    from tailorcut.config import load_rules

    reply = sie.chat(load_rules()["rewrite"]["first_model"], [{"role": "user", "content": "Reply with the word ok."}],
                     purpose="selfcheck", max_tokens=2000)
    assert reply.content.strip(), "empty reply"
    return f"first model replied in {reply.seconds:.1f}s"


if __name__ == "__main__":
    check("rules.yaml", rules)
    check("scan demo apps", scan_demo)
    check("unit tests", tests)
    if "--offline" not in sys.argv:
        check("SIE key and balance", key)
        check("models in rules.yaml are on SIE", models)
        check("runtime helper calls Decide", helper)
        check("chat model for conversion", chat)
    print("all good" if not failures else f"{failures} check(s) failed")
    sys.exit(1 if failures else 0)
