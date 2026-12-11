"""Detect known credentials and a bounded set of their representations in tool traffic."""
import base64
import binascii
import codecs
import re
import unicodedata
import zlib
from urllib.parse import unquote
from .._cli_language import msg
from .models import TaintTag
from .policy import canonical, strict_json


class TrackingLimit(ValueError):
    pass

class UnverifiedPayload(TrackingLimit):
    """The input exceeded the verifier's limits, so the caller must reject the call."""

DEFAULT_FIELDS = frozenset({"password", "secret", "api_key", "apikey", "access_token", "access_key", "private_key", "jwt_token", "aws_secret_access_key"})
ASSIGNMENT = re.compile(r"""(?i)\b(?:password|secret|api[_-]?key|access[_-]?token|jwt[_-]?token|aws_secret_access_key)\s*[:=]\s*["']?([^\s"'<>;,}{]{4,})""")
TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,})\b")

# Only complete, reserved redaction markers qualify; partial masks and bare words are ordinary values.
REDACTION_MARKERS = frozenset({
    "[redacted]", "<redacted>", "[masked]", "<masked>",
    "[filtered]", "<filtered>", "[removed]", "<removed>",
})


def is_redaction_marker(value):
    return value.strip().casefold() in REDACTION_MARKERS

# Credential normalization and bounded decoding.
# Require a minimum normalized length for substring checks to limit false positives.
MIN_NORMALIZED = 8
# Bound cached UTF-8 variant bytes per session. Uncached variants are recomputed as needed.
MAX_CACHED_VARIANT_BYTES = 1024 * 1024
# Maximum characters in a decoding window. Each character can occupy up to four UTF-8 bytes.
# Overlap adjacent windows so long input can still be examined in bounded chunks.
MAX_DECODE_BYTES = 65536
# Adjacent windows cover complete supported representations across their shared boundary.
# The overlap accommodates two encoding layers for a credential of up to 4096 bytes.
WINDOW_OVERLAP = 32768
# Maximum number of elements examined in one character-code window.
MAX_CHARCODES = 8192
# An overlap of 4096 elements accommodates the longest supported credential.
CHARCODE_OVERLAP = 4096
# Limit pairwise concatenation to bound work; ordered concatenation still covers longer lists.
MAX_PAIRED_VALUES = 16
# Remove zero-width characters and formatting controls during normalization.
INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff"), None)
# Match hexadecimal and integer runs within larger input windows.
_HEX_RUN = re.compile(r"[0-9a-fA-F]{8,}")
_CHARCODES_RUN = re.compile(r"\d{1,7}(?:\s*,\s*\d{1,7})*")


def normalize(text):
    """Apply NFKC, remove invisible characters and whitespace, then case-fold."""
    folded = unicodedata.normalize("NFKC", text).translate(INVISIBLE)
    return "".join(folded.split()).casefold()


def _printable_ratio(data):
    if not data:
        return 0.0
    sample = data[:4096]
    good = sum(1 for byte in sample if 32 <= byte < 127 or byte in (9, 10, 13))
    return good / len(sample)


def _is_readable(text):
    """Decide whether decoded bytes are readable enough to justify another decoding layer."""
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
    """Decode hexadecimal runs found within the window."""
    results = []
    for match in _HEX_RUN.finditer(text):
        run = match.group(0)
        # An odd-length run permits two byte alignments.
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
    """Inflate up to the output limit and reject streams with unexamined input."""
    try:
        stream = zlib.decompressobj()
        output = stream.decompress(data, MAX_DECODE_BYTES)
    except zlib.error:
        return []
    if stream.unconsumed_tail or stream.unused_data:
        # Reject input left over after inflation instead of treating a partial result as complete.
        # Check both unconsumed data and subsequent streams.
        raise UnverifiedPayload(msg("The compressed data exceeds the limit for a complete inspection.", "压缩载荷超出可完整验证的解压上限"))
    return [output]


