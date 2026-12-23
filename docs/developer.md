# Paper Plugin Desk 1.11.3 · 개발자용 설명서

[운영자용](operator.md) · [유저용](user.md) · [상세 안내](../README.md)

## 개발 환경과 소스

Windows에서 Python 3.10 이상과 tkinter를 준비한다. PaperPluginDesk/paperdesk.py는 UI, local_update.py는 JAR 대기와 RCON, operations.py는 복원을 담당한다.

## 검증

루트에서 `python run_tests.py`를 실행한다. 실제 탐색기 드롭과 재시작은 별도 Windows 테스트 환경에서 검증한다.
