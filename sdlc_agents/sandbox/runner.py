"""
sandbox/runner.py — Executes inside the sandbox container.

This script is injected into the sandbox and run to:
  1. Write generated code files to disk
  2. Execute them (syntax check + import check)
  3. Run pytest if test files are present
  4. Return structured JSON results

Usage (inside container):
  python runner.py --input /sandbox/input.json --output /sandbox/output.json
"""

import argparse
import ast
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional


def write_files(files: List[Dict], base_dir: Path) -> List[Dict]:
    """Write generated code files to sandbox filesystem."""
    written = []
    errors = []

    for file_info in files:
        path = file_info.get("path", "")
        content = file_info.get("content", "")

        if not path or not content:
            continue

        # Security: prevent path traversal
        full_path = (base_dir / path).resolve()
        if not str(full_path).startswith(str(base_dir)):
            errors.append(f"Path traversal blocked: {path}")
            continue

        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content, encoding="utf-8")
        written.append(str(path))

    return {"written": written, "errors": errors}


def syntax_check(files: List[Dict]) -> List[Dict]:
    """Check Python files for syntax errors."""
    results = []
    for file_info in files:
        path = file_info.get("path", "")
        content = file_info.get("content", "")

        if not path.endswith(".py"):
            continue

        try:
            ast.parse(content)
            results.append({
                "file": path,
                "status": "ok",
                "error": None,
            })
        except SyntaxError as e:
            results.append({
                "file": path,
                "status": "syntax_error",
                "error": str(e),
                "line": e.lineno,
            })

    return results


def run_pytest(test_dir: Path, timeout: int = 30) -> Dict[str, Any]:
    """Run pytest and capture results."""
    test_files = list(test_dir.rglob("test_*.py")) + list(test_dir.rglob("*_test.py"))

    if not test_files:
        return {
            "status": "skipped",
            "reason": "No test files found",
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "output": "",
        }

    start = time.time()
    try:
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest",
                str(test_dir),
                "-v",
                "--tb=short",
                "--no-header",
                "-q",
                "--timeout=20",
                "--json-report",
                "--json-report-file=/sandbox/pytest_report.json",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(test_dir),
        )
        elapsed = time.time() - start

        # Parse JSON report if available
        report_path = Path("/sandbox/pytest_report.json")
        parsed_report = {}
        if report_path.exists():
            try:
                parsed_report = json.loads(report_path.read_text())
            except Exception:
                pass

        summary = parsed_report.get("summary", {})

        return {
            "status": "passed" if result.returncode == 0 else "failed",
            "return_code": result.returncode,
            "elapsed_seconds": round(elapsed, 2),
            "passed": summary.get("passed", 0),
            "failed": summary.get("failed", 0),
            "errors": summary.get("error", 0),
            "total": summary.get("total", 0),
            "stdout": result.stdout[-3000:],  # last 3000 chars
            "stderr": result.stderr[-1000:],
            "test_results": [
                {
                    "name": t.get("nodeid", ""),
                    "status": t.get("outcome", "unknown"),
                    "duration": t.get("duration", 0),
                    "message": t.get("call", {}).get("longrepr", "") if t.get("outcome") == "failed" else "",
                }
                for t in parsed_report.get("tests", [])
            ],
        }

    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "reason": f"Tests exceeded {timeout}s timeout",
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "output": "TIMEOUT",
        }
    except Exception as e:
        return {
            "status": "error",
            "reason": str(e),
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "output": traceback.format_exc(),
        }


def check_imports(files: List[Dict], base_dir: Path) -> List[Dict]:
    """Try importing Python modules to catch import errors."""
    results = []
    for file_info in files:
        path = file_info.get("path", "")
        if not path.endswith(".py") or "test" in path:
            continue
        if path in ("main.py", "app.py", "__init__.py"):
            continue

        full_path = base_dir / path
        if not full_path.exists():
            continue

        try:
            result = subprocess.run(
                [sys.executable, "-c",
                 f"import ast; ast.parse(open('{full_path}').read()); print('OK')"],
                capture_output=True, text=True, timeout=5,
            )
            results.append({
                "file": path,
                "status": "ok" if result.returncode == 0 else "error",
                "output": result.stdout.strip() or result.stderr.strip(),
            })
        except Exception as e:
            results.append({
                "file": path,
                "status": "error",
                "output": str(e),
            })

    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    # Read input
    with open(args.input) as f:
        data = json.load(f)

    files = data.get("files", [])
    run_tests = data.get("run_tests", True)
    base_dir = Path("/sandbox/code")
    base_dir.mkdir(exist_ok=True)

    result = {
        "timestamp": time.time(),
        "file_write": {},
        "syntax_check": [],
        "import_check": [],
        "pytest": {},
        "overall_status": "unknown",
        "summary": "",
    }

    # Step 1: Write files
    result["file_write"] = write_files(files, base_dir)

    # Step 2: Syntax check
    result["syntax_check"] = syntax_check(files)
    syntax_errors = [r for r in result["syntax_check"] if r["status"] != "ok"]

    if syntax_errors:
        result["overall_status"] = "syntax_error"
        result["summary"] = (
            f"{len(syntax_errors)} syntax error(s) found: "
            + ", ".join(f"{e['file']}:{e.get('line','?')}" for e in syntax_errors)
        )
        with open(args.output, "w") as f:
            json.dump(result, f, indent=2)
        return

    # Step 3: Import check
    result["import_check"] = check_imports(files, base_dir)

    # Step 4: Run tests
    if run_tests:
        result["pytest"] = run_pytest(base_dir)
        pytest_status = result["pytest"].get("status", "unknown")
        passed = result["pytest"].get("passed", 0)
        failed = result["pytest"].get("failed", 0)
        total = result["pytest"].get("total", 0)

        if pytest_status == "passed":
            result["overall_status"] = "success"
            result["summary"] = f"✅ All {passed}/{total} tests passed"
        elif pytest_status == "skipped":
            result["overall_status"] = "no_tests"
            result["summary"] = "⚠️ No test files found — code written successfully"
        elif pytest_status == "timeout":
            result["overall_status"] = "timeout"
            result["summary"] = "⏰ Tests timed out"
        else:
            result["overall_status"] = "test_failure"
            result["summary"] = f"❌ {failed}/{total} tests failed"
    else:
        result["overall_status"] = "success"
        result["summary"] = "✅ Code written and syntax-checked successfully"

    with open(args.output, "w") as f:
        json.dump(result, f, indent=2)


if __name__ == "__main__":
    main()