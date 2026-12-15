"""Headless loopback-only playback of the generated Erdtree preview."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        # pythonw has no stderr; the default http.server logger would fail.
        pass

    def send_head(self):
        path = Path(self.translate_path(self.path))
        self._remaining = None
        if path.suffix.lower() != ".wav" or not path.is_file():
            return super().send_head()
        stream = path.open("rb")
        size = path.stat().st_size
        match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        start, end = (int(match[1]), int(match[2]) if match[2] else size-1) if match else (0, size-1)
        if start >= size or end < start:
            stream.close()
            self.send_error(416)
            return None
        end = min(end, size-1)
        self.send_response(206 if match else 200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end-start+1))
        if match:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        stream.seek(start)
        self._remaining = end-start+1
        return stream

    def copyfile(self, source, output):
        if self._remaining is None:
            return super().copyfile(source, output)
        while self._remaining:
            block = source.read(min(65536, self._remaining))
            if not block:
                break
            output.write(block)
            self._remaining -= len(block)


if __name__ == "__main__":
    directory = Path(__file__).resolve().parents[1]/"docs/_static/living-tree"
    ThreadingHTTPServer(("127.0.0.1", 1236),
                        partial(QuietHandler, directory=str(directory))).serve_forever()
