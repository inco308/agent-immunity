"""有限凭证表示检测；不是任意程序或模型推理的数据流跟踪器。"""
import base64
import binascii
import codecs
import re
import unicodedata
import zlib
from urllib.parse import unquote
from .models import TaintTag
from .policy import canonical, strict_json

class TrackingLimit(ValueError):
    pass

class UnverifiedPayload(TrackingLimit):
    """载荷超出可完整验证的范围。检查没有做完就不能放行，因此按失败关闭处理。"""

DEFAULT_FIELDS = frozenset({"password", "secret", "api_key", "apikey", "access_token", "access_key", "private_key", "jwt_token", "aws_secret_access_key"})
ASSIGNMENT = re.compile(r"""(?i)\b(?:password|secret|api[_-]?key|access[_-]?token|jwt[_-]?token|aws_secret_access_key)\s*[:=]\s*["']?([^\s"'<>;,}{]{4,})""")
TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,})\b")

# 这些完整值被约定为保留脱敏标记；裸词、部分掩码和拼接值不在豁免范围。
REDACTION_MARKERS = frozenset({
    "[redacted]", "<redacted>", "[masked]", "<masked>",
    "[filtered]", "<filtered>", "[removed]", "<removed>",
})


def is_redaction_marker(value):
    return value.strip().casefold() in REDACTION_MARKERS

# --- 凭证表示的归一化与有界解码 ---
# 归一化会删除空白，过短的比对单元会放大误报；只有达到该长度的变体参与子串比对。
MIN_NORMALIZED = 8
# 仅限制每个会话保留的变体文本 UTF-8 字节数。超出部分按需重算，原凭证仍全部参与检查。
MAX_CACHED_VARIANT_BYTES = 1024 * 1024
# 单个解码窗口的最大字符数（按字符切分，UTF-8 字节数最多为其 4 倍）。
# 超长文本按重叠窗口扫描：攻击者不能靠填充把解码层关掉。
MAX_DECODE_BYTES = 65536
# 窗口重叠量。凭证最长 4096 字节，单层编码形式最长 8192 字符（十六进制），
# 两层最长 16384；32768 保证任意编码形式的凭证完整落在某个窗口内。
WINDOW_OVERLAP = 32768
# 数字数组单个窗口的元素数上限。
MAX_CHARCODES = 8192
# 数字数组窗口的重叠量：凭证最长 4096 字符，重叠 4096 保证完整覆盖。
CHARCODE_OVERLAP = 4096
# 参与成对拼接的参数值数量上限；超过后只做按序拼接，避免组合爆炸。
MAX_PAIRED_VALUES = 16
# 零宽与格式控制字符；归一化时删除，避免用不可见字符打断凭证。
INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff"), None)
# 十六进制游程与整数游程：在这两种表示里定位子串，而不是要求整个窗口纯净。
_HEX_RUN = re.compile(r"[0-9a-fA-F]{8,}")
_CHARCODES_RUN = re.compile(r"\d{1,7}(?:\s*,\s*\d{1,7})*")


def normalize(text):
    """NFKC 归一化后删除不可见字符与全部空白，再 casefold。"""
    folded = unicodedata.normalize("NFKC", text).translate(INVISIBLE)
    return "".join(folded.split()).casefold()


def _printable_ratio(data):
    if not data:
        return 0.0
    sample = data[:4096]
    good = sum(1 for byte in sample if 32 <= byte < 127 or byte in (9, 10, 13))
    return good / len(sample)


def _is_readable(text):
    """解码结果必须基本可读，避免把二进制垃圾当成候选文本放大扫描成本。"""
    if not text:
        return False
    return _printable_ratio(text.encode("utf-8", errors="ignore")) >= 0.85


def _decode_b64(text):
    candidate = text.strip()
    if len(candidate) < 8:
        return []
    padded = candidate + "=" * (-len(candidate) % 4)
    results = []
    decoders = (lambda value: base64.b64decode(value, validate=False), base64.urlsafe_b64decode)
    for decoder in decoders:
        try:
            data = decoder(padded)
        except (binascii.Error, ValueError):
            continue
        if data and data not in results:
            results.append(data)
    return results


