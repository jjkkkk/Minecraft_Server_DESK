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
        subprocess.run([sys.executable, "-B", str(test)], cwd=app, check=True)
