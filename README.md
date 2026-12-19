# ServerDesk

Windows용 Paper 플러그인 관리 도구입니다. 현재 실행 버전은 Paper Plugin Desk 1.11.3이고 ServerDesk 1.12는 제작 승인 대기 중입니다.

[배포판](https://github.com/jjkkkk/Minecraft_Server_DESK/releases/latest) · [사용법](PaperPluginDesk/사용법.txt) · [1.12 진행 상황](https://github.com/jjkkkk/Minecraft_Server_DESK/milestone/1) · [제작 계획](ROADMAP.md)

## 실행 및 테스트

Windows에서 Python 3.10 이상과 tkinter를 준비하고 PaperPluginDesk 폴더의 시작.pyw를 실행합니다. 저장소 최상위에서 아래 명령으로 회귀 검사를 실행합니다.

```sh
python run_tests.py
```

테스트는 임시 폴더를 사용합니다. 실제 서버의 설정과 로그, 비밀번호는 커밋하거나 공개 이슈에 올리지 마세요.

## 각자 Codex로 작업하기

1. 각자 GitHub 계정을 Codex에 연결하고 이 저장소를 선택합니다. [지침](AGENTS.md)과 [인수인계](CODEX_HANDOFF.md)를 확인합니다.
2. 위 진행 상황에서 작업할 이슈를 찾아 담당자를 등록합니다. 이슈에 작업 범위와 승인 여부를 확인하고 공통 파일 변경은 먼저 조율합니다.
3. 최신 main에서 작업별 브랜치를 만듭니다. 예를 들어 4번 이슈는 feature/4-tray를 사용합니다.
4. 검증 후 main을 대상으로 Pull Request를 열고 관련 이슈와 결과를 적습니다. 상대방이 변경 내용을 검토하고 Windows 검사가 통과한 뒤 병합합니다.
5. 작업 중에는 이슈에 진행 상황과 결정을 남깁니다. 완료한 이슈는 병합 시 닫고 버전 전체 검증 후 배포합니다.

### 동료의 Codex에 전달할 첫 요청 예시

> AGENTS.md, CODEX_HANDOFF.md, ROADMAP.md와 내 담당 이슈를 읽어 줘. 다른 사람이 진행 중인 PR과 작업이 겹치는지 확인하고 내 작업 범위와 검증 계획을 한국어로 정리해 줘.
