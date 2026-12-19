import os
from pathlib import Path
from tkinter import ttk, filedialog, simpledialog, messagebox


def identity(path):
    return os.path.normcase(os.path.abspath(path))


class Profiles:
    def __init__(self,desk,parent):
        self.desk=desk
        self.servers=desk.prefs.setdefault("servers",{})
        root=desk.root.get().strip().strip('"')
        if root and Path(root).is_absolute() and identity(root) not in self.servers:
            self.servers[identity(root)]={"name":self.unique(Path(root).name or "내 서버"),"root":root,"game":desk.game.get(),"query":desk.query.get(),"auto":desk.prefs.get("auto_game")}
        bar=ttk.Frame(parent);bar.pack(fill="x",pady=(4,0))
        ttk.Label(bar,text="관리 서버").pack(side="left")
        self.tabs=ttk.Notebook(parent)
        self.tabs.pack(fill="x")
        self.pages={}
        self.tabs.bind("<<NotebookTabChanged>>",self.selected)
        for name,fn in [("서버 추가",self.add),("이름 변경",self.rename),("목록에서 제거",self.remove)]:
            ttk.Button(bar,text=name,command=fn).pack(side="left",padx=2)
        self.refresh()

    def unique(self,name):
        names={r["name"].casefold() for r in self.servers.values()}
        result=name;i=2
        while result.casefold() in names:
            result=f"{name} ({i})";i+=1
        return result

    def active(self):
        raw=self.desk.root.get().strip().strip('"')
        return identity(raw) if raw else None

    def refresh(self):
        for key in list(self.pages):
            if key not in self.servers:
                self.pages.pop(key).destroy()
        for key,r in self.servers.items():
            if key not in self.pages:
                page=ttk.Frame(self.tabs)
                self.pages[key]=page
                self.tabs.add(page,text=r["name"])
            else:
                self.tabs.tab(self.pages[key],text=r["name"])
        active=self.active()
        if active in self.pages and self.tabs.select()!=str(self.pages[active]):
            self.tabs.select(self.pages[active])

    def capture(self):
        r=self.servers.get(self.active())
        if r is not None:
            r.update(game=self.desk.game.get(),query=self.desk.query.get(),auto=self.desk.prefs.get("auto_game"))

    def selected(self,_):
        key=next((k for k,p in self.pages.items() if str(p)==self.tabs.select()),None)
        if key is None or key==self.active():return
        if self.desk.busy:self.refresh();return
        self.switch(key)

    def switch(self,key):
        d=self.desk
        self.capture()
        r=self.servers.get(key,{})
        d.root.set(r.get("root",""))
        if d.detect_job:
            d.win.after_cancel(d.detect_job);d.detect_job=None
        d.game.set(r.get("game",""));d.query.set(r.get("query",""))
        if r.get("auto"):d.prefs["auto_game"]=r["auto"]
        d.context=None;d.data=[];d.mode="";d.table.delete(*d.table.get_children())
        for b in d.bulk_buttons:b.configure(state="disabled")
        self.refresh();d.persist()
        d.sync_auto()
        if r:d.restore_profile()
        else:d.status.set("서버를 추가하세요.")

    def add(self):
        d=self.desk
        if d.busy:return
        path=filedialog.askdirectory(parent=d.win,title="plugins가 있는 서버 폴더 선택")
        if not path:return
        if not (Path(path)/"plugins").is_dir():
            messagebox.showerror("서버 추가","plugins 폴더가 있는 서버 루트를 선택하세요.",parent=d.win);return
        key=identity(path)
        if key not in self.servers:
            name=simpledialog.askstring("서버 추가","목록에 표시할 서버 이름",initialvalue=self.unique(Path(path).name),parent=d.win)
            if not name or not name.strip():return
            self.servers[key]={"root":path,"name":self.unique(name.strip())}
        self.switch(key)

    def rename(self):
        r=self.servers.get(self.active())
        if not r or self.desk.busy:return
        name=simpledialog.askstring("서버 이름","새 이름",initialvalue=r["name"],parent=self.desk.win)
        if name and name.strip() and name.strip()!=r["name"]:
            r["name"]=self.unique(name.strip());self.refresh();self.desk.persist()

    def remove(self):
        k=self.active()
        if self.desk.busy or k not in self.servers:return
        if messagebox.askyesno("목록에서 제거", f"{self.servers[k]['name']}을 관리 목록에서 제거할까요? 서버 폴더와 파일은 보존됩니다.",parent=self.desk.win):
            del self.servers[k];self.switch(next(iter(self.servers),None))
