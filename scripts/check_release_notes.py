"""校验并提取指定发行版本的说明，成功时打印正文文件的 SHA-256。"""
import argparse
from datetime import date
from hashlib import sha256
from pathlib import Path
import re
import sys


def release_notes(changelog, version):
    """只接受仓库约定的二级日期标题，正文截止到下一节或文末的链接定义。"""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version):
        raise ValueError("发行版本格式无效")
    lines = changelog.splitlines()
    label = re.escape(f"[{version}]")
    indices = [i for i, line in enumerate(lines) if re.match(rf"^ {{0,3}}##[ \t]+{label}", line)]
    if len(indices) != 1:
        raise ValueError(f"CHANGELOG.md 必须有且仅有一个 ## [{version}] 小节")
    start = indices[0]
    title = re.fullmatch(rf"## {label} - ([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})\s*", lines[start])
    if not title:
        raise ValueError(f"请将标题改为 ## [{version}] - YYYY-MM-DD，填写真实发行日期")
    date.fromisoformat(title[1])

    body = []
    for line in lines[start + 1:]:
        if re.match(r"^ {0,3}(?:##?(?:[ \t]|$)|\[(?:Unreleased|[0-9][^\]]*)\]:)", line):
            break
        body.append(line)
    notes = "\n".join(body).strip()
    visible = re.sub(r"<!--.*?-->", "", notes, flags=re.S)
    if not re.sub(r"(?m)^ {0,3}#{3,6}[ \t].*$", "", visible).strip():
        raise ValueError("发行说明缺少正文")
    if re.search(r"待发布|尚未发布", re.sub(r"[\s*_`~]", "", notes)):
        raise ValueError("发行说明仍有草稿标记，请更新正文后再发布")
    return notes + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("--output", type=Path, help="新建说明文件；省略时只校验")
    args = parser.parse_args(argv)
    try:
        notes = release_notes(Path("CHANGELOG.md").read_text(encoding="utf-8-sig"), args.version).encode("utf-8")
        if args.output:
            with args.output.open("xb") as stream:
                stream.write(notes)
    except (ValueError, OSError) as exc:
        print(f"发行说明检查失败：{exc}", file=sys.stderr)
        return 1
    print(sha256(notes).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
