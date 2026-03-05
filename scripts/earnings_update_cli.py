#!/usr/bin/env python3
"""earnings-update v2: Gather multi-period data for earnings update notes.

Sources:
  1. Earnings call transcripts (current + prior quarter + year-ago quarter) via roic-transcript
  2. 8-K / 6-K filings via findata-analyst
  3. IR press release via web search

Output: structured JSON bundle with current, prior, and year-ago period data,
plus validation metadata (quarter match checks, data availability flags).
"""

import argparse
import importlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

VERSION = "earnings-update-v2"
SKILLS_DIR = Path(__file__).resolve().parent.parent.parent  # skills/


def emit_json(payload):
    print(json.dumps(payload, ensure_ascii=False, default=str))


def error_hint(err: Exception) -> str:
    msg = str(err).lower()
    if "not found" in msg:
        return "Skill or data not found. Ensure findata-analyst and roic-transcript are installed."
    if "timeout" in msg:
        return "Request timed out. Check network."
    return "Check arguments and retry."


def print_error(prefix: str, err: Exception, as_json: bool = False):
    payload = {"ok": False, "error": str(err), "hint": error_hint(err)}
    if as_json:
        emit_json(payload)
    else:
        print(f"{prefix}: {payload['error']}", file=sys.stderr)
        print(f"Hint: {payload['hint']}", file=sys.stderr)


def _log(msg: str, args=None):
    if args and getattr(args, "quiet", False):
        return
    print(msg, file=sys.stderr)


# ── Skill Runners ────────────────────────────────────────────────────────

def _run_skill(skill_name: str, cli_args: list, timeout: int = 120) -> dict:
    """Run a sibling skill and return parsed JSON output."""
    run_sh = SKILLS_DIR / skill_name / "run.sh"
    if not run_sh.exists():
        return {"ok": False, "error": f"Skill '{skill_name}' not found at {run_sh}",
                "hint": f"Install {skill_name} skill first."}
    cmd = ["bash", str(run_sh)] + cli_args
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        stdout = result.stdout.strip()
        if result.returncode == 0 and stdout:
            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"ok": True, "raw_text": stdout}
        else:
            err = result.stderr.strip() or stdout or "Unknown error"
            return {"ok": False, "error": err}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"{skill_name} timed out after {timeout}s"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── Period Helpers ───────────────────────────────────────────────────────

def prior_quarter(year: int, quarter: int) -> tuple[int, int]:
    """Return (year, quarter) for the prior sequential quarter."""
    if quarter == 1:
        return (year - 1, 4)
    return (year, quarter - 1)


def year_ago_quarter(year: int, quarter: int) -> tuple[int, int]:
    """Return (year, quarter) for the same quarter a year ago."""
    return (year - 1, quarter)


# ── Data Fetchers ────────────────────────────────────────────────────────

def fetch_transcript(ticker: str, year: int, quarter: int) -> dict:
    """Fetch a specific quarter's transcript."""
    return _run_skill("roic-transcript", [
        "fetch", "--ticker", ticker, "--year", str(year), "--quarter", str(quarter),
        "--json", "--quiet",
    ])


def fetch_transcript_qa(ticker: str, year: int, quarter: int) -> dict:
    """Fetch only Q&A section of a transcript."""
    return _run_skill("roic-transcript", [
        "fetch", "--ticker", ticker, "--year", str(year), "--quarter", str(quarter),
        "--section", "qa", "--json", "--quiet",
    ])


def fetch_transcript_list(ticker: str) -> dict:
    """List all available transcripts for a ticker."""
    return _run_skill("roic-transcript", [
        "list", "--ticker", ticker, "--json", "--quiet",
    ])


def fetch_eight_k(ticker: str, limit: int = 5) -> dict:
    return _run_skill("findata-analyst", [
        "--json", "eight-k", "--ticker", ticker, "--limit", str(limit),
    ])


def fetch_six_k(ticker: str, limit: int = 3) -> dict:
    return _run_skill("findata-analyst", [
        "--json", "list-filings", "--ticker", ticker, "--form", "6-K", "--limit", str(limit),
    ])


