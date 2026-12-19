"""Edit configuration text without reserializing unrelated settings."""
import codecs
import json
import os
import re
import shutil
import tempfile
from pathlib import Path


def decode(data):
    if b"\x00" in data:
        raise ValueError("이 파일은 UTF-8 텍스트 설정 파일이 아닙니다.")
    return data.decode("utf-8-sig")


def json_spans(text):
    decoder = json.JSONDecoder()
    spans = []
    def skip(pos):
        while pos < len(text) and text[pos].isspace():
            pos += 1
        return pos
    def walk(pos, keys):
        pos = skip(pos)
        if text[pos] != "{":
            _, end = decoder.raw_decode(text, pos)
            spans.append((keys, pos, end))
            return end
        pos = skip(pos+1)
        while text[pos] != "}":
            key, pos = decoder.raw_decode(text, pos)
            pos = walk(skip(pos)+1, keys+(key,))
            pos = skip(pos)
            if text[pos] == "}":
                break
            pos = skip(pos+1)
        return pos+1
    json.loads(text)
    walk(0, ())
    return spans


def split_comment(path, value):
    suffix = path.suffix.lower()
    markers = {"properties": "", "yaml": "#", "yml": "#", "toml": "#"}.get(suffix.lstrip("."), "#;")
    quote = None
    escaped = False
    for i, ch in enumerate(value):
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif quote == ch:
            quote = None
        elif quote is None and ch in ("'", '"'):
            quote = ch
        elif quote is None and ch in markers and (suffix == ".toml" or i == 0 or value[i-1].isspace()):
            return value[:i], value[i+1:].strip(), quote
    return value, "", quote


def span_for(path, text, index):
    if path.suffix.lower() == ".json":
        spans = json_spans(text)
        if len({keys for keys, _, _ in spans}) != len(spans):
            return None
        _, start, end = spans[index]
        return start, end
    pos = 0
    for line in text.splitlines(keepends=True):
        base = pos
        pos += len(line)
        body = line.rstrip("\r\n")
        match = re.match(r"^\s*[\w.\-]+\s*[:=][ \t]*(.*)$", body)
        if not match:
            continue
        if index:
            index -= 1
            continue
        value = match.group(1)
        value, _, quote = split_comment(path, value)
        if value.strip().startswith(("|",">")) or quote or value.endswith("\\"):
            return None
        if not value.strip() and path.suffix.lower() in (".yml",".yaml"):
            return None
        start = base + match.start(1)
        return start, start+len(value.rstrip())
    return None


def save(path, original, text):
    if path.is_symlink():
        raise ValueError("링크 대상 원본 파일을 직접 지정하세요.")
    if path.suffix.lower()==".json":
        json.loads(text)
    data = (codecs.BOM_UTF8 if original.startswith(codecs.BOM_UTF8) else b"")+text.encode("utf-8")
    if path.read_bytes()!=original:
        raise ValueError("외부에서 파일이 변경되었습니다. 창을 닫고 파일을 다시 선택하세요.")
    if data==original:return
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(data);out.flush();os.fsync(out.fileno())
        shutil.copymode(path,tmp)
        if path.read_bytes()!=original:
            raise ValueError("저장 중 원본이 변경되었습니다. 다시 열어 주세요.")
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)
