"""Write responses in order and bound the event loop wait for each frame."""
from contextlib import suppress
import os
import queue
import sys
import threading
import time


class OutputUnavailable(Exception):
    """The client output channel is no longer usable."""


class ClientOutput:
    def __init__(self, stream, timeout):
        self.timeout = timeout
        self.frames = queue.Queue(maxsize=1)
        self.completions = queue.Queue(maxsize=1)
        self.stopping = threading.Event()
        self.owned = stream is None
        if self.owned:
            # Give the writer an unbuffered duplicate, independent of stdout at interpreter shutdown.
            fd = os.dup(sys.stdout.fileno())
            try:
                os.set_inheritable(fd, False)
                stream = os.fdopen(fd, "wb", buffering=0)
            except BaseException:
                os.close(fd)
                raise
        self.stream = stream
        self.worker = threading.Thread(target=self._run, daemon=True)
        try:
            self.worker.start()
        except BaseException:
            if self.owned:
                stream.close()
            raise

    def _write_frame(self, frame):
        remaining = memoryview(frame)
        while remaining and not self.stopping.is_set():
            written = self.stream.write(remaining)
            if type(written) is not int or not 0 < written <= len(remaining):
                raise OSError("无效的写入长度")
            remaining = remaining[written:]
        if not self.stopping.is_set():
            self.stream.flush()

    def _run(self):
        try:
            while True:
                frame = self.frames.get()
                if frame is None or self.stopping.is_set():
                    return
                self._write_frame(frame)
                del frame
                self.completions.put_nowait(time.monotonic())
        except Exception:
            # Pass only a failure signal; exceptions and tracebacks may retain private data.
            self.completions.put_nowait(None)
        finally:
            if self.owned:
                self.stream.close()

    def send(self, frame):
        # The proxy event loop submits the next frame only after this one finishes.
        if self.stopping.is_set():
            raise OutputUnavailable()
        deadline = time.monotonic() + self.timeout
        self.frames.put_nowait(frame)
        try:
            finished = self.completions.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            finished = None
        if finished is None or finished > deadline:
            self.close()
            raise OutputUnavailable()

    def close(self):
        # A write may still be blocked. Leave its descriptor to the writer thread.
        self.stopping.set()
        # A queued frame wakes the writer; the stop flag prevents another write.
        with suppress(queue.Full):
            self.frames.put_nowait(None)