def _charcodes(text):
    """Decode runs of integer character codes in overlapping windows.

    A window may contain part of an array or surrounding non-array text.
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
            # Shorter candidates cannot meet the variant matching threshold.
            if len(joined) >= MIN_NORMALIZED and joined not in results:
                results.append(joined)
            if start + MAX_CHARCODES >= len(values):
                break
    return results


def _decode_window(text):
    """Yield decoded text and a readability flag for one window.

    Compare every decoded form at this layer. The flag controls further decoding.
    """
    seen = set()
    unquoted = unquote(text, errors="surrogateescape")
    if unquoted != text:
        seen.add(unquoted)
        yield unquoted, True
    # A window can start inside a Base64 group.
    # Check each of the four possible alignments.
    datas = []
    for offset in range(4):
        datas.extend(_decode_b64(text[offset:]))
    datas.extend(_decode_hex(text))
    for data in datas:
        # Check for compressed data before testing text readability.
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
    """Yield overlapping windows that preserve complete candidates across window boundaries."""
    step = MAX_DECODE_BYTES - WINDOW_OVERLAP
    for start in range(0, len(text), step):
        yield text[start:start + MAX_DECODE_BYTES]
        if start + MAX_DECODE_BYTES >= len(text):
            break


def _percent_match(text, secrets):
    """Match short values exactly after percent decoding."""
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
    """Yield text and readability for each supported single-step decoding of the input."""
    for window in _windows(text):
        yield from _decode_window(window)


def decoded_forms(text, depth=2):
    """Yield the original text and at most depth decoding layers.

    Compare unreadable output at its current layer without decoding it further.
    Incomplete decompression raises UnverifiedPayload.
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
    """Build the normalized, encoded and reversed forms used to match a known credential."""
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
        raise TrackingLimit(msg("Data exceeds the nesting depth limit.", "数据嵌套过深"))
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
    """Yield string values in encounter order, excluding dictionary keys."""
    if depth > 32:
        raise TrackingLimit(msg("Data exceeds the nesting depth limit.", "数据嵌套过深"))
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from values(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from values(item, depth + 1)

def candidate_texts(arguments):
    """Yield each string and the concatenations used for scanning parameter values.

    Include ordered and bounded pairwise concatenations because policy validation
    can change the order of dictionary keys.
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
        """Load complete values supplied by the host without changing the session state."""
        message = msg("A startup protection value is invalid or exceeds the policy limits.", "启动保护值无效或超出策略容量")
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
            raise TrackingLimit(msg("The tool result exceeds the size limit.", "工具结果超过大小限制"))

    def _extract(self, output, fields=()):
        found = set()
        names = DEFAULT_FIELDS | {x.lower() for x in fields}
        def visit(value, depth=0):
            if depth > 32:
                raise TrackingLimit(msg("Data exceeds the nesting depth limit.", "数据嵌套过深"))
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
                # File tools may embed a JSON document inside an MCP text block.
                if value.lstrip().startswith(("{", "[")):
                    try:
                        decoded = strict_json(value)
                    except (ValueError, RecursionError):
                        pass
                    else:
                        visit(decoded, depth + 1)
        visit(output)
        # Ignore reserved markers only when recording new values. Known credentials are still checked.
        return {value for value in found if not is_redaction_marker(value)}

    @staticmethod
    def _text_secrets(output):
        """Read only top-level text blocks from a declared source, excluding similarly named metadata."""
        if not isinstance(output, dict) or not isinstance(output.get("content"), list):
            raise TrackingLimit(msg("The sensitive text source is missing its content list.", "敏感文本来源缺少 content 列表"))
        for block in output["content"]:
            if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                raise TrackingLimit(msg("The sensitive text source contains an invalid content block.", "敏感文本来源的内容块格式无效"))
            if block["type"] != "text":
                continue
            if not isinstance(block.get("text"), str):
                raise TrackingLimit(msg("The sensitive text source contains an invalid text block.", "敏感文本来源的文本块格式无效"))
            value = block["text"].strip()
            if value and not is_redaction_marker(value):
                yield value

    def observe(self, tool_name, output, untrusted=True, sensitive_fields=(), *, sensitive_text=False):
        self._check_size(output)
        found = self._extract(output, sensitive_fields)
        if sensitive_text:
            found.update(self._text_secrets(output))
        if any(len(x.encode("utf-8")) > 4096 for x in found) or len(self._secrets | found) > self.max_secrets:
            # Do not evict older credentials to make room for new values.
            raise TrackingLimit(msg("Credential tracking capacity has been reached. The session must close.", "凭证跟踪容量耗尽，需要结束会话"))
        self._secrets.update(found)
        return TaintTag(tool_name, untrusted=untrusted, sensitive=bool(found))

    def _patterns(self, secret):
        """Cache variants per tracker. Apply the length threshold to each variant individually."""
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
            # Match original substrings before normalization can combine adjacent characters.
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
                # Continue checking other candidates after an incomplete scan.
                # Report the verification limit only if none of the candidates matched a known credential.
                unverified = True
        if unverified:
            raise UnverifiedPayload(msg("The payload exceeds the decompression limit for a complete inspection.", "载荷超出可完整验证的解压上限"))
        return False

    @property
    def secret_count(self):
        return len(self._secrets)

    def clear(self):
        self._secrets.clear()
        self._variant_cache.clear()
        self._cached_bytes = 0
