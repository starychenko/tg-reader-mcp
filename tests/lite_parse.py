"""The child process that reads files, on whatever system this is: Linux, macOS, Windows.

    python tests/lite_parse.py
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

from reader import parse_file

REAL = subprocess.Popen


def child(code: str):
    """parse_file.run() with this program in place of the parser."""
    def popen(args, **kwargs):
        return REAL([args[0], "-c", code], **kwargs)
    return patch.object(subprocess, "Popen", popen)


def refused(*args, **kwargs) -> str:
    try:
        parse_file.run(*args, **kwargs)
    except parse_file.ChildError as e:
        return str(e)
    raise AssertionError("the parsing must fail")


def reads() -> None:
    """Names and texts of any alphabet come back whole, from a path and from memory."""
    data = "товар;ціна\nїжак;1 234,50\n".encode()
    for path, given in (("-", data), (str(Path(os.environ["TGR_TMP"]) / "ціни №1.csv"), None)):
        if given is None:
            Path(path).write_bytes(data)
        out = parse_file.run(["doc", "ціни №1.csv", "text/csv", path], given)
        assert out["name"] == "ціни №1.csv" and out["sheets"][0]["rows"][1][1] == ["їжак", "1 234,50"], out
    big = ("Привіт, це журнал " * 100 + "\n").encode() * 3000   # more than a pipe holds, both ways
    assert parse_file.run(["doc", "x.txt", "", "-"], big)["sheets"]


def limits() -> None:
    t = time.monotonic()
    with child("import time; time.sleep(60)"):
        assert "1 " in refused(["doc"], timeout=1)
        stop = threading.Event()
        threading.Timer(0.3, stop.set).start()
        refused(["doc"], timeout=50, stop=stop)
    with child("import sys\nwhile True: sys.stdout.buffer.write(b'x' * 100000)"):
        refused(["doc"], cap=1_000_000)
    assert time.monotonic() - t < 8, time.monotonic() - t
    # hundreds of megabytes over the limit: the child ends, the computer does not begin to swap
    hungry = "from reader import parse_file\nparse_file.limit_memory(200)\nx = []\nwhile len(x) < 40: x.append(bytearray(b'x') * 50_000_000)\nprint('{\"ok\": true}')"
    with child(hungry):
        refused(["doc"])


def left_behind() -> None:
    """A program that the parser has started keeps its answer open: it neither holds the call nor stays."""
    t = time.monotonic()
    with child("import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(25)'], stdout=sys.stdout)\ntime.sleep(60)"):
        assert "1 " in refused(["doc"], timeout=1)
    assert time.monotonic() - t < 8, time.monotonic() - t
    # whoever started the parser may be gone, with nobody left to stop it
    p = REAL([sys.executable, "-c", "import sys, time\nfrom reader import parse_file\nparse_file.end_in(0.5)\ntime.sleep(20)"],
             cwd=parse_file.PKG_ROOT)
    assert p.wait(10) == 1


def pictures() -> None:
    """Only what is an image: Pillow starts Ghostscript for an EPS, and that is a program written by the sender."""
    eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 100\n%%EndComments\n{} loop\n"
    try:
        parse_file.image(eps)
        raise AssertionError("an EPS")
    except Exception as e:  # noqa: BLE001
        assert type(e).__name__ == "UnidentifiedImageError", repr(e)
    import io
    from PIL import Image
    for kind in ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "ICO", "JPEG2000", "PPM", "TGA"):
        b = io.BytesIO()
        Image.new("RGB", (40, 40), "red").save(b, kind)
        assert parse_file.image(b.getvalue())["jpeg"], kind


def nothing_of_ours() -> None:
    """The child does not get the secrets of this process."""
    os.environ["TG_API_HASH"] = "secret-of-the-test"
    with child("import json, os; print(json.dumps({'ok': True, 'env': dict(os.environ)}))"):
        env = parse_file.run(["doc"])["env"]
    assert "secret-of-the-test" not in str(env) and "TG_API_HASH" not in env, env


def homeless() -> None:
    """Nor does it know the folder of the user: on Windows, and on Linux for a user without a name, Path.home() fails there."""
    with child("import pathlib\npathlib.Path.home = None\nimport reader.parse_file\nprint('{\"ok\": true}')"):
        parse_file.run(["doc"])


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory(prefix="tgr-parse-") as tmp:
        os.environ["TGR_TMP"] = tmp
        for check in (reads, limits, left_behind, pictures, nothing_of_ours, homeless):
            check()
            print(f"{check.__name__}: ok")
    sys.exit(0)