def fetch_ratios(ticker: str) -> dict:
    return _run_skill("findata-analyst", [
        "--json", "ratios", "--ticker", ticker,
    ])


def fetch_ir_page(ticker: str) -> dict:
    """Try to fetch IR press release links."""
    import httpx
    from bs4 import BeautifulSoup

    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
    common_ir = {
        "SE": "https://www.sea.com/investor/financials",
        "AAPL": "https://investor.apple.com",
        "MSFT": "https://www.microsoft.com/en-us/Investor",
        "AMZN": "https://ir.aboutamazon.com",
        "META": "https://investor.fb.com",
        "AFRM": "https://investors.affirm.com",
        "GOOG": "https://abc.xyz/investor",
        "SQ": "https://investors.block.xyz",
        "MELI": "https://investor.mercadolibre.com",
    }
    url = common_ir.get(ticker.upper())
    if not url:
        return {"ok": False, "error": f"No known IR URL for {ticker}. Skipping."}

    try:
        with httpx.Client(timeout=20, follow_redirects=True, headers=headers) as client:
            resp = client.get(url)
            if resp.status_code != 200:
                return {"ok": False, "error": f"IR page returned {resp.status_code}"}
            soup = BeautifulSoup(resp.text, "lxml")
            links = []
            for a in soup.find_all("a", href=True):
                href = a.get("href", "")
                link_text = a.get_text(strip=True)
                if any(kw in (link_text + href).lower()
                       for kw in ["press release", "earnings", "quarterly results", "presentation", "financial results"]):
                    full_url = href if href.startswith("http") else f"{url.rstrip('/')}/{href.lstrip('/')}"
                    links.append({"text": link_text[:100], "url": full_url})
            return {"ok": True, "url": url, "press_release_links": links[:15]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── Validation ───────────────────────────────────────────────────────────

def validate_transcript(result: dict, expected_year: int, expected_quarter: int) -> dict:
    """Check that transcript data matches the expected quarter."""
    if not result.get("ok"):
        return {
            "valid": False,
            "reason": f"Transcript fetch failed: {result.get('error', 'unknown')}",
        }

    actual_year = result.get("year")
    actual_quarter = result.get("quarter")
    title = result.get("title", "")

    if actual_year != expected_year or actual_quarter != expected_quarter:
        return {
            "valid": False,
            "reason": f"Quarter mismatch: expected Q{expected_quarter} {expected_year}, "
                      f"got Q{actual_quarter} {actual_year} (title: {title})",
        }

    if not result.get("sections") or result.get("section_count", 0) < 3:
        return {
            "valid": False,
            "reason": f"Transcript has too few sections ({result.get('section_count', 0)}). May be incomplete.",
        }

    return {"valid": True, "title": title, "date": result.get("date", "")}


# ── Gather Command ───────────────────────────────────────────────────────

def cmd_gather(args):
    """Gather all data for an earnings update, including prior periods."""
    ticker = args.ticker.upper()
    year = args.year
    quarter = args.quarter

    if not year or not quarter:
        # Try to detect latest from transcript list
        _log(f"No year/quarter specified. Detecting latest for {ticker}...", args)
        tlist = fetch_transcript_list(ticker)
        if tlist.get("ok") and tlist.get("transcripts"):
            latest = tlist["transcripts"][0]
            year = latest["year"]
            quarter = latest["quarter"]
            _log(f"  → Latest available: Q{quarter} {year} ({latest.get('date', '')})", args)
        else:
            print_error("Error", ValueError("Cannot detect latest quarter. Specify --year and --quarter."),
                        as_json=getattr(args, "json", False))
            sys.exit(1)

    pq_year, pq_quarter = prior_quarter(year, quarter)
    yaq_year, yaq_quarter = year_ago_quarter(year, quarter)

    bundle = {
        "ok": True,
        "version": VERSION,
        "ticker": ticker,
        "target": {"year": year, "quarter": quarter, "label": f"Q{quarter} {year}"},
        "prior_quarter": {"year": pq_year, "quarter": pq_quarter, "label": f"Q{pq_quarter} {pq_year}"},
        "year_ago_quarter": {"year": yaq_year, "quarter": yaq_quarter, "label": f"Q{yaq_quarter} {yaq_year}"},
        "gathered_at": datetime.now().isoformat(timespec="seconds"),
        "validation": {},
        "warnings": [],
        "data": {},
    }

    total_steps = 8

    # ── 1. Current quarter transcript (full) ──
    _log(f"[1/{total_steps}] Transcript: {ticker} Q{quarter} {year}...", args)
    t_current = fetch_transcript(ticker, year, quarter)
    bundle["data"]["transcript_current"] = t_current
    v = validate_transcript(t_current, year, quarter)
    bundle["validation"]["transcript_current"] = v
    if not v["valid"]:
        bundle["warnings"].append(f"⚠️ Current transcript: {v['reason']}")

    # ── 2. Current quarter Q&A only ──
    _log(f"[2/{total_steps}] Transcript Q&A: {ticker} Q{quarter} {year}...", args)
    t_qa = fetch_transcript_qa(ticker, year, quarter)
    bundle["data"]["transcript_qa"] = t_qa

    # ── 3. Prior quarter transcript ──
    _log(f"[3/{total_steps}] Transcript: {ticker} Q{pq_quarter} {pq_year} (prior quarter)...", args)
    t_prior = fetch_transcript(ticker, pq_year, pq_quarter)
    bundle["data"]["transcript_prior"] = t_prior
    v = validate_transcript(t_prior, pq_year, pq_quarter)
    bundle["validation"]["transcript_prior"] = v
    if not v["valid"]:
        bundle["warnings"].append(f"⚠️ Prior quarter transcript: {v['reason']}")

    # ── 4. Year-ago quarter transcript ──
    _log(f"[4/{total_steps}] Transcript: {ticker} Q{yaq_quarter} {yaq_year} (year-ago)...", args)
    t_yago = fetch_transcript(ticker, yaq_year, yaq_quarter)
    bundle["data"]["transcript_year_ago"] = t_yago
    v = validate_transcript(t_yago, yaq_year, yaq_quarter)
    bundle["validation"]["transcript_year_ago"] = v
    if not v["valid"]:
        bundle["warnings"].append(f"⚠️ Year-ago transcript: {v['reason']}")

    # ── 5. 8-K filings ──
    _log(f"[5/{total_steps}] 8-K filings: {ticker}...", args)
    eight_k = fetch_eight_k(ticker, limit=3)
    bundle["data"]["eight_k"] = eight_k

    # ── 6. 6-K filings (foreign issuers) ──
    _log(f"[6/{total_steps}] 6-K filings: {ticker}...", args)
    six_k = fetch_six_k(ticker, limit=3)
    if six_k.get("ok") and six_k.get("count", 0) > 0:
        bundle["data"]["six_k"] = six_k

    # ── 7. Financial ratios ──
    _log(f"[7/{total_steps}] Financial ratios: {ticker}...", args)
    ratios = fetch_ratios(ticker)
    bundle["data"]["ratios"] = ratios

    # ── 8. IR page ──
    _log(f"[8/{total_steps}] IR page: {ticker}...", args)
    ir = fetch_ir_page(ticker)
    bundle["data"]["ir_page"] = ir

    # ── Summary ──
    sources_ok = sum(1 for v in bundle["data"].values() if v.get("ok"))
    sources_total = len(bundle["data"])
    bundle["sources_ok"] = sources_ok
    bundle["sources_total"] = sources_total

    if bundle["warnings"]:
        _log(f"\n⚠️ WARNINGS ({len(bundle['warnings'])}):", args)
        for w in bundle["warnings"]:
            _log(f"  {w}", args)

    # ── Output ──
    if getattr(args, "output", None):
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(bundle, ensure_ascii=False, default=str, indent=2))
        _log(f"\nBundle saved: {out_path} ({out_path.stat().st_size:,} bytes)", args)
        _log(f"Sources: {sources_ok}/{sources_total} OK", args)
        if getattr(args, "json", False):
            emit_json({
                "ok": True, "saved_to": str(out_path),
                "sources_ok": sources_ok, "sources_total": sources_total,
                "warnings": bundle["warnings"],
                "target": bundle["target"],
            })
    else:
        if getattr(args, "json", False):
            emit_json(bundle)
        else:
            print(f"\nEarnings Update Data Bundle: {ticker}")
            print(f"  Target:         Q{quarter} {year}")
            print(f"  Prior quarter:  Q{pq_quarter} {pq_year}")
            print(f"  Year-ago:       Q{yaq_quarter} {yaq_year}")
            print("=" * 60)
            for name, data in bundle["data"].items():
                status = "✅" if data.get("ok") else "❌"
                detail = ""
                if "transcript" in name and data.get("ok"):
                    detail = f" ({data.get('section_count', '?')} sections, {data.get('title', '')})"
                elif name in ("eight_k", "six_k") and data.get("ok"):
                    detail = f" ({data.get('count', '?')} filings)"
                print(f"  {status} {name}{detail}")
            if bundle["warnings"]:
                print(f"\n⚠️ Warnings:")
                for w in bundle["warnings"]:
                    print(f"  {w}")
            print(f"\nSources: {sources_ok}/{sources_total} OK")