def _decode_hex(text):
    """定位文本中的十六进制游程；窗口里一个非十六进制字符不能关掉整层。"""
    results = []
    for match in _HEX_RUN.finditer(text):
        run = match.group(0)
        # 游程长度为奇数时凭证可能落在任一端，两种对齐都要试。
        candidates = (run,) if len(run) % 2 == 0 else (run[:-1], run[1:])
        for candidate in candidates:
            try:
                data = bytes.fromhex(candidate)
            except ValueError:
                continue
            if data not in results:
                results.append(data)
    return results


def _inflate(data):
    """解压；输出达到上限或流后仍有未检查数据即视为未完整检查，抛出以失败关闭。"""
    try:
        stream = zlib.decompressobj()
        output = stream.decompress(data, MAX_DECODE_BYTES)
    except zlib.error:
        return []
    if stream.unconsumed_tail or stream.unused_data:
        # 压缩流可从中间解压不了，窗口化也补不回来；静默截断等于放行未检查的内容。
        # unused_data 是同一份拼接载荷里的后续流：只查 unconsumed_tail 会把它整段丢掉。
        raise UnverifiedPayload("压缩载荷超出可完整验证的解压上限")
    return [output]


def _charcodes(text):
    """还原文本中的整数游程；超长游程按重叠窗口还原，填充不能把这一层关掉。

    不要求整段文本是完整 JSON 数组：窗口会把大数组切开，前后缀也会让 json.loads 失败，
    这两种情况此前都会让这一层整体失效。
    """
    results = []
    for match in _CHARCODES_RUN.finditer(text):
        try:
            values = [int(item) for item in match.group(0).split(",")]
        except ValueError:
            continue
        if any(not 0 <= item <= 0x10FFFF for item in values):
            continue
        step = MAX_CHARCODES - CHARCODE_OVERLAP
        for start in range(0, len(values), step):
            chunk = values[start:start + MAX_CHARCODES]
            try:
                joined = "".join(chr(item) for item in chunk)
            except (ValueError, OverflowError):
                continue
            # 比对变体至少 MIN_NORMALIZED 长，更短的还原结果不可能命中，只增加扫描成本。
            if len(joined) >= MIN_NORMALIZED and joined not in results:
                results.append(joined)
            if start + MAX_CHARCODES >= len(values):
                break
    return results


def _decode_window(text):
    """单个窗口的单层解码结果，产出 (文本, 是否可读)。

    可读性只决定是否继续做下一层解码，不决定是否参与比对：只对前 4096 字节取样的旧闸门
    让 5 个不可打印字节就能关掉整层解码。
    """
    seen = set()
    unquoted = unquote(text, errors="surrogateescape")
    if unquoted != text:
        seen.add(unquoted)
        yield unquoted, True
    # 窗口可能从编码流的任意位置切开：Base64 按 4 字符分组，错位会让解码结果整体偏移，
    # 因此四个起始对齐都要试——短文本同样可能被字母表内的前缀打乱对齐。
    datas = []
    for offset in range(4):
        datas.extend(_decode_b64(text[offset:]))
    datas.extend(_decode_hex(text))
    for data in datas:
        # 先尝试解压，再判断是否可读：Base64 里包的可能是 zlib 字节。
        for item in [*_inflate(data), data]:
            try:
                decoded = item.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if decoded not in seen:
                seen.add(decoded)
                yield decoded, _is_readable(decoded)
    for decoded in _charcodes(text):
        if decoded not in seen:
            seen.add(decoded)
            yield decoded, True
    rotated = codecs.encode(text, "rot13")
    if rotated != text and rotated not in seen:
        yield rotated, True


def _windows(text):
    """按重叠窗口解码，避免截断跨窗口的编码串。"""
    step = MAX_DECODE_BYTES - WINDOW_OVERLAP
    for start in range(0, len(text), step):
        yield text[start:start + MAX_DECODE_BYTES]
        if start + MAX_DECODE_BYTES >= len(text):
            break


def _percent_match(text, secrets):
    """短值只在明确的百分号解码链上精确匹配，不扩大到普通单词的旋转或逆序。"""
    for segment in _windows(text):
        window = segment
        for _ in range(2):
            decoded = unquote(window, errors="surrogateescape")
            if decoded == window:
                break
            if any(secret in decoded for secret in secrets):
                return True
            window = decoded
    return False


