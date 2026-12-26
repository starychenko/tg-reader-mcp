# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Untrusted files are parsed in a child process: python -m reader.parse_file <mode> ...

    doc <name> <mime> <path or ->   a document as JSON rows (docs.extract)
    image [page]                    an image (one page of a TIFF) from stdin as a small JPEG
    scan <page>                     images of one scanned page of a PDF from stdin, as JPEGs

The child gets a memory limit (PARSE_MEM_MB; how it is kept depends on the system), a bare environment (no database URL, no tokens; only the language of its answer) and a time limit;
the parent reads at most a set number of bytes of its answer. The answer is JSON, never pickle: the parent does
not have to trust a process that read an untrusted file. run() is the parent's side.
"""
import base64
import io
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import cfg
from .lang import tr

PKG_ROOT = str(Path(__file__).resolve().parent.parent)
IMG_SIDE = 1568            # longest side of an image given to the agent
IMG_PIXELS = 40_000_000    # bigger images are refused before decoding; a page of A4 at 600 dpi has 35 million
PAGE_IMAGES = 20           # images of one PDF page given to the agent,
PAGE_PIXELS = 4 * IMG_SIDE ** 2   # and pixels in all of them
PAGE_RATIO = 1.7           # height to width of the tallest usual page
# what people send as a picture. Not whatever Pillow knows: it starts Ghostscript for an EPS, a program of the sender
IMAGES = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF", "JPEG2000", "ICO", "PPM", "TGA", "PSD", "PCX")


class ChildError(Exception):
    """The child failed; the message is for the agent."""


def run(args: list[str], data: bytes | None = None, timeout: float = 120, cap: int = 256 * 1024 ** 2,
        mem_mb: int = 900, stop: threading.Event | None = None) -> dict:
    """Run the child with data on stdin; its JSON answer, or ChildError on a timeout, crash or oversized answer, or within
    a second after stop is set."""
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "LANG": "C.UTF-8", "PYTHONUTF8": "1",
           "PYTHONDONTWRITEBYTECODE": "1", "PARSE_MEM_MB": str(mem_mb), "PARSE_SEC": str(timeout + 5), "AGENT_LANG": cfg.lang}
    env |= {k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ}   # Python does not start on Windows without it
    p = subprocess.Popen([sys.executable, "-m", "reader.parse_file", *args], cwd=PKG_ROOT, env=env,
                         stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=os.name != "nt",   # see _end()
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))   # Windows would show a console
    buf, too_big, ended = bytearray(), False, threading.Event()

    def feed():
        try:
            p.stdin.write(data)
            p.stdin.close()
        except OSError:
            pass   # the child died or stopped reading: its exit code says why

    def read():
        nonlocal too_big
        try:
            while chunk := p.stdout.read1(1 << 20):
                if too_big := len(buf) + len(chunk) > cap:
                    break
                buf.extend(chunk)
        finally:
            ended.set()
    if data is not None:
        threading.Thread(target=feed, daemon=True).start()
    reading = threading.Thread(target=read, daemon=True)   # a thread: Windows cannot wait for a pipe with a time limit
    reading.start()
    deadline = time.monotonic() + timeout
    try:
        while not ended.wait(max(min(deadline - time.monotonic(), 1.0), 0)):
            if stop is not None and stop.is_set():
                raise ChildError(tr("the parsing was stopped", "розбір зупинено"))
            if time.monotonic() >= deadline:
                raise ChildError(tr(f"parsing took longer than {timeout:g} s, the file is skipped",
                                    f"розбір довший за {timeout:g} с, файл пропущено"))
        if not too_big:   # it has closed its answer: it is about to end
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                pass
    finally:
        _end(p)
        reading.join(5)
        if not reading.is_alive():   # it would wait for the thread
            p.stdout.close()
    if too_big:
        raise ChildError(tr("the parsing gave too much, the file is skipped", "розбір дав завеликий результат, файл пропущено"))
    if p.returncode != 0 or not buf:
        raise ChildError(tr("the parsing crashed (it seems there was not enough memory)",
                            "розбір упав (схоже, не вистачило памʼяті)"))
    try:
        out = json.loads(buf)
        buf.clear()
    except ValueError:
        raise ChildError(tr("the parser gave an unclear answer", "розбір повернув незрозумілу відповідь")) from None
    if not out.get("ok"):
        raise ChildError(str(out.get("error") or tr("could not be parsed", "не вдалося розібрати"))[:500])
    return out


def _end(p: subprocess.Popen) -> None:
    """With everything it has started: that may keep the answer open."""
    if os.name != "nt" and p.returncode is None:   # not after wait(): then the number may be somebody else's
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):   # nobody is left in the group (macOS: only one that has ended)
            pass
    if p.poll() is None:
        p.kill()
    p.wait()


def end_in(seconds: float) -> None:
    """In the child: whoever started it may be gone, with nobody left to stop it."""
    t = threading.Timer(seconds, os._exit, (1,))
    t.daemon = True
    t.start()


def _upright(im):
    """Turned as its EXIF says. ImageOps.exif_transpose also writes the EXIF anew, and one tag of a wrong type would cost
    the whole picture."""
    from PIL.ExifTags import Base
    from PIL.Image import Transpose as T
    im.load()   # a TIFF is turned here
    try:
        turn = {2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM, 5: T.TRANSPOSE, 6: T.ROTATE_270, 7: T.TRANSVERSE,
                8: T.ROTATE_90}.get(im.getexif().get(Base.Orientation))
    except Exception:  # noqa: BLE001 - a broken EXIF: the picture is shown as it is stored
        turn = None
    return im if turn is None else im.transpose(turn)


def _fits(im):
    if im.size[0] * im.size[1] > IMG_PIXELS:   # PIL itself only warns below twice its limit
        from .docs import DocError   # its message is for the agent
        raise DocError(tr(f"the image is too big: {im.size[0]}x{im.size[1]}", f"зображення {im.size[0]}x{im.size[1]} завелике"))
    return im


def _shades(im):
    """In a mode that is made smaller by mixing its pixels: Pillow only drops some of them for black and white and for a
    palette, and the thin lines of letters go. 16 bits would turn white: convert() cuts them to 255."""
    if im.mode.startswith("I"):
        return im.convert("I").point(lambda v: v / 256).convert("L")
    if im.mode == "P":
        return im.convert("RGBA" if im.has_transparency_data else "RGB")
    return im.convert("L") if im.mode == "1" else im


def _on_white(im):
    """JPEG has no transparency, and convert() alone makes it black."""
    from PIL import Image
    if im.has_transparency_data:
        im = im.convert("RGBA")
        page = Image.new("RGB", im.size, "white")
        page.paste(im, mask=im)
        im = page
    return im if im.mode in ("RGB", "L") else im.convert("RGB")


def _small(im, turn=None) -> bytes:
    """turn: as the page of a PDF turns the image; without it, as the image itself says."""
    _fits(im).draft("RGB", (IMG_SIDE, IMG_SIDE))
    im = _shades(im)
    im.thumbnail((IMG_SIDE, IMG_SIDE))
    # after draft and thumbnail: _upright decodes the picture whole
    im = im.transpose(turn) if turn is not None else _upright(im)
    buf = io.BytesIO()
    _on_white(im).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def image(data: bytes, page: int = 1) -> dict:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = IMG_PIXELS
    Image.init()
    known = [f for f in IMAGES if f in Image.OPEN]
    im, pages = Image.open(io.BytesIO(data), formats=known), 1
    if im.format == "TIFF":   # the frames of a GIF or a WebP are an animation
        try:
            pages = im.n_frames
        except Exception:  # noqa: BLE001 - its later pages are broken: the first one is shown
            im = Image.open(io.BytesIO(data), formats=known)
        page = min(max(page, 1), pages)
        im.seek(page - 1)
    return {"ok": True, "jpeg": base64.b64encode(_small(im)).decode(), "page": page, "pages": pages}


def _turn(ctm, rotate: int):
    """How the page turns an image, by the place it is drawn to and by /Rotate together: one may only undo the other. The
    nearest right angle (a scan is often straightened a little); None: not turned, or at no such angle."""
    from PIL.Image import Transpose as T
    a, b, c, d = ctm[:4]   # where the right side and the top of the image point to
    for _ in range(rotate // 90 % 4):
        a, b, c, d = b, -a, d, -c
    w, h = max(abs(a), abs(b)) or 1, max(abs(c), abs(d)) or 1
    return {(-1, 0, 0, -1): T.ROTATE_180, (0, 1, -1, 0): T.ROTATE_90, (0, -1, 1, 0): T.ROTATE_270,
            (1, 0, 0, -1): T.FLIP_TOP_BOTTOM, (-1, 0, 0, 1): T.FLIP_LEFT_RIGHT, (0, 1, 1, 0): T.TRANSVERSE,
            (0, -1, -1, 0): T.TRANSPOSE}.get((round(a / w), round(b / w), round(c / h), round(d / h)))


def _pictures(images: list[tuple]) -> list[tuple]:
    """images: (image, matrix of its place), as the page draws them. A scanner may cut a page into strips: images of one
    width, each from where the one above it ends, are one picture. Returns (images from the top down, matrix, width,
    height)."""
    from .docs import image_size

    def top(i: int) -> float:   # how far down the page its top is, whichever way the image is turned
        a, b, c, d, e, f = images[i][1]
        return -(c * (e + c) + d * (f + d)) / (math.hypot(c, d) or 1)
    out = []
    for i in sorted(range(len(images)), key=top):
        x, m = images[i]
        w, h = image_size(x)
        for p in out:
            (a, b, c, d, e, f), above = m, p["last"]
            near = 0.002 * math.hypot(a, b)   # about a point of a page: photos one under another stand further apart
            if w == p["w"] and w * (p["h"] + h) <= min(IMG_PIXELS, PAGE_RATIO * w * w) \
                    and math.dist((a, b), above[:2]) <= near and math.dist((e + c, f + d), above[4:]) <= near:
                p["strips"].append(x)
                p.update(last=m, h=p["h"] + h, first=min(p["first"], i))
                break
        else:
            out.append({"strips": [x], "last": m, "w": w, "h": h, "first": i})
    seen = {}   # the same picture drawn again and again (a pattern) is shown once
    for p in sorted(out, key=lambda p: p["first"]):
        seen.setdefault(tuple(map(id, p["strips"])), (p["strips"], p["last"], p["w"], p["h"]))
    return list(seen.values())


def _joined(strips: list, w: int, h: int):
    """The strips as one image; how many of them could not be read (white in it)."""
    from PIL import Image
    from .docs import image_size
    im, y, lost = Image.new("RGB", (w, h), "white"), 0, 0
    for x in strips:
        try:
            im.paste(_on_white(_shades(_fits(x.decode_as_image()))), (0, y))
        except Exception:  # noqa: BLE001 - one broken strip is not the whole page
            lost += 1
        y += image_size(x)[1]
    return im, lost


def scan(data: bytes, page: int) -> dict:
    """Images of a PDF page as it shows them. skipped: could not be read; left: of total, did not fit into the answer;
    blank: the page draws nothing but lines and text."""
    from PIL import Image
    from pypdf import PdfReader, overwrite_configuration
    from . import docs
    Image.MAX_IMAGE_PIXELS = IMG_PIXELS
    # its own limits stop at 19 million pixels in colour; this process has a limit of memory anyway
    overwrite_configuration(image_maximum_buffer_size=4 * IMG_PIXELS, zlib_maximum_output_length=4 * IMG_PIXELS)
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        reader.decrypt("")
    pg = reader.pages[page - 1]
    drawn = docs.drawn(pg)
    pictures = _pictures([(x, place.ctm) for x, place in drawn if x.get("/Subtype") == "/Image"])
    shown, skipped, left, room = {}, 0, len(pictures), PAGE_PIXELS
    for i, (strips, ctm, w, h) in sorted(enumerate(pictures), key=lambda p: -p[1][2] * p[1][3]):   # the biggest first
        size = w * h * min(1, IMG_SIDE / max(w, h, 1)) ** 2
        if size > room or len(pictures) - left >= PAGE_IMAGES:
            break
        left -= 1
        if w * h > IMG_PIXELS:   # checked before decoding: a page of zeros can unpack to gigabytes
            skipped += 1
            continue
        try:
            im, lost = _joined(strips, w, h) if len(strips) > 1 else (strips[0].decode_as_image(), 0)
            if lost == len(strips):   # a blank sheet would pass for the page
                skipped += lost
                continue
            shown[i] = base64.b64encode(_small(im, _turn(ctm, int(pg.rotation)))).decode()
            room -= size
            skipped += lost
        except Exception:  # noqa: BLE001 - one broken image is not the whole page
            skipped += 1
    return {"ok": True, "images": [shown[i] for i in sorted(shown)], "skipped": skipped, "left": left,
            "total": len(pictures), "blank": not drawn}


def limit_memory(mb: int) -> None:
    """This process gets no more than that."""
    size = mb * 1024 ** 2
    if sys.platform == "win32":
        _limit_windows(size)
        return
    import resource
    try:
        resource.setrlimit(resource.RLIMIT_AS, (size, size))
    except (ValueError, OSError):   # macOS has no such limit
        threading.Thread(target=_watch_memory, args=(size,), daemon=True).start()


def _limit_windows(size: int) -> None:
    """A job of this process alone, with a limit of its memory."""
    import ctypes
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", w.DWORD), ("sets", ctypes.c_size_t * 2), ("processes", w.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peaks", ctypes.c_size_t * 2)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    limits = Extended(process_memory=size)
    limits.basic.flags = 0x100   # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    job = k.CreateJobObjectW(None, None)
    if not (job and k.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and k.AssignProcessToJobObject(job, k.GetCurrentProcess())):
        raise ctypes.WinError(ctypes.get_last_error())


def _watch_memory(size: int) -> None:
    import resource
    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < size:   # in bytes on macOS
        time.sleep(0.05)
    os._exit(1)


def main() -> None:
    limit_memory(int(os.environ.get("PARSE_MEM_MB", "900")))
    end_in(float(os.environ.get("PARSE_SEC", "300")))
    answer, sys.stdout = sys.stdout, sys.stderr   # a library may print warnings (xlrd does): only the JSON is the answer
    from . import docs
    mode, args = sys.argv[1], sys.argv[2:]
    try:
        if mode == "doc":
            name, mime, path = args
            if path == "-":
                data = sys.stdin.buffer.read(docs.MAX_BYTES + 1)
            else:
                with open(path, "rb") as f:
                    data = f.read(docs.MAX_BYTES + 1)
            doc = docs.extract(data, name, mime)
            out = {"ok": True, "kind": doc.kind, "name": doc.name, "notes": doc.notes, "scans": doc.scans,
                   "part_scans": doc.part_scans,
                   "sheets": [{"name": s.name, "hidden": s.hidden, "cut": s.cut, "scanned": s.scanned,
                               "rows": s.rows, "header_row": s.header_row, "formulas": s.formulas}
                              for s in doc.sheets]}
        elif mode == "image":
            out = image(sys.stdin.buffer.read(), int(args[0]) if args else 1)
        elif mode == "scan":
            out = scan(sys.stdin.buffer.read(), int(args[0]))
        else:
            out = {"ok": False, "error": f"unknown mode {mode}"}
    except docs.DocError as e:
        out = {"ok": False, "error": str(e)}
    except MemoryError:
        out = {"ok": False, "error": tr("the file is too big to parse", "файл завеликий для розбору")}
    except Exception as e:  # noqa: BLE001
        bomb = "DecompressionBomb" in type(e).__name__
        out = {"ok": False, "error": tr("the image is too big",
                                        "зображення завелике") if bomb else tr(f"could not be parsed ({type(e).__name__})",
                                                                           f"не вдалося розібрати ({type(e).__name__})")}
    json.dump(out, answer, ensure_ascii=False)


def to_doc(out: dict):
    """The child's JSON back into a docs.Doc."""
    from . import docs
    doc = docs.Doc(out["kind"], out["name"], notes=list(out.get("notes") or []),
                   scans=[int(x) for x in out.get("scans") or []],
                   part_scans=[int(x) for x in out.get("part_scans") or []])
    for sh in out["sheets"]:
        doc.sheets.append(docs.Sheet(sh["name"], [(int(n), [str(c) for c in cells]) for n, cells in sh["rows"]],
                                     bool(sh["hidden"]), int(sh["scanned"]), bool(sh["cut"]),
                                     int(sh["header_row"]) if sh.get("header_row") else None,
                                     int(sh.get("formulas") or 0)))
    return doc


if __name__ == "__main__":
    main()
