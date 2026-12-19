import hashlib
import json
import os
import re
import shutil
import socket
import struct
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox,ttk

def endpoint(root):
    props={}
    for line in (root/"server.properties").read_text(encoding="utf-8-sig",errors="replace").splitlines():
        if "=" in line and not line.lstrip().startswith(("#","!")):
            k,v=line.split("=",1);props[k.strip()]=v.strip()
    host=props.get("server-ip") or "127.0.0.1"
    return ("127.0.0.1" if host=="0.0.0.0" else "::1" if host=="::" else host),int(props.get("server-port","25565"))


def varint(n):
    out=bytearray()
    while n>=128:
        out.append(n&127|128);n>>=7
    out.append(n);return bytes(out)


def readvar(stream):
    n=0
    for i in range(5):
        b=stream.read(1)
        if not b:raise ValueError("응답 없음")
        n|=(b[0]&127)<<(7*i)
        if b[0]<128:return n
    raise ValueError("응답 길이 오류")


def status(root, timeout=1.2, trace=False):
    try:
        host,port=endpoint(root)
        if trace:
            import diagnostics
            diagnostics.LOG.info("probe game_port=%s timeout=%s", port, timeout)
        with socket.create_connection((host,port),timeout=timeout) as sock:
            hostbytes=host.encode()
            body=b"\x00"+varint(767)+varint(len(hostbytes))+hostbytes+struct.pack(">H",port)+b"\x01"
            sock.sendall(varint(len(body))+body+b"\x01\x00")
            with sock.makefile("rb") as f:
                if not 1<=readvar(f)<=1048576 or readvar(f)!=0:raise ValueError()
                length=readvar(f)
                if length>1048576:raise ValueError()
                res=json.loads(f.read(length))
                if isinstance(res,dict) and "version" in res:return "실행 중"
    except ConnectionRefusedError:return "포트 닫힘"
    except (OSError,ValueError,OverflowError,struct.error) as exc:
        if trace:
            import diagnostics
            diagnostics.LOG.warning("status probe timeout=%s error=%s", timeout, diagnostics.error_code(exc))
    return "확인 불가"


def baseline(root):
    path=root/"logs/latest.log"
    try:
        with path.open("rb") as f:
            stat=os.fstat(f.fileno())
            return [stat.st_ino,stat.st_size,hashlib.sha256(f.read(min(256,stat.st_size))).hexdigest()]
    except OSError:return [0,0,""]


def loading(root,r):
    log=root/"logs/latest.log"
    try:
        with log.open("rb") as f:
            st=os.fstat(f.fileno())
            if st.st_mtime<r["time"]:return "재시작 기록 대기",[]
            ino,size,head=r["baseline"]
            same=ino==st.st_ino and st.st_size>=size and hashlib.sha256(f.read(min(size,256))).hexdigest()==head
            f.seek(size if same else 0)
            data=f.read(8_000_000).decode("utf-8","replace")
    except OSError:return "로그 대기",[]
    plugin=r["plugin"]
    if not plugin or plugin=="—":return "플러그인 이름 미확인",[]
    pattern=re.compile(r"(?<![\w-])"+re.escape(plugin)+r"(?![\w-])",re.I)
    lines=data.splitlines()
    hits=[line for line in lines if pattern.search(line)]
    errors=[l for l in hits if re.search(r"/ERROR\]|Could not (?:load|enable)|Error occurred while enabling|Failed to (?:load|enable)",l,re.I)]
    if errors:return "오류 기록",errors[:30]
    if any("Disabling "+plugin in l for l in hits):return "비활성화 기록",hits[-10:]
    if any(("Enabling "+plugin).lower() in l.lower() for l in hits):
        return ("활성화 기록 · 서버 시작 완료" if any('Done (' in l for l in lines) else "활성화 시작 기록"),hits[-10:]
    return "로딩 기록 미확인",hits[-10:]


