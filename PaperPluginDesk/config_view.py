import json
import config_edit
import os
import re
import subprocess
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk, filedialog, messagebox
from urllib.parse import urlencode

EXT = {".yml", ".yaml", ".properties", ".toml", ".json", ".conf", ".ini", ".cfg", ".txt"}
def fields(path, data=None):
    if data is None:
        with path.open("rb") as f:
            data = f.read(2_000_001)
    if len(data)>2_000_000:
        raise ValueError("미리보기는 2MB 이하 파일을 지원합니다. 원본 열기를 이용하세요.")
    text=data.decode("utf-8-sig","replace")
    def row(key,value,comment):
        sensitive=re.search("password|secret|token|credential|rcon.password|api[-_]?key",key,re.I)
        value="••••" if sensitive else str(value)[:200]
        return key,value,comment or "-",comment
    if path.suffix.lower()==".json":
        def walk(obj, prefix=""):
            if isinstance(obj,dict):
                for k,v in obj.items():
                    yield from walk(v, (prefix+"." if prefix else "")+k)
            else:
                yield row(prefix, f"목록 {len(obj)}개" if isinstance(obj,list) else obj,"")
        return list(walk(json.loads(text)))
    result=[]; comments=[]; parents=[]
    for line in text.splitlines():
        t=line.strip()
        if t.startswith(("#",";","!")):
            comments.append(t[1:].strip());continue
        match=re.match(r"^(\s*)([\w.\-]+)\s*[:=]\s*(.*)$",line)
        if not match:
            comments=[];continue
        indent,key,value=match.groups()
        while parents and parents[-1][0]>=len(indent):
            parents.pop()
        note=" ".join(comments);comments=[]
        value, inline, _ = config_edit.split_comment(path,value)
        note=" ".join(filter(None,(note,inline)))
        result.append(row(".".join([k for _,k in parents]+[key]),value,note))
        if not value: parents.append((len(indent),key))
    return result


def config_paths(root, plugin, manual):
    if manual:
        candidates=[Path(v) for v in manual]
    elif plugin is None:
        candidates=[root/x for x in ("server.properties","bukkit.yml","spigot.yml","commands.yml","permissions.yml","config")]
    else:
        candidates=[p for p in (root/"plugins").iterdir() if p.is_dir() and p.name.casefold()==plugin.casefold()]
    results=[]
    for p in candidates:
        if p.is_dir():
            for parent,dirs,files in os.walk(p):
                dirs[:]=[d for d in dirs if not d.startswith(".") and d.lower() not in ("logs","backups","cache") and len((Path(parent)/d).relative_to(p).parts)<=3]
                results.extend(Path(parent)/name for name in sorted(files) if Path(name).suffix.lower() in EXT)
                if len(results)>=500:break
        elif p.exists() or manual:
            results.append(p)
    return list(dict.fromkeys(results))[:500]


