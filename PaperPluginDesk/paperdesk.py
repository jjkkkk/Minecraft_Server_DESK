import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
import webbrowser
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from queue import SimpleQueue
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
import ssl
import subprocess
import sys
from urllib.error import URLError

from detection import detect
from server_profiles import Profiles
import config_view
import operations
import diagnostics as diag
from diagnostics import LOG, error_code
from collections import Counter
from urllib.error import HTTPError
import time

API = "https://api.modrinth.com/v2"
HEADERS = {"User-Agent": "PaperPluginDesk/1.10 (desktop plugin manager)"}


PLUGIN_LOADERS = ("paper", "spigot", "bukkit")


def api(route, params=None, body=None):
    url = API + route + ("?" + urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    req = Request(url, data=data, headers={**HEADERS, "Content-Type": "application/json"})
    for attempt in range(2):
        try:
            with urlopen(req, timeout=30) as res:
                return json.load(res)
        except HTTPError as exc:
            LOG.warning("api route=%s attempt=%d %s", route, attempt+1, error_code(exc))
            retry = exc.headers.get("Retry-After", "1")
            exc.close()
            if attempt or exc.code not in (429,502,503,504) or not retry.isdigit() or int(retry) > 10:
                raise
            time.sleep(int(retry))
        except (OSError, ValueError) as exc:
            LOG.warning("api route=%s %s", route, error_code(exc))
            raise


def digest(path):
    h = hashlib.sha512()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory(folder, allow_lookup_failure=False):
    rows = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() == ".jar" and path.is_file() and not path.is_symlink():
            try:
                rows.append({"path": path, "hash": digest(path)})
            except OSError as exc:
                LOG.warning("hash failed file=%s %s", path.name, error_code(exc))
                if not allow_lookup_failure:
                    raise
                rows.append({"path": path, "hash": "", "version": {}, "lookup_error": str(exc)})
    for i in range(0, len(rows), 100):
        batch = [r for r in rows[i:i + 100] if r["hash"]]
        if not batch:
            continue
        try:
            by_hash = api("/version_files", body={"algorithm": "sha512", "hashes": [r["hash"] for r in batch]})
        except (OSError, ValueError) as exc:
            if not allow_lookup_failure:
                raise
            by_hash = {}
            for row in batch:
                row["lookup_error"] = str(exc)
        for row in batch:
            row["version"] = by_hash.get(row["hash"], {})
    return rows


def search(game, query, offset, order="relevance"):
    facets = [["categories:" + loader for loader in PLUGIN_LOADERS], ["versions:" + game]]
    return api("/search", {"facets": json.dumps(facets), "query": query, "limit": 25, "offset": offset, "index": order})


KST = timezone(timedelta(hours=9))
SEARCH_COLUMNS = ("name", "author", "downloads", "updated", "info")
LOCAL_COLUMNS = ("name", "info", "new", "status", "filename")


def search_cells(hit):
    try:
        stamp = datetime.fromisoformat(hit["date_modified"].replace("Z", "+00:00"))
        date = stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).astimezone(KST).date().isoformat()
    except (KeyError, AttributeError, ValueError):
        date = "—"
    count = hit.get("downloads")
    return (hit["title"], hit.get("author") or "—", f"{count:,}" if isinstance(count, int) else "—",
            date, hit.get("description") or "")


def choose_file(version):
    jars = [f for f in version["files"] if f["filename"].lower().endswith(".jar")]
    primary = [f for f in jars if f["primary"]]
    return primary[0] if len(primary) == 1 else jars[0] if len(jars) == 1 else None


class NoRelease(ValueError):
    pass


def latest(project, game):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", project):
        raise ValueError("Modrinth 프로젝트 ID 오류")
    versions = api("/project/" + project + "/version", {"loaders": json.dumps(PLUGIN_LOADERS), "game_versions": json.dumps([game])})
    valid = [v for v in versions if v["project_id"] == project and game in v["game_versions"]
             and any(loader in PLUGIN_LOADERS for loader in v["loaders"]) and v["version_type"] == "release" and choose_file(v)]
    LOG.info("release lookup project=%s mc=%s returned=%d eligible=%d", project, game, len(versions), len(valid))
    if not valid:
        raise NoRelease("호환 정식판 없음")
    return max(valid, key=lambda v: datetime.fromisoformat(v["date_published"].replace("Z", "+00:00")))


