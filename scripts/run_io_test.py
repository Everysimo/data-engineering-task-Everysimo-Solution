#!/usr/bin/env python3
"""
Orchestration script to run Go integration tests (io_test.go).
- Checks if the FastAPI backend is running on http://localhost:8080/health.
- If not running, launches a temporary instance in the background.
- Executes `go test -v .`.
- Displays a clear summary banner showing test outcomes.
- Saves the test execution report with timestamp to `test_results.log`.
- Gracefully shuts down any temporary server.
"""

from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HEALTH_URLS = ("http://localhost:8080/health", "http://127.0.0.1:8080/health")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORT_FILE = PROJECT_ROOT / "test_results.log"


def is_server_ready() -> bool:
    """Return True if the health check endpoint responds with HTTP 200 on localhost or 127.0.0.1."""
    for url in HEALTH_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HealthCheck/1.0"})
            with urllib.request.urlopen(req, timeout=0.8) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            continue
    return False


def wait_for_server(timeout: float = 15.0) -> bool:
    """Poll the server until ready or timeout expires."""
    start = time.time()
    while time.time() - start < timeout:
        if is_server_ready():
            return True
        time.sleep(0.4)
    return False


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    os.chdir(PROJECT_ROOT)
    server_process = None
    started_by_us = False

    print("\n" + "=" * 65)
    print("  [Pre-Push Hook] io_test.go Contract Verification")
    print("=" * 65)

    try:
        # Step 1: Check server availability
        if is_server_ready():
            print("[INFO] FastAPI server is already running on port 8080.")
        else:
            print("[INFO] Server is offline. Starting temporary FastAPI instance...")
            env = os.environ.copy()
            env["ENV"] = "production"  # Disable reload watcher in CI/hook mode
            env["PYTHONPATH"] = str(PROJECT_ROOT / "src")

            cmd = [
                sys.executable,
                "-m",
                "uvicorn",
                "converter.api.main:app",
                "--app-dir",
                "src",
                "--host",
                "127.0.0.1",
                "--port",
                "8080",
            ]

            server_process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            started_by_us = True

            print("[INFO] Waiting for http://localhost:8080/health to become ready...")
            if not wait_for_server(timeout=15.0):
                print(
                    "\n❌ [ERROR] Timed out waiting for FastAPI server to start.",
                    file=sys.stderr,
                )
                return 1
            print("[INFO] Server is online and ready!")

        # Step 2: Determine test execution strategy (Local Go vs Docker Compose)
        go_bin = shutil.which("go")
        docker_bin = shutil.which("docker")

        if go_bin:
            print(f"[INFO] Using local Go toolchain: {go_bin}")
            test_cmd = [go_bin, "test", "-v", "."]
        elif docker_bin:
            print("[INFO] Go compiler not found locally.")
            print("[INFO] Automatically falling back to Docker Compose (golang:1.22-alpine)...")
            test_cmd = ["docker", "compose", "run", "--rm", "test"]
        else:
            print(
                "\n❌ [ERROR] Neither 'go' nor 'docker' were found in system PATH!\n"
                "  To execute io_test.go locally, install Go (https://go.dev/) or Docker.\n"
                "  (Note: You can bypass local check with 'git push --no-verify';\n"
                "   GitHub Actions CI will verify io_test.go automatically in the cloud).\n",
                file=sys.stderr,
            )
            return 1

        print(f"[INFO] Executing: {' '.join(test_cmd)}\n" + "-" * 65)
        test_proc = subprocess.Popen(
            test_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        output_lines = []
        subtests_passed = []
        subtests_failed = []

        assert test_proc.stdout is not None
        for line in test_proc.stdout:
            sys.stdout.write(line)
            output_lines.append(line)
            stripped = line.strip()
            if stripped.startswith("--- PASS:"):
                subtests_passed.append(stripped.replace("--- PASS: ", ""))
            elif stripped.startswith("--- FAIL:"):
                subtests_failed.append(stripped.replace("--- FAIL: ", ""))

        test_proc.wait()
        exit_code = test_proc.returncode
        full_output = "".join(output_lines)

        # Step 3: Write report file
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        status_label = "PASSED" if exit_code == 0 else "FAILED"

        report_content = [
            f"Test Suite: io_test.go (HTTP Contract Integration Tests)",
            f"Executed At: {now_str}",
            f"Overall Status: {status_label}",
            f"Exit Code: {exit_code}",
            f"Passed Subtests ({len(subtests_passed)}):",
        ]
        for t in subtests_passed:
            report_content.append(f"  - [PASS] {t}")
        if subtests_failed:
            report_content.append(f"Failed Subtests ({len(subtests_failed)}):")
            for t in subtests_failed:
                report_content.append(f"  - [FAIL] {t}")
        report_content.append("\n" + "=" * 50 + " Raw Output " + "=" * 50)
        report_content.append(full_output)

        with open(REPORT_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(report_content))

        # Step 4: Display clean, visual summary
        print("-" * 65)
        if exit_code == 0:
            print("  ✅ VERIFICATION PASSED: All io_test.go tests completed successfully!")
            for t in subtests_passed:
                print(f"     ✔ {t}")
            print(f"\n  📄 Test report saved to: {REPORT_FILE.name}")
            print("=" * 65 + "\n")
            return 0
        else:
            print("  ❌ VERIFICATION FAILED: One or more tests in io_test.go failed!")
            for t in subtests_failed:
                print(f"     ✘ {t}")
            print(f"\n  📄 Inspect details in: {REPORT_FILE.name}")
            print("=" * 65 + "\n")
            return exit_code

    finally:
        # Step 5: Clean shutdown if we started the server
        if started_by_us and server_process:
            print("[INFO] Terminating temporary FastAPI server process...")
            server_process.terminate()
            try:
                server_process.wait(timeout=4.0)
            except subprocess.TimeoutExpired:
                server_process.kill()


if __name__ == "__main__":
    sys.exit(main())
