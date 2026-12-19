# ServerDesk 협업 인수인계

- 저장소는 jjkkkk/Minecraft_Server_DESK이다. 현재 소스는 v1.11.3의 PaperPluginDesk 폴더이며 과거 ZIP은 이전 배포 기록이다. 해당 폴더의 기존 인수인계와 README는 1.10 당시 자료다.
- paperdesk.py는 UI와 Modrinth, local_update.py는 서버별 JAR 대기 및 RCON, windows_drop.py는 탐색기 드롭, operations.py는 상태·복원, config_view.py와 config_edit.py는 설정 편집을 담당한다.
- Python 3.10 이상과 tkinter가 필요하다. 루트의 python run_tests.py로 자동 업데이트 보류, 편집, 드롭·복원, 통합 스모크 검사를 실행한다. 실제 탐색기 드롭과 Paper 재시작은 별도 Windows 검증이 필요하다.
- 다음 버전은 1.12 단일 배포다. ROADMAP.md와 이슈 #3~#10에 작업을 나누었다. 제작 승인 대기 중이며 운영 서버 변경은 별도 허락이 필요하다.