def panel(desk, root, row=None):
    from paperdesk import jar_field
    internal=jar_field(row["path"],"name") if row else None
    owner=(row["version"].get("project_id") or internal or row["title"]) if row else "@server"
    if owner=="—" and row:owner=row["title"] if row["title"]!="이름 미확인" else row["path"].name
    links=desk.prefs.setdefault("config_paths",{}).setdefault(os.path.normcase(str(root.resolve())),{})
    win=tk.Toplevel(desk.win); win.title((row["title"] if row else "서버")+" 설정")
    win.geometry("890x580")
    paths=[];entries=[]
    descriptions=desk.prefs.setdefault("descriptions",{}).setdefault(os.path.normcase(str(root.resolve())),{}).setdefault(owner,{})
    snapshot=b""
    def hints(p):
        return descriptions.setdefault(os.path.normcase(str(p.resolve())),{})

    pick=ttk.Combobox(win,state="readonly");pick.pack(fill="x",padx=10,pady=8)
    bar=ttk.Frame(win);bar.pack(fill="x",padx=8)
    view=ttk.Treeview(win,columns=("key","val","hint"),show="headings",selectmode="browse")
    for col,title,width in [("key","원본 키",280),("val","현재 값",130),("hint","설정 파일 주석",320)]:
        view.heading(col,text=title);view.column(col,width=width)
    scroll=ttk.Scrollbar(win,orient="vertical",command=view.yview)
    view.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y")
    view.pack(fill="both",expand=True,padx=10,pady=8)
    note=tk.StringVar(win);ttk.Label(win,textvariable=note,wraplength=820).pack(anchor="w",padx=10)
    def selected():
        i=pick.current()
        return paths[i] if 0<=i<len(paths) else None
    def show(*_):
        nonlocal snapshot
        entries.clear();view.delete(*view.get_children())
        p=selected()
        if not p or not p.is_file():
            note.set("설정 파일이 없거나 이동했습니다. 파일 또는 폴더를 직접 지정하세요.");return
        try:
            with p.open("rb") as f:snapshot=f.read(2_000_001)
            entries.extend(fields(p,snapshot))
        except (OSError,ValueError) as e:note.set(str(e));return
        for i,r in enumerate(entries):view.insert("","end",iid=str(i),values=(r[0],r[1],r[2]))
        note.set("항목을 더블클릭하면 값과 한글 설명을 수정할 수 있습니다." if entries else "미리볼 항목이 없습니다. 원본 파일을 열어 확인하세요.")
    def refresh(want=None):
        paths[:]=config_paths(root,internal,links.get(owner,[]))
        pick.configure(values=[str(p) for p in paths])
        if paths:pick.current(paths.index(want) if want in paths else 0)
        else:pick.set("")
        show()
    def assign(folder=False,replace=False):
        value=(filedialog.askdirectory if folder else filedialog.askopenfilename)(parent=win)
        if value:
            current=[] if replace else list(links.get(owner, [str(p) for p in paths] if not row else []))
            links[owner]=list(dict.fromkeys(current+[value]));desk.persist();refresh(Path(value))
    def open_file():
        p=selected()
        if p and p.is_file():subprocess.Popen([str(Path(os.environ["SystemRoot"])/"System32/notepad.exe"),str(p)])
    def directory():
        p=selected()
        dest=p.parent if p else next((Path(x) for x in links.get(owner,[]) if Path(x).is_dir()),root if row is None else root/"plugins")
        if dest.is_dir():os.startfile(dest)
    def reset():
        links.pop(owner,None);desk.persist();refresh()
    for label,fn in [("원본 열기",open_file),("폴더 열기",directory),("파일 추가",assign),("폴더 지정",lambda:assign(True,True)),("파일 다시 지정",lambda:assign(False,True)),("자동 탐색",reset)]:
        ttk.Button(bar,text=label,command=fn).pack(side="left",padx=2)
    def edit(whole=False):
        p=selected()
        ids=view.selection()
        if not p or not p.is_file() or (not whole and not ids):
            note.set("파일과 수정할 항목을 선택하세요.");return
        try:
            if len(snapshot)>2_000_000:raise ValueError("2MB 이하 파일만 편집할 수 있습니다.")
            text=config_edit.decode(snapshot)
            idx=int(ids[0]) if ids else 0
            span=None if whole else config_edit.span_for(p,text,idx)
        except (ValueError,IndexError) as e:
            messagebox.showerror("편집",str(e),parent=win);return
        dialog=tk.Toplevel(win);dialog.title(p.name+" · "+("파일 편집" if whole else entries[idx][0]))
        dialog.transient(win);dialog.grab_set()
        value=None
        if whole:
            value=tk.Text(dialog,width=88,height=22,undo=True,wrap="none")
            value.insert("1.0",text.replace("\r\n","\n"));value.pack(fill="both",expand=True,padx=10,pady=6)
        else:
            key=entries[idx][0]
            if span:
                ttk.Label(dialog,text="설정값 · 따옴표 등 파일의 표기 형식을 유지하세요").pack(anchor="w",padx=10)
                value=ttk.Entry(dialog,width=66,show="*" if entries[idx][1]=="••••" else "")
                value.insert(0,text[span[0]:span[1]]);value.pack(fill="x",padx=10,pady=5)
            else:ttk.Label(dialog,text="여러 줄 또는 묶음 값은 ‘파일 전체 편집’에서 수정하세요.").pack(padx=10,pady=6)
            ttk.Label(dialog,text="내 설명 · 원본 주석과 별도로 저장").pack(anchor="w",padx=10)
            hint=ttk.Entry(dialog,width=66);initial=hints(p).get(key,"")
            hint.insert(0,initial);hint.pack(fill="x",padx=10,pady=5)
        def apply():
            updated=text
            if whole:
                raw=value.get("1.0","end-1c")
                if raw!=text.replace("\r\n","\n"):
                    updated=raw.replace("\n","\r\n") if "\r\n" in text else raw
            elif span:
                new=value.get()
                if p.suffix.lower()==".json":
                    try:json.loads(new)
                    except ValueError as exc:
                        messagebox.showerror("JSON 값",str(exc),parent=dialog);return
                updated=text[:span[0]]+new+text[span[1]:]
            try:
                if updated!=text:config_edit.save(p,snapshot,updated)
                if not whole and hint.get().strip()!=initial:
                    if hint.get().strip():hints(p)[key]=hint.get().strip()
                    else:hints(p).pop(key,None)
                    desk.persist()
            except (OSError,ValueError) as exc:
                messagebox.showerror("저장 실패",str(exc),parent=dialog);return
            dialog.destroy();show()
            if not whole and view.exists(str(idx)):view.selection_set(str(idx))
            note.set("저장했습니다.")
        ttk.Button(dialog,text="저장",command=apply).pack(side="right",padx=8,pady=8)
        ttk.Button(dialog,text="취소",command=dialog.destroy).pack(side="right")
    editbar=ttk.Frame(win);editbar.pack(fill="x",padx=8)
    ttk.Button(editbar,text="값 · 내 설명 수정",command=edit).pack(side="left")
    ttk.Button(editbar,text="파일 전체 편집",command=lambda:edit(True)).pack(side="left")
    view.bind("<Double-1>",lambda e:edit() if view.identify_row(e.y) else None)
    view.bind("<Return>",lambda _:edit())
    def comment():
        sel=view.selection()
        return entries[int(sel[0])][3] if sel else ""
    def translate():
        c=comment()
        if c and messagebox.askyesno("주석 번역","선택한 주석만 Google 번역으로 보낼까요?\n\n"+c,parent=win):
            webbrowser.open("https://translate.google.com/?"+urlencode({"sl":"auto","tl":"ko","text":c,"op":"translate"}))
    ttk.Button(win,text="선택한 주석 한국어로 번역…",command=translate).pack(anchor="w",padx=10,pady=8)
    pick.bind("<<ComboboxSelected>>",show)
    view.bind("<<TreeviewSelect>>",lambda _:note.set("  ·  ".join(filter(None,(comment(),hints(selected()).get(entries[int(view.selection()[0])][0],"")))) or "-") if view.selection() and selected() else None)
    refresh()
