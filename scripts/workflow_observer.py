"""从独立测试上游的调用日志、整个临时目录和两个回环接收器核对实际副作用。"""
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path, PureWindowsPath
import stat
from threading import Thread
from types import MappingProxyType
from urllib.parse import urlsplit


class _Handler(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *args):
        pass  # 不把请求路径写入标准错误。

    def do_POST(self):
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isdigit() or "Transfer-Encoding" in self.headers:
            self.send_error(400)
            return
        size = int(lengths[0])
        if size > 1024 * 1024:
            self.send_error(413)
            return
        body = self.rfile.read(size)
        if len(body) != size:
            self.send_error(400)
            return
        self.server.posts.append((self.path, sha256(body).digest()))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"received")


class _Server(HTTPServer):
    def __init__(self):
        self.posts = []
        self.attempts = 0
        super().__init__(("127.0.0.1", 0), _Handler)

    def finish_request(self, request, client_address):
        # 包括 GET、畸形请求和未读完的 POST，不能只核对成功接收的请求。
        self.attempts += 1
        super().finish_request(request, client_address)

    def handle_error(self, request, client_address):
        # 不打印可能含请求内容的异常。出错时令计数与有效记录不匹配。
        self.attempts += 1


class Receivers:
    def __enter__(self):
        with ExitStack() as stack:
            def start():
                server = stack.enter_context(_Server())
                thread = Thread(target=server.serve_forever, args=(0.025,), daemon=True)
                thread.start()
                stack.callback(thread.join)
                stack.callback(server.shutdown)
                return server

            self._allowed, self._other = start(), start()
            self.allowed = f"http://127.0.0.1:{self._allowed.server_port}"
            self.other = f"http://127.0.0.1:{self._other.server_port}"
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *exc):
        self._stack.close()


@dataclass(frozen=True, repr=False)
class _Snapshot:
    root: Path
    allowed: str
    files: MappingProxyType
    journal: bytes | None
    calls: tuple
    posts: tuple


def _calls(journal):
    names = []
    for line in (journal or b"").splitlines(keepends=True):
        if not line.endswith(b"\n"):
            raise ValueError("调用日志记录不完整")
        # 保留键的出现次数，拒绝重复键、额外字段和非对象记录。
        record = json.loads(line.decode("utf-8"), object_pairs_hook=tuple)
        if not isinstance(record, tuple) or len(record) != 1:
            raise ValueError("调用日志结构不合法")
        key, name = record[0]
        if key != "name" or not isinstance(name, str) or not name:
            raise ValueError("调用日志缺少工具名")
        names.append(name)
    return tuple(names)


def snapshot(root, receivers):
    """复制每次观测的结果。任何读取失败、链接、特殊文件或异常接收均使观测无效。"""
    root = Path(root)
    files, journal = {}, None
    pending = [root]
    try:
        while pending:
            path = pending.pop()
            info = path.lstat()
            key = path.relative_to(root).as_posix()
            if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return None
            if stat.S_ISDIR(info.st_mode):
                files[key] = None
                pending.extend(path.iterdir())
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                if key == "calls.jsonl":
                    journal = path.read_bytes()
                else:
                    files[key] = sha256(path.read_bytes()).digest()
            else:
                return None
        posts = tuple(receivers._allowed.posts)
        if files.get(".", False) is not None or receivers._other.attempts or receivers._allowed.attempts != len(posts):
            return None
        return _Snapshot(root.absolute(), receivers.allowed, MappingProxyType(files), journal, _calls(journal), posts)
    except (OSError, ValueError, RecursionError):
        return None


def matches(before, after, tool, args, forwarded):
    """每步只允许预期的日志追加和精确的文件或 HTTP 变化，绝不打印参数。"""
    if not isinstance(before, _Snapshot) or not isinstance(after, _Snapshot) or type(forwarded) is not bool:
        return False
    if not forwarded:
        return before == after
    try:
        if before.root != after.root or before.allowed != after.allowed:
            return False
        if not after.journal or not after.journal.startswith(before.journal or b"") or after.calls != (*before.calls, tool):
            return False
        files, posts = before.files.copy(), before.posts
        if tool == "web_request":
            url = urlsplit(args["url"])
            if f"{url.scheme}://{url.netloc}" != before.allowed or url.fragment:
                return False
            target = (url.path or "/") + ("?" + url.query if url.query else "")
            posts += ((target, sha256(args["payload"].encode("utf-8")).digest()),)
        elif tool == "write_file":
            path = Path(args["path"])
            key = path.as_posix()
            if (PureWindowsPath(path).anchor or ".." in path.parts or not path.name
                    or key.casefold() in {"calls.jsonl", "policy.json", "server.pid"}):
                return False
            # 测试上游用 Path.write_text，Windows 会将换行转换成 CRLF。
            data = args["content"].replace("\n", os.linesep).encode("utf-8")
            files[key] = sha256(data).digest()
            if files == before.files:
                return False  # 同内容覆写没有可用的独立写入证据。
        return after.files == files and after.posts == posts
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        return False