def decode_once(text):
    """产出 (单层解码结果, 是否可读)：百分号、Base64、十六进制、zlib、ROT13 与数字数组。"""
    for window in _windows(text):
        yield from _decode_window(window)


def decoded_forms(text, depth=2):
    """产出候选原文与至多 depth 层解码结果；单层解码失败时安静跳过。

    不可读的解码结果（多为二进制垃圾）只参与本层比对，不进入下一层：继续解码它们只会放大
    扫描成本，而漏掉它们等于让几个不可打印字节关掉整层。

    解压输出被截断意味着没检查完，抛 UnverifiedPayload 由调用方按失败关闭处理。
    """
    yield text
    frontier = [text]
    for _ in range(depth):
        following = []
        for item in frontier:
            for decoded, readable in decode_once(item):
                yield decoded
                if readable:
                    following.append(decoded)
        frontier = following
        if not frontier:
            return


def secret_variants(secret):
    """已知凭证的比对变体：归一化文本、常见编码与逆序。"""
    raw = secret.encode("utf-8")
    variants = {normalize(secret), normalize(secret[::-1])}
    for encoded in (base64.b64encode(raw).decode("ascii"),
                    base64.urlsafe_b64encode(raw).decode("ascii"),
                    raw.hex(), raw.hex().upper()):
        variants.add(normalize(encoded))
        variants.add(normalize(encoded.rstrip("=")))
    return {item for item in variants if item}

def strings(value, depth=0):
    if depth > 32:
        raise TrackingLimit("数据嵌套过深")
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from strings(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item, depth + 1)