def write_record(path,record):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(record,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:Path(tmp).unlink(missing_ok=True)


def record_update(root,old,target,backup,version,file,plugin):
    path=backup.with_suffix(".history.json")
    record=dict(time=time.time(),old=old["path"].name,new=target.name,backup=backup.name,
                before=old["version"].get("version_number","?"),after=version["version_number"],
                old_hash=old["hash"],new_hash=file["hashes"]["sha512"],plugin=plugin,
                baseline=baseline(root),state="교체 준비")
    write_record(path,record)
    return path,record


def restore(root,record_path,r):
    from paperdesk import digest,move_new,release_filename
    if r["state"]=="복원됨":raise ValueError("이미 복원한 기록입니다.")
    directory=root/"plugins"; backups=root/"paperdesk-backups"
    original,current,backup=[Path(base)/release_filename({"filename":r[key]}) for base,key in
                             [(directory,"old"),(directory,"new"),(backups,"backup")]]
    if any(p.is_symlink() for p in (original,current,backup)):raise ValueError("링크 파일은 복원할 수 없습니다.")
    if not current.is_file() or digest(current)!=r["new_hash"]:raise ValueError("현재 JAR가 이 업데이트 결과와 다릅니다.")
    if digest(backup)!=r["old_hash"]:raise ValueError("백업 해시가 일치하지 않습니다.")
    if original!=current and original.exists():raise ValueError("이전 이름의 파일이 이미 있습니다.")
    fd,tmp=tempfile.mkstemp(dir=directory,suffix=".tmp");os.close(fd);tmp=Path(tmp)
    try:
        shutil.copy2(backup,tmp)
        if digest(tmp)!=r["old_hash"] or digest(current)!=r["new_hash"]:raise ValueError("복원 중 파일이 변경되었습니다.")
        if original==current:os.replace(tmp,current)
        else:
            move_new(tmp,original)
            try:current.unlink()
            except OSError:
                original.unlink();raise
        r["state"]="복원됨";write_record(record_path,r)
    finally:tmp.unlink(missing_ok=True)


def history(desk,root):
    w=tk.Toplevel(desk.win);w.title("업데이트 기록 · 서버 로딩 결과");w.geometry("930x490")
    table=ttk.Treeview(w,columns=("when","name","before","after","state","loading"),show="headings")
    for c,title,width in zip(table["columns"],("업데이트 시각","플러그인","이전","적용","파일 상태","서버 로그"),(150,180,80,80,100,220)):
        table.heading(c,text=title);table.column(c,width=width)
    table.pack(fill="both",expand=True)
    records=[]
    def refresh():
        selected=table.selection()
        records.clear();table.delete(*table.get_children())
        for p in (root/"paperdesk-backups").glob("*.history.json"):
            try:
                r=json.loads(p.read_text(encoding="utf-8"))
                state,lines=loading(root,r) if r["state"]=="교체 완료" else ("—",[])
                records.append((p,r,state,lines))
            except (OSError,KeyError,ValueError):continue
        records.sort(key=lambda x:x[1]["time"],reverse=True)
        for i,(_,r,s,_) in enumerate(records):
            table.insert("","end",iid=str(i),values=(time.strftime("%Y-%m-%d %H:%M",time.localtime(r["time"])),r["plugin"],r["before"],r["after"],r["state"],s))
        if selected and table.exists(selected[0]):table.selection_set(selected[0])
    def action(revert):
        if not table.selection():return
        path,r,state,lines=records[int(table.selection()[0])]
        if not revert:
            messagebox.showinfo("관련 로그", "\n".join(lines) or state,parent=w);return
        if desk.busy:return
        if status(root)=="실행 중":messagebox.showinfo("서버 실행 중","서버 중지 후 복원하세요.",parent=w);return
        if messagebox.askyesno("이전 JAR 복원",f"{r['after']} → {r['before']}\n서버를 중지했으며 이전 JAR를 복원할까요? 설정 및 월드는 별도로 관리됩니다.",parent=w):
            def done(_):
                if w.winfo_exists():refresh()
                desk.show_local()
            desk.run("이전 JAR 복원 중…",lambda:restore(root,path,r),done)
    bar=ttk.Frame(w);bar.pack(fill="x")
    for title,fn in [("로그 다시 확인",refresh),("관련 로그 보기",lambda:action(False)),("이전 JAR 복원",lambda:action(True))]:
        ttk.Button(bar,text=title,command=fn).pack(side="left")
    refresh()
    def auto():
        refresh();w.after(15000,auto)
    w.after(15000,auto)


def monitor(desk,label):
    def tick():
        root=Path(desk.root.get())
        if not root.is_absolute() or not (root/"server.properties").is_file():
            label.set("관리 프로그램 실행 중 · 서버 미선택");desk.win.after(5000,tick);return
        def check():
            result=status(root)
            desk.progress.put(lambda:label.set("관리 프로그램 실행 중 · Paper 서버 "+result) if Path(desk.root.get())==root else None)
        threading.Thread(target=check,daemon=True).start()
        desk.win.after(10000,tick)
    tick()
