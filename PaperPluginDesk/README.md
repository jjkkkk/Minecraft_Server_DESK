# Paper Plugin Desk

Windows용 Minecraft Paper 서버 플러그인 관리자입니다. 이 소스는 배포 버전 **1.10**과 같습니다.

## 실행

1. Windows에 Python 3.10 이상과 tkinter를 설치합니다. 별도로 설치할 pip 패키지는 없습니다.
2. 저장소를 다운로드하거나 복제한 뒤 `시작.pyw`를 더블클릭합니다. 오류를 콘솔에서 보려면 같은 폴더에서 `python paperdesk.py`를 실행합니다.
3. 프로그램에서 `plugins` 폴더가 들어 있는 Paper 서버 폴더를 선택합니다. 설치·업데이트 전에는 서버를 중지합니다.

## 코드 구성

| 파일 | 담당 기능 |
| --- | --- |
| `paperdesk.py` | 화면, Modrinth 검색, 버전 비교, 플러그인 설치·업데이트 및 백업 |
| `detection.py` | 서버 파일과 로그에서 마인크래프트 버전 감지 |
| `diagnostics.py` | 사용자 설정 저장, 진단 로그 기록과 내보내기 |
| `notifications.py` | ntfy 알림과 Windows 예약 작업 |
| `windows_controls.py` | Windows 업데이트 정책과 재시작 보호 |
| `시작.pyw` / `Start.cmd` | GUI 실행 / 콘솔 실행 |

세부 설정과 사용 순서는 [사용법.txt](사용법.txt)에 있습니다. GitHub 저장소를 만들 때는 압축을 풀고 README.md가 있는 폴더의 내용물을 저장소 루트에 넣으면 됩니다.

## 1.8 운영 기능

- config_view.py는 설정 파일 탐색·수동 연결, 읽기 전용 한글 설명과 원본 열기를 담당합니다.
- operations.py는 Minecraft 상태 프로토콜 조회, 업데이트 기록·복원과 서버 로그 확인을 담당합니다.
- 1.8에 등록한 업데이트 기록은 서버 폴더의 paperdesk-backups에 저장됩니다.
- 정기 알림에 서버 포트 상태를 포함하려면 서버를 선택한 후 알림 등록을 다시 실행합니다.
- tests/smoke_test.py를 저장소 루트에서 Python으로 실행하면 샘플 폴더에서 주요 동작을 검증합니다.

## 1.9 설정 편집
config_edit.py는 설정값 교체, JSON 검사, 원본 변경 감지와 파일 저장을 담당합니다. server_profiles.py는 서버 등록과 서버별 설정 전환을 담당합니다.
tests/editor_test.py에서 설정값 편집과 서버 전환을 확인할 수 있습니다.

1.10은 서버별 탭, 상단 업데이트 버튼, 서버별 30분 주기 자동 업데이트 및 원본 설정 주석 표시를 제공합니다.