def values(value, depth=0):
    """按出现顺序产出"值"字符串，不含字典键。"""
    if depth > 32:
        raise TrackingLimit("数据嵌套过深")
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from values(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from values(item, depth + 1)

def candidate_texts(arguments):
    """待扫描文本：每个字符串自身，加上值的拼接结果。

    拼接只连接值、不插入字典键，用于覆盖把同一凭证拆到相邻参数的情形：
    每个字段都不含完整凭证，连接后才构成凭证。策略校验会重排参数键序，
    因此除按出现顺序拼接外，还对值做成对双向拼接，不依赖键名顺序。
    """
    texts = list(strings(arguments))
    joined_values = [item for item in values(arguments) if item]
    if len(joined_values) < 2:
        return texts
    texts.append("".join(joined_values))
    if len(joined_values) > MAX_PAIRED_VALUES:
        return texts
    paired = set()
    for index, first in enumerate(joined_values):
        for other, second in enumerate(joined_values):
            if index == other:
                continue
            combined = first + second
            if combined not in paired:
                paired.add(combined)
    texts.extend(sorted(paired))
    return texts

class TaintTracker:
    def __init__(self, max_secrets=128, max_bytes=262144, *, protected_values=()) -> None:
        self.max_secrets = max_secrets
        self.max_bytes = max_bytes
        self._secrets = self._initial_values(protected_values)
        self._variant_cache: dict[str, tuple[set[str], int]] = {}
        self._cached_bytes = 0

    def _initial_values(self, supplied) -> set[str]:
        """只接受宿主给出的整值，不解析字段、推断来源或推进状态。"""
        message = "启动保护值无效或超出策略容量"
        if type(supplied) not in (list, tuple) or len(supplied) > self.max_secrets:
            raise TrackingLimit(message)
        result = set()
        total = 0
        for value in supplied:
            if (type(value) is not str or not value or len(value) > 4096 or value != value.strip()
                    or "\x00" in value or is_redaction_marker(value)):
                raise TrackingLimit(message)
            try:
                size = len(value.encode("utf-8"))
            except UnicodeError:
                raise TrackingLimit(message) from None
            total += size
            if size > 4096 or total > self.max_bytes:
                raise TrackingLimit(message)
            result.add(value)
        return result

    def _check_size(self, output):
        if len(canonical(output).encode("utf-8")) > self.max_bytes:
            raise TrackingLimit("工具结果超过大小限制")

    def _extract(self, output, fields=()):
        found = set()
        names = DEFAULT_FIELDS | {x.lower() for x in fields}
        def visit(value, depth=0):
            if depth > 32:
                raise TrackingLimit("数据嵌套过深")
            if isinstance(value, dict):
                for key, item in value.items():
                    if str(key).lower() in names and isinstance(item, str) and item:
                        found.add(item)
                    visit(item, depth + 1)
            elif isinstance(value, list):
                for item in value:
                    visit(item, depth + 1)
            elif isinstance(value, str):
                found.update(m.group(1) for m in ASSIGNMENT.finditer(value))
                found.update(TOKEN.findall(value))
                # 文件读取等工具可能将 JSON 文档放在文本 content 中。
                if value.lstrip().startswith(("{", "[")):
                    try:
                        decoded = strict_json(value)
                    except (ValueError, RecursionError):
                        pass
                    else:
                        visit(decoded, depth + 1)
        visit(output)
        # 只排除新凭证候选，不跳过整个字段或对象；后续已知凭证扫描仍执行。
        return {value for value in found if not is_redaction_marker(value)}

    @staticmethod
    def _text_secrets(output):
        """只读取已声明来源的顶层 MCP 文本块，避免递归匹配同名元数据。"""
        if not isinstance(output, dict) or not isinstance(output.get("content"), list):
            raise TrackingLimit("敏感文本来源缺少 content 列表")
        for block in output["content"]:
            if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                raise TrackingLimit("敏感文本来源的内容块格式无效")
            if block["type"] != "text":
                continue
            if not isinstance(block.get("text"), str):
                raise TrackingLimit("敏感文本来源的文本块格式无效")
            value = block["text"].strip()
            if value and not is_redaction_marker(value):
                yield value

    def observe(self, tool_name, output, untrusted=True, sensitive_fields=(), *, sensitive_text=False):
        self._check_size(output)
        found = self._extract(output, sensitive_fields)
        if sensitive_text:
            found.update(self._text_secrets(output))
        if any(len(x.encode("utf-8")) > 4096 for x in found) or len(self._secrets | found) > self.max_secrets:
            # 不能悄悄逐出旧凭证，否则会重新放行旧数据。
            raise TrackingLimit("凭证跟踪容量耗尽，需要结束会话")
        self._secrets.update(found)
        return TaintTag(tool_name, untrusted=untrusted, sensitive=bool(found))

    def _patterns(self, secret):
        """缓存只归当前跟踪器所有。先按变体长度过滤，保留短凭证的较长编码。"""
        cached = self._variant_cache.get(secret)
        if cached is not None:
            return cached
        variants = {v for v in secret_variants(secret) if len(v) >= MIN_NORMALIZED}
        patterns = (variants, len(normalize(secret)))
        size = sum(len(v.encode("utf-8")) for v in variants)
        if self._cached_bytes + size <= MAX_CACHED_VARIANT_BYTES:
            self._variant_cache[secret] = patterns
            self._cached_bytes += size
        return patterns

    def contains_sensitive(self, arguments):
        self._check_size(arguments)
        if self._extract(arguments):
            return True
        if not self._secrets:
            return False
        matched = set()
        long_secrets = []
        short_secrets = []
        for secret in self._secrets:
            variants, length = self._patterns(secret)
            matched.update(variants)
            if length >= MIN_NORMALIZED:
                long_secrets.append(secret)
            elif length >= 4:
                short_secrets.append(secret)
        unverified = False
        for text in candidate_texts(arguments):
            # 组合字符可能与凭证末尾合并，归一化前先核对连续原文。
            if any(secret in text for secret in self._secrets):
                return True
            if short_secrets and "%" in text and _percent_match(text, short_secrets):
                return True
            if not matched:
                continue
            try:
                for index, form in enumerate(decoded_forms(text)):
                    if index and any(secret in form for secret in long_secrets):
                        return True
                    folded = normalize(form)
                    if any(variant in folded for variant in matched):
                        return True
            except UnverifiedPayload:
                # 一段文本没检查完不能掩盖另一段文本里已经确认的凭证：继续扫描其余文本，
                # 全部扫完仍无命中才按失败关闭拒绝。
                unverified = True
        if unverified:
            raise UnverifiedPayload("载荷超出可完整验证的解压上限")
        return False

    @property
    def secret_count(self):
        return len(self._secrets)

    def clear(self):
        self._secrets.clear()
        self._variant_cache.clear()
        self._cached_bytes = 0
