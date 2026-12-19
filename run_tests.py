"""GitHub Actions와 로컬에서 동일한 회귀 검사를 실행한다."""
from pathlib import Path
import subprocess
import sys

if __name__ == "__main__":
    app = Path(__file__).resolve().parent / "PaperPluginDesk"
    tests = sorted((app / "tests").glob("*_test.py"))
    if len(tests) < 4:
        sys.exit("기본 테스트 파일이 누락되었습니다.")
    for test in tests:
        print(test.name, flush=True)
        result = subprocess.run([sys.executable, "-B", str(test)], cwd=app,
                                stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
        if result.stderr:
            print(result.stderr, file=sys.stderr)
        if result.returncode:
            import os
            if os.getenv("GITHUB_ACTIONS"):
                detail = result.stderr[-1500:].replace("%", "%25").replace("\n", "%0A")
                print(f"::error title={test.name}::{detail}")
            sys.exit(result.returncode)