def cmd_self_test(args):
    """Verify sibling skills and live connectivity."""
    checks = []

    def run_check(name, fn):
        try:
            fn()
            checks.append({"name": name, "ok": True})
        except Exception as e:
            checks.append({"name": name, "ok": False, "error": str(e), "hint": error_hint(e)})

    run_check("python-runtime", lambda: None)
    run_check("import.httpx", lambda: importlib.import_module("httpx"))
    run_check("import.bs4", lambda: importlib.import_module("bs4"))

    def check_skill(name):
        path = SKILLS_DIR / name / "run.sh"
        if not path.exists():
            raise FileNotFoundError(f"{name}/run.sh not found at {path}")

    run_check("dep.findata-analyst", lambda: check_skill("findata-analyst"))
    run_check("dep.roic-transcript", lambda: check_skill("roic-transcript"))

    def live_test():
        t = fetch_transcript("AAPL", 2024, 4)
        assert t.get("ok"), f"Transcript failed: {t.get('error')}"
        v = validate_transcript(t, 2024, 4)
        assert v["valid"], f"Validation failed: {v['reason']}"

    run_check("live-transcript-AAPL-Q4-2024", live_test)

    ok = all(c.get("ok") for c in checks)
    payload = {"ok": ok, "checks": checks, "meta": {"version": VERSION}}

    if getattr(args, "json", False):
        emit_json(payload)
    else:
        _log(f"Self-test: {'PASS' if ok else 'FAIL'}", args)
        for c in checks:
            status = "PASS" if c["ok"] else "FAIL"
            print(f"  [{status}] {c['name']}")
            if not c["ok"]:
                print(f"         error: {c.get('error', '')}")


# ── Main ─────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Gather multi-period data for earnings update notes (v2)")
    parser.add_argument("--version", action="version", version=VERSION)

    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common(p):
        p.add_argument("--json", action="store_true", help="JSON output")
        p.add_argument("--verbose", action="store_true", help="Verbose logs")
        p.add_argument("--quiet", action="store_true", help="Suppress logs")

    p = subparsers.add_parser("gather", help="Gather all data for earnings update (3 periods)")
    p.add_argument("--ticker", "-t", required=True, help="Stock ticker")
    p.add_argument("--year", "-y", type=int, help="Fiscal year (omit to auto-detect latest)")
    p.add_argument("--quarter", "-q", type=int, choices=[1, 2, 3, 4], help="Quarter (1-4)")
    p.add_argument("--output", "-o", help="Save bundle to file")
    add_common(p)
    p.set_defaults(func=cmd_gather)

    p = subparsers.add_parser("self-test", help="Health checks")
    add_common(p)
    p.set_defaults(func=cmd_self_test)

    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as e:
        print_error("Error", e, as_json=getattr(args, "json", False))
        sys.exit(1)


if __name__ == "__main__":
    main()