def windows_download(url, path):
    # Use Windows' bundled curl, with the user's curl configuration disabled.
    exe = Path(os.environ["SystemRoot"]) / "System32" / "curl.exe"
    args = [str(exe), "--disable", "--proto", "=https", "--proto-redir", "=https",
            "--location", "--max-redirs", "4", "--fail", "--silent", "--show-error",
            "--connect-timeout", "15", "--max-time", "120", "--user-agent", HEADERS["User-Agent"],
            "--output", str(path), "--url", url]
    try:
        result = subprocess.run(args, capture_output=True, timeout=125, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.warning("windows download unavailable error=%s", error_code(exc))
        raise RuntimeError("Windows 다운로드를 실행하지 못했습니다. 진단 로그를 확인하세요.") from exc
    if result.returncode:
        detail = re.findall(rb"0x[0-9a-fA-F]{8}|SEC_E_[A-Z_]+|CERT_E_[A-Z_]+", result.stderr)
        LOG.warning("windows download failed curl_exit=%s detail=%s", result.returncode,
                    ",".join(v.decode("ascii") for v in detail))
        raise RuntimeError(f"Windows 다운로드도 실패했습니다 (curl {result.returncode}). 진단 로그를 내보내 주세요.")
    LOG.info("windows download complete")


def download(file, path):
    if urlsplit(file["url"]).netloc != "cdn.modrinth.com" or urlsplit(file["url"]).scheme != "https":
        raise ValueError("Modrinth CDN 주소를 확인할 수 없습니다.")
    try:
        with urlopen(Request(file["url"], headers=HEADERS), timeout=60) as src, path.open("wb") as dst:
            shutil.copyfileobj(src, dst)
    except (URLError, ssl.SSLCertVerificationError) as exc:
        reason = getattr(exc, "reason", exc)
        if sys.platform != "win32" or not isinstance(reason, ssl.SSLCertVerificationError):
            raise
        LOG.warning("CDN TLS verification failed code=%s reason=%s; retry using Windows curl",
                    getattr(reason, "verify_code", None), getattr(reason, "verify_message", None))
        windows_download(file["url"], path)
    LOG.info("stage=verify SHA-512 file=%s", file["filename"])
    if digest(path) != file["hashes"]["sha512"]:
        raise ValueError("다운로드 파일의 SHA-512가 일치하지 않습니다.")
    with zipfile.ZipFile(path) as jar:
        if not {"plugin.yml", "paper-plugin.yml"}.intersection(jar.namelist()):
            raise ValueError("Paper 플러그인 설명 파일이 없는 JAR입니다.")


def installed(rows, project):
    matches = [r for r in rows if r["version"].get("project_id") == project]
    if len(matches) > 1:
        raise ValueError("같은 프로젝트의 JAR가 여러 개 있습니다. 서버 폴더를 확인하세요.")
    return matches[0] if matches else None


def release_filename(file):
    name = file["filename"]
    if (not isinstance(name, str) or not name.lower().endswith(".jar")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or PureWindowsPath(name).is_reserved()):
        raise ValueError("배포 파일명을 Windows에 그대로 저장할 수 없습니다.")
    return name


def move_new(source, target):
    if os.name == "nt":
        os.rename(source, target)  # Windows refuses existing destinations.
    else:
        os.link(source, target)
        try:
            source.unlink()
        except OSError:
            target.unlink()
            raise


def commit(folder, version, old, report=None, stop_check=None):
    file = choose_file(version)
    target = folder / release_filename(file)
    original = old["path"] if old else None
    if os.path.lexists(target) and target != original:
        raise FileExistsError(f"같은 배포 파일명이 이미 있습니다: {target.name}")
    fd, name = tempfile.mkstemp(dir=folder, suffix=".tmp")
    os.close(fd)
    staged = Path(name)
    try:
        stage = "download / verify"
        LOG.info("stage=download target=%s source=%s", target.name, file["filename"])
        if report: report("다운로드 및 검증")
        download(file, staged)
        if old:
            if report: report("이전 JAR 백업")
            stage = "backup"
            LOG.info("stage=backup file=%s", target.name)
            backup_dir = folder.parent / "paperdesk-backups"
            backup_dir.mkdir(exist_ok=True)
            backup = backup_dir / (uuid.uuid4().hex[:12] + "-" + original.name)
            shutil.copy2(original, backup)
            if digest(backup) != old["hash"] or digest(original) != old["hash"]:
                raise ValueError("설치 파일이 변경되었습니다. 목록을 다시 확인하세요.")
            path,record=operations.record_update(folder.parent,old,target,backup,version,file,jar_field(staged,"name"))
            if report: report("파일 교체")
            stage = "replace"
            LOG.info("stage=replace file=%s", target.name)
            if stop_check and not stop_check():
                raise ValueError("서버 상태 변경 · 파일 교체 보류")
            os.replace(staged, original)
            if original.name != target.name:
                try:
                    move_new(original, target)
                except OSError:
                    # Restore atomically through the verified backup, retaining the backup itself.
                    shutil.copy2(backup, staged)
                    os.replace(staged, original)
                    raise
            record["state"]="교체 완료"
            operations.write_record(path,record)
        else:
            move_new(staged, target)
    except Exception as exc:
        LOG.warning("install failed file=%s stage=%s error=%s", target.name, stage, error_code(exc))
        if isinstance(exc, PermissionError):
            raise PermissionError(f"{target.name} · {stage} 단계에서 접근이 거부되었습니다. 서버 종료 및 폴더 쓰기 권한을 확인하세요.") from exc
        if isinstance(exc, ValueError):
            LOG.warning("validation file=%s detail=%s", target.name, exc)
        raise
    finally:
        staged.unlink(missing_ok=True)
    LOG.info("install complete file=%s", target.name)
    return target.name


UPDATE = "업데이트 가능"


def jar_field(path, field):
    """Read simple top-level version scalars from otherwise unidentified plugins."""
    try:
        with zipfile.ZipFile(path) as jar:
            for name in ("paper-plugin.yml", "plugin.yml"):
                if name not in jar.namelist() or jar.getinfo(name).file_size > 262144:
                    continue
                descriptor = jar.read(name).decode("utf-8-sig", "replace")
                match = re.search(rf"""(?m)^{re.escape(field)}[ \t]*:[ \t]*(?:"([^"\n]+)"|'([^'\n]+)'|([^#\n]+))""", descriptor)
                if match:
                    return next(v.strip() for v in match.groups() if v)
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        pass
    return "—"


def published(version):
    return datetime.fromisoformat(version["date_published"].replace("Z", "+00:00"))


def comparisons(folder, game):
    rows = inventory(folder, allow_lookup_failure=True)
    projects = [r["version"].get("project_id") for r in rows]
    titles = {}
    ids = list(dict.fromkeys(project for project in projects if project))
    for start in range(0, len(ids), 100):
        try:
            records = api("/projects", {"ids": json.dumps(ids[start:start+100])})
            titles.update({r["id"]: r["title"] for r in records if r.get("title")})
        except (OSError, ValueError, KeyError) as exc:
            LOG.warning("project titles unavailable %s", error_code(exc))
    for row, project in zip(rows, projects):
        row["title"] = titles.get(project) or jar_field(row["path"], "name")
        if row["title"] == "—":
            row["title"] = "이름 미확인"
        local = row["version"]
        row["local_number"] = local.get("version_number") or jar_field(row["path"], "version")
        if not project:
            row["status"] = "조회 실패 · " + row["lookup_error"] if "lookup_error" in row else "Modrinth 미식별"
            continue
        if projects.count(project) > 1:
            row["status"] = "중복 설치 확인"
            continue
        try:
            target = latest(project, game)
            row["candidate"] = target
            if local["id"] == target["id"]:
                row["status"] = "최신"
            elif published(local) >= published(target):
                row["status"] = "설치본 유지 · 게시일 같거나 이후"
            else:
                row["status"] = UPDATE
        except NoRelease:
            row["status"] = "호환 정식판 없음"
        except (OSError, ValueError, KeyError) as exc:
            row["status"] = f"조회 실패 · {exc}"
    for row in rows:
        status = row["status"].split(" · ")[0]
        LOG.info("compare mc=%s file=%s project=%s installed=%s candidate=%s status=%s", game,
                 row["path"].name, row["version"].get("project_id","?"), row["local_number"],
                 row.get("candidate", {}).get("version_number","—"), status)
    return rows


def dependency_issue(target, current):
    """Check declared requirements and conflicts in both directions."""
    versions = [v for v in current if v and v["project_id"] != target["project_id"]] + [target]
    affected_ids = current_target_ids(current, target)
    for owner in versions:
        for dep in owner.get("dependencies", []):
            project, vid = dep.get("project_id"), dep.get("version_id")
            if owner is not target and project != target["project_id"] and vid not in affected_ids:
                continue
            present = any((v["id"] == vid if vid else project and v["project_id"] == project) for v in versions)
            label = str(dep.get("file_name") or vid or project or "이름 미등록")
            if dep["dependency_type"] == "required" and not present:
                return "필수 의존성 확인 · " + label
            if dep["dependency_type"] == "incompatible" and present:
                return "호환되지 않는 조합 · " + label
    return ""


def current_target_ids(current, target):
    return {v["id"] for v in current if v and v["project_id"] == target["project_id"]} | {target["id"]}


def apply_batch(folder, planned, progress=None, stop_check=None):
    rows = inventory(folder)
    changed, issues = [], []
    pending = []
    for item in planned:
        try:
            fresh = installed(rows, item["version"]["project_id"])
            if fresh is None or fresh["hash"] != item["hash"] or fresh["path"] != item["path"]:
                raise ValueError("파일이 바뀌었습니다. 목록을 다시 확인하세요.")
            pending.append((fresh, item["candidate"]))
        except ValueError as exc:
            LOG.warning("batch precheck file=%s reason=%s", item["path"].name, exc)
            issues.append(f"{item['path'].name} · {exc}")
    while pending:
        deferred = []
        reasons = []
        for old, target in pending:
            reason = dependency_issue(target, [r["version"] for r in rows])
            if reason:
                deferred.append((old, target))
                reasons.append(f"{old['path'].name} · {reason}")
                continue
            try:
                def report(stage):
                    if progress:progress(f"{len(changed)+len(issues)+1}/{len(planned)} · {old['path'].name} · {stage}")
                if stop_check and not stop_check():
                    raise ValueError("서버 상태 변경 · 자동 적용 보류")
                changed.append(commit(folder, target, old, report, stop_check))
                old["version"] = target
            except Exception as exc:
                LOG.warning("batch failed file=%s error=%s", old["path"].name, error_code(exc))
                issues.append(f"{old['path'].name} · {exc}")
        if len(deferred) == len(pending):
            for reason in reasons:
                LOG.warning("dependency deferred %s", reason)
            issues.extend(reasons)
            break
        pending = deferred
    LOG.info("batch result changed=%d skipped=%d", len(changed), len(issues))
    return changed, issues


class Desk:
    def __init__(self, win):
        self.win = win
        self.prefs = diag.load_settings()
        self.save_job = None
        self.ready = False
        win.title("Paper Plugin Desk 1.11.3 · Modrinth")
        win.geometry("980x650")
        win.minsize(720, 485)
        self.events = SimpleQueue()
        self.progress = SimpleQueue()
        self.failed = {}
        self.sort = tk.StringVar(value="관련도순")
        self.server_state = tk.StringVar()
        self.busy = False
        self.data = []
        self.offset = 0
        self.total = 0
        self.mode = ""
        self.context = None
        self.root = tk.StringVar(value=self.prefs.get("root", ""))
        self.game = tk.StringVar(value=self.prefs.get("game", ""))
        self.query = tk.StringVar(value=self.prefs.get("query", ""))
        self.status = tk.StringVar(value="서버 폴더와 정확한 마인크래프트 버전을 입력하세요.")
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Paper 플러그인 관리", font=("Malgun Gothic", 17, "bold")).pack(anchor="w")
        self.profiles=Profiles(self,frame)
        from local_update import controls
        controls(self, frame)
        updates=ttk.Frame(frame)
        updates.pack(fill="x",pady=4)
        self.bulk_buttons = []
        for title, all_rows in [("전체 업데이트", True), ("선택 플러그인 업데이트", False)]:
            button = ttk.Button(updates, text=title, state="disabled", command=lambda all_rows=all_rows: self.bulk(all_rows))
            button.pack(side="left", padx=3)
            self.bulk_buttons.append(button)
        self.automatic=tk.BooleanVar()
        self.auto_due={}
        ttk.Checkbutton(updates,text="자동 업데이트 (30분)",variable=self.automatic,command=self.toggle_auto).pack(side="left",padx=8)
        self.sync_auto()
        win.after(3000,self.auto_tick)
        settings = ttk.Frame(frame)
        settings.pack(fill="x", pady=12)
        ttk.Label(settings, text="대상 폴더").pack(side="left")
        ttk.Entry(settings, textvariable=self.root,state="readonly").pack(side="left", expand=True, fill="x", padx=6)
        ttk.Button(settings, text="서버 선택·추가", command=self.profiles.add).pack(side="left")
        ttk.Label(settings, text="  MC 버전").pack(side="left")
        self.game_box = ttk.Combobox(settings, textvariable=self.game, width=11)
        self.game_box.pack(side="left", padx=5)
        ttk.Button(settings,text="버전 감지",command=self.detect_version).pack(side="left")
        self.root.trace_add("write", self.path_changed)
        self.detect_job = None
        if os.name == "nt":
            from windows_controls import WindowsControls
            self.windows_controls = WindowsControls(frame, self)
            from notifications import NotificationPanel
            self.notifications = NotificationPanel(frame, self)
        tools = ttk.Frame(frame);tools.pack(fill="x",pady=(0,5))
        for title,fn in [("서버 설정",lambda:self.inspect_panel("server")),("플러그인 설정",lambda:self.inspect_panel("plugin")),("업데이트 기록 · 복원",lambda:self.inspect_panel("history")),("실패 항목 재시도",self.retry)]:
            ttk.Button(tools,text=title,command=fn).pack(side="left",padx=2)
        ttk.Label(tools,textvariable=self.server_state).pack(side="right")
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(0, 10))
        box = ttk.Entry(bar, textvariable=self.query)
        box.pack(side="left", fill="x", expand=True, padx=(0, 5))
        box.bind("<Return>", lambda _: self.show_search(0))
        order=ttk.Combobox(bar,textvariable=self.sort,values=("관련도순","다운로드순","최근 업데이트순"),state="readonly",width=12)
        order.pack(side="left")
        order.bind("<<ComboboxSelected>>",lambda _:self.show_search(0))
        ttk.Button(bar, text="Modrinth 검색", command=lambda: self.show_search(0)).pack(side="left")
        ttk.Button(bar, text="설치 목록 · 버전 비교", command=self.show_local).pack(side="left", padx=5)
        pane = ttk.Frame(frame)
        pane.pack(fill="both", expand=True)
        style = ttk.Style(win)
        body_font = tkfont.nametofont("TkDefaultFont")
        row_height = max(round(win.winfo_fpixels("23p")), body_font.metrics("linespace") + round(win.winfo_fpixels("8p")))
        style.configure("Plugins.Treeview", font=body_font, rowheight=row_height)
        style.configure("Plugins.Treeview.Heading", padding=(6, 5))
        self.table = ttk.Treeview(pane, style="Plugins.Treeview", columns=SEARCH_COLUMNS,
                                  displaycolumns=SEARCH_COLUMNS, show="headings", selectmode="extended")
        self.table.tag_configure("stripe", background="#F1F5F9", foreground="#182536")
        self.table.grid(row=0, column=0, sticky="nsew")
        pane.rowconfigure(0, weight=1)
        pane.columnconfigure(0, weight=1)
        scroll = ttk.Scrollbar(pane, command=self.table.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        across = ttk.Scrollbar(pane, orient="horizontal", command=self.table.xview)
        across.grid(row=1, column=0, sticky="ew")
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=across.set)
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=9)
        for label, fn in [("이전", lambda: self.page(-25)), ("다음", lambda: self.page(25)), ("Modrinth 페이지", self.open_project), ("설치 / 업데이트 확인", self.preview)]:
            ttk.Button(actions, text=label, command=fn).pack(side="left", padx=(0, 5))
        ttk.Label(frame, textvariable=self.status, wraplength=820).pack(anchor="w")
        ttk.Button(frame, text="진단 로그 내보내기…", command=self.export).pack(anchor="e")
        self.layout_table("search")
        self.ready = True
        for var in (self.root, self.game, self.query):
            var.trace_add("write", self.schedule_save)
        win.protocol("WM_DELETE_WINDOW", self.close)
        if self.root.get():
            win.after_idle(self.restore_profile)
        win.after(100, self.poll)
        win.after_idle(lambda:operations.monitor(self,self.server_state))
        self.table.bind("<Button-3>", self.context_menu)

    def sync_auto(self):
        profile=self.profiles.servers.get(self.profiles.active(),{})
        self.automatic.set(bool(profile.get("auto_update")))

    def toggle_auto(self):
        key=self.profiles.active()
        profile=self.profiles.servers.get(key)
        if not profile or self.busy:
            self.sync_auto()
            self.status.set("작업이 끝난 뒤 등록된 서버에서 설정하세요.")
            return
        profile["auto_update"]=self.automatic.get()
        self.auto_due[key]=0
        self.persist()
        self.status.set("자동 업데이트 켜짐 · 서버 중지 확인 시 적용" if self.automatic.get() else "자동 업데이트 꺼짐")

    def auto_tick(self):
        self.win.after(10000,self.auto_tick)
        if self.busy:return
        self.profiles.capture()
        for key,r in self.profiles.servers.items():
            if not r.get("auto_update") or time.monotonic()<self.auto_due.get(key,0):continue
            self.auto_due[key]=time.monotonic()+1800
            root=Path(r["root"])
            game=r.get("game","")
            if not (root/"plugins").is_dir() or (root/"plugins").is_symlink() or not re.fullmatch(r"\d+(?:\.\d+){1,3}",game):continue
            folder=root/"plugins"
            def job():
                rows=comparisons(folder,game)
                planned=[row for row in rows if row["status"]==UPDATE]
                if not planned:return "업데이트 대상 0개"
                if operations.status(root)!="포트 닫힘":return f"{len(planned)}개 대기 · 서버 실행 중 또는 상태 미확인"
                changed,issues=apply_batch(folder,planned,stop_check=lambda:operations.status(root)=="포트 닫힘")
                return f"완료 {len(changed)}개 · 미적용 {len(issues)}개"
            def done(result):
                msg=f"{r['name']} 자동 업데이트 · {result}"
                LOG.info(msg)
                self.status.set(msg)
                if self.mode=="local" and key==self.profiles.active():self.show_local()
            self.run(f"{r['name']} 자동 업데이트 확인 중…",job,done)
            return

    def context_menu(self,event):
        item=self.table.identify_row(event.y)
        if self.mode=="local" and item:
            self.table.selection_set(item)
            menu=tk.Menu(self.win,tearoff=False)
            menu.add_command(label="플러그인 설정",command=lambda:self.inspect_panel("plugin"))
            try:menu.tk_popup(event.x_root,event.y_root)
            finally:menu.destroy()

    def inspect_panel(self,kind):
        if self.busy:return
        root=Path(self.root.get().strip().strip('"'))
        if not root.is_absolute() or not (root/"plugins").is_dir():
            self.status.set("서버 폴더를 먼저 선택하세요.");return
        if kind=="history":operations.history(self,root);return
        row=None
        if kind=="plugin":
            if self.mode!="local" or self.config()!=self.context or not self.table.selection():
                self.status.set("설치 목록에서 플러그인을 선택하세요.");return
            row=self.data[int(self.table.selection()[0])]
        config_view.panel(self,root,row)

    def retry(self):
        cfg=self.config()
        if not cfg or self.busy:return
        keys=self.failed.get(cfg,set())
        if not keys:
            self.status.set("이 서버와 버전에서 다시 시도할 실패 항목이 없습니다.");return
        def ready(rows):
            self.render_local(cfg,rows)
            ids=[str(i) for i,r in enumerate(rows) if r["version"].get("project_id") in keys and r["status"]==UPDATE]
            if ids:
                self.table.selection_set(ids)
                self.bulk(False)
            else:self.status.set("재시도 가능한 항목이 없습니다. 설치 목록의 상태를 확인하세요.")
        self.run("실패 항목 재확인 중…",lambda:comparisons(*cfg),ready)


    def restore_profile(self):
        path = Path(self.root.get())
        if not path.is_absolute() or not (path / "plugins").is_dir():
            self.status.set("저장된 서버 폴더를 찾을 수 없습니다. 찾아보기에서 선택하세요.")
        elif self.game.get():
            choices = detect(path)
            self.game_box.configure(values=list(choices))
            if len(choices) == 1 and self.prefs.get("auto_game") == self.game.get():
                self.game.set(next(iter(choices)))
                self.prefs["auto_game"] = self.game.get()
            self.show_local()
        else:
            self.detect_version()

    def schedule_save(self, *_):
        if not self.ready:
            return
        if self.save_job:
            self.win.after_cancel(self.save_job)
        self.save_job = self.win.after(400, self.persist)

    def persist(self):
        if self.save_job:
            self.win.after_cancel(self.save_job)
        self.save_job = None
        self.profiles.capture()
        self.prefs.update(root=self.root.get(), game=self.game.get(), query=self.query.get())
        try:
            diag.save_settings(self.prefs)
        except OSError as exc:
            LOG.warning("settings write %s", error_code(exc))
            self.status.set("설정을 저장할 수 없습니다. 사용자 폴더 쓰기 권한을 확인하세요.")

    def close(self):
        if self.busy:
            self.status.set("진행 중인 작업이 끝나면 창을 닫을 수 있습니다.")
            return
        self.persist()
        self.win.destroy()

    def export(self):
        name = filedialog.asksaveasfilename(title="진단 로그 저장", defaultextension=".zip",
                initialfile=f"PaperPluginDesk-log-{datetime.now():%Y%m%d-%H%M%S}.zip", filetypes=[("ZIP", "*.zip")])
        if name:
            try:
                diag.export_logs(name)
                self.status.set("진단 로그 ZIP을 저장했습니다.")
            except (OSError, ValueError) as exc:
                messagebox.showerror("로그 내보내기", str(exc))

    def path_changed(self, *_):
        if self.detect_job is not None:
            self.win.after_cancel(self.detect_job)
        self.detect_job = self.win.after(350, self.detect_version)
        self.prefs.pop("auto_game", None)
        self.game.set("")
        self.game_box.configure(values=())

    def detect_version(self):
        if self.detect_job is not None:
            self.win.after_cancel(self.detect_job)
            self.detect_job = None
        path = Path(self.root.get().strip().strip('"'))
        if not path.is_absolute() or not path.is_dir():
            return
        choices = detect(path)
        self.game_box.configure(values=list(choices))
        if len(choices) == 1:
            game, source = next(iter(choices.items()))
            self.prefs["auto_game"] = game
            self.game.set(game)
            if (path / "plugins").is_dir() and not self.busy:
                self.show_local()
                return
            self.status.set(f"마인크래프트 {game} 자동 감지 · {source}")
        elif len(choices) > 1:
            self.game.set("")
            self.status.set("여러 버전이 발견되었습니다. MC 버전 목록에서 선택하세요.")
        elif not self.game.get():
            self.status.set("버전을 찾지 못했습니다. 서버나 프로필을 한 번 실행하거나 MC 버전을 입력하세요.")

    def layout_table(self, mode):
        cols = LOCAL_COLUMNS if mode == "local" else SEARCH_COLUMNS
        self.table.configure(displaycolumns="#all", columns=cols)
        settings = {
            "name": ("플러그인 정식 이름" if mode == "local" else "플러그인 이름",
                     180 if mode == "local" else 180, "w", True),
            "filename": ("실제 JAR 파일명", 240, "w", True),
            "author": ("만든이", 115, "w", False), "downloads": ("다운로드 수", 98, "e", False),
            "updated": ("최근 업데이트일", 112, "center", False),
            "info": ("설치 버전", 125, "center", False) if mode == "local" else ("설명", 250, "w", True),
            "new": ("최신 호환 버전", 125, "center", False), "status": ("상태", 160, "w", True),
        }
        scale = self.win.winfo_fpixels("1i") / 96
        for col in cols:
            label, width, anchor, stretch = settings[col]
            self.table.heading(col, text=label, anchor=anchor)
            self.table.column(col, width=round(width*scale), minwidth=round(width*scale*0.8),
                              anchor=anchor, stretch=stretch)

    def run(self, label, task, done):
        if self.busy:
            return
        self.busy = True
        self.status.set(label)
        LOG.info("task start %s", label)
        def worker():
            try:
                result = task()
                LOG.info("task complete %s", label)
                self.events.put((done, result, None))
            except Exception as exc:
                LOG.warning("task failed %s %s", label, error_code(exc))
                self.events.put((done, None, str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        while not self.progress.empty():self.progress.get()()
        if not self.events.empty():
            done, result, error = self.events.get()
            self.busy = False
            self.refresh_pending()
            if error:
                self.status.set(error)
                messagebox.showerror("작업 확인", error)
            else:
                done(result)
        self.win.after(100, self.poll)

    def browse(self):
        if not self.busy:
            value = filedialog.askdirectory(title="plugins 폴더가 들어 있는 서버 폴더 선택")
            if value:
                self.root.set(value)

    def config(self):
        path = Path(self.root.get().strip().strip('"'))
        folder = path / "plugins"
        game = self.game.get().strip()
        if not path.is_absolute() or not folder.is_dir() or folder.is_symlink():
            self.status.set("plugins 폴더가 있는 서버 폴더를 선택하세요.")
        elif not re.fullmatch(r"\d+(?:\.\d+){1,3}", game):
            self.status.set("26.x 대신 실제 서버 버전을 입력하세요. 예: 26.1.2")
        else:
            return folder.resolve(), game

    def render(self, mode, config, data, cells):
        if self.mode != mode:
            self.layout_table(mode)
        for button in self.bulk_buttons:
            button.configure(state="normal" if mode == "local" else "disabled")
        self.context, self.mode, self.data = config, mode, data
        self.table.delete(*self.table.get_children())
        for i, values in enumerate(cells):
            self.table.insert("", "end", iid=str(i), values=values, tags=("stripe",) if i % 2 else ())

    def show_search(self, offset):
        cfg = self.config()
        if not cfg or self.busy:
            return
        query = self.query.get().strip()
        def done(res):
            self.offset, self.total, self.last_query = offset, res["total_hits"], query
            rows = res["hits"]
            self.render("search", cfg, rows, [search_cells(r) for r in rows])
            self.status.set(f"검색 결과 {self.total}개 · {offset + 1}–{offset + len(rows)}" if rows else "검색 결과가 없습니다.")
        order={"다운로드순":"downloads","최근 업데이트순":"updated"}.get(self.sort.get(),"relevance")
        def fetch():
            result=search(cfg[1],query,offset,order)
            rows=inventory(cfg[0],allow_lookup_failure=True)
            known={r["version"].get("project_id") for r in rows}
            for hit in result["hits"]:
                if hit["project_id"] in known:hit["title"]="[설치됨] "+hit["title"]
            return result
        self.run("Modrinth 검색 중…",fetch,done)

    def page(self, delta):
        if self.mode == "search" and self.query.get().strip() == self.last_query and self.config() == self.context and 0 <= self.offset + delta < self.total:
            self.show_search(self.offset + delta)

    def show_local(self):
        cfg = self.config()
        if not cfg or self.busy:
            return
        self.run("설치 파일과 Modrinth 호환 버전 비교 중…", lambda: comparisons(*cfg), lambda rows:self.render_local(cfg,rows))

    def render_local(self,cfg,rows):
        if self.config() != cfg:
            return
        cells = [(r["title"], r["local_number"], r.get("candidate", {}).get("version_number", "—"), r["status"], r["path"].name) for r in rows]
        self.render("local", cfg, rows, cells)
        count = sum(r["status"] == UPDATE for r in rows)
        self.status.set(f"설치 {len(rows)}개 · 업데이트 가능 {count}개 · Ctrl 또는 Shift로 여러 항목을 선택할 수 있습니다.")

    def bulk(self, all_rows):
        if self.busy or self.mode != "local":
            return
        if self.config() != self.context:
            self.status.set("서버 경로 또는 버전이 변경되었습니다. 설치 목록 · 버전 비교를 다시 누르세요.")
            return
        rows = self.data if all_rows else [self.data[int(i)] for i in self.table.selection()]
        planned = [r for r in rows if r["status"] == UPDATE]
        if not planned:
            counts = Counter(r["status"].split(" · ")[0] for r in rows)
            summary = ", ".join(f"{k} {v}개" for k, v in counts.items())
            LOG.info("no update candidates: %s", summary or "no selection")
            self.status.set("업데이트 대상 없음 · " + summary if rows else "업데이트할 플러그인을 선택하세요.")
            return
        folder, game = self.context
        lines = [f"{r['path'].name}   {r['local_number']} → {r['candidate']['version_number']}" for r in planned]
        summary = "\n".join(lines[:12])
        if len(lines) > 12:
            summary += f"\n외 {len(lines)-12}개"
        if operations.status(folder.parent)=="실행 중":
            messagebox.showinfo("서버 실행 중","서버를 중지한 뒤 업데이트하세요.");return
        if not messagebox.askyesno("플러그인 업데이트", f"{folder}\nPaper {game} · 대상 {len(lines)}개\n\n{summary}\n\n서버를 중지했으며 업데이트를 적용할까요?"):
            return
        self.failed.setdefault((folder,game),set()).update(r["version"]["project_id"] for r in planned)
        def done(result):
            changed, issues = result
            failed=self.failed.setdefault((folder,game),set())
            for r in planned:
                key=r["version"]["project_id"]
                if choose_file(r["candidate"])["filename"] in changed:failed.discard(key)
                else:failed.add(key)
            messagebox.showinfo("업데이트 결과", f"업데이트 완료 {len(changed)}개 · 미적용 {len(issues)}개" + ("\n\n" + "\n".join(issues) if issues else ""))
            self.show_local()
        self.run("플러그인 백업 및 업데이트 중…", lambda: apply_batch(folder, planned, lambda msg:self.progress.put(lambda:self.status.set(msg))), done)

    def selection(self):
        ids = self.table.selection()
        if self.busy or not ids:
            return
        if self.config() != self.context:
            self.status.set("설정이 바뀌었습니다. 검색 또는 설치 목록을 다시 누르세요.")
            return
        row = self.data[int(ids[0])]
        project = row.get("project_id") if self.mode == "search" else row["version"].get("project_id")
        if not project:
            self.status.set("Modrinth에서 식별할 수 없는 JAR입니다.")
        return project

    def open_project(self):
        project = self.selection()
        if project:
            webbrowser.open("https://modrinth.com/plugin/" + project)

    def preview(self):
        if self.mode == "local":
            self.bulk(False)
            return
        project = self.selection()
        if not project:
            return
        folder, game = self.context
        def inspect():
            v = latest(project, game)
            rows = inventory(folder)
            old = installed(rows, project)
            deps = []
            for d in v.get("dependencies", []):
                if d["dependency_type"] != "required":
                    continue
                pid, vid = d.get("project_id"), d.get("version_id")
                if any((vid and r["version"].get("id") == vid) or (not vid and pid and r["version"].get("project_id") == pid) for r in rows):
                    continue
                name = d.get("file_name") or pid or vid or "이름 미등록"
                if pid:
                    name = api("/project/" + pid).get("title", name)
                deps.append((name, vid))
            return v, old, deps, any(not r["version"] for r in rows)
        def confirm(result):
            v, old, deps, unknown = result
            if old:
                a, b = old["version"], v
                if a["id"] == b["id"] or datetime.fromisoformat(a["date_published"].replace("Z", "+00:00")) >= datetime.fromisoformat(b["date_published"].replace("Z", "+00:00")):
                    self.status.set("이미 같은 릴리스 또는 더 최근 버전이 설치되어 있습니다.")
                    return
            if deps:
                labels = [name + (f" (버전 ID {vid})" if vid else "") for name, vid in deps]
                if messagebox.askyesno("필수 의존성", "먼저 설치할 항목\n" + "\n".join(labels) + "\n\n첫 항목을 Modrinth에서 검색할까요?"):
                    self.query.set(deps[0][0])
                    self.show_search(0)
                else:
                    self.status.set("필수 의존성을 설치한 뒤 다시 확인하세요.")
                return
            before = old["version"]["version_number"] + " → " if old else ""
            prompt = f"{choose_file(v)['filename']}\n버전  {before}{v['version_number']}\n대상  {folder}\n\n"
            if unknown:
                prompt += "미식별 JAR가 있습니다. 같은 플러그인이 있는지 확인하세요.\n"
            prompt += "서버를 종료했으며 이 릴리스를 적용할까요?"
            self.status.set("릴리스 확인 완료")
            if operations.status(folder.parent)=="실행 중":
                messagebox.showinfo("서버 실행 중","서버를 중지한 뒤 적용하세요.");return
            if messagebox.askyesno("설치 확인", prompt):
                def apply():
                    fresh = installed(inventory(folder), project)
                    if fresh != old:
                        raise ValueError("설치 상태가 변경되었습니다. 다시 확인하세요.")
                    return commit(folder, v, old)
                def done(name):
                    messagebox.showinfo("적용 완료", name + "\n서버를 다시 시작하면 적용됩니다.")
                    self.show_local()
                self.run("다운로드 및 파일 검증 중…", apply, done)
        self.run("호환 릴리스와 설치 상태 확인 중…", inspect, confirm)


def main():
    root = tk.Tk()
    try:
        diag.start_logging()
    except OSError as exc:
        messagebox.showwarning("진단 로그", f"로그를 기록할 수 없습니다. {exc}")
    Desk(root)
    root.mainloop()


if __name__ == "__main__":
    main()
