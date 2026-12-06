"""Build a test/demo file set for XeFM Pocket under OUT (default
temp/pocket_demo/XeFM-Demo): text, images, audio, video, archives, a pair of
trees to compare, many files, a large file, odd names. About 320 MB.
push_demo_files.sh (make android-demo-files) builds it and copies it to a
device. Needs Pillow and ffmpeg (libx264, libvpx-vp9, libmp3lame, libopus).

    python android_app/demo_files.py [OUT]
"""
import io, json, math, os, random, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import make_demo_gif as tui  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "temp/pocket_demo/XeFM-Demo")
shutil.rmtree(OUT, ignore_errors=True)
OUT.mkdir(parents=True)
rnd = random.Random(1)


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def write(path, data):
    path = OUT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.write_bytes if isinstance(data, bytes) else lambda t: path.write_text(t, encoding="utf-8"))(data)
    return path


# --- projects: two trees that differ, for compare / directory diff -------------
tui._project(OUT / "projects" / "aurora")
tui._project(OUT / "projects" / "aurora-backup", backup=True)

# --- images -------------------------------------------------------------------
def gradient(w, h, seed, label):
    r = random.Random(seed)
    a = [r.randint(0, 255) for _ in range(3)]
    b = [r.randint(0, 255) for _ in range(3)]
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line((0, y, w, y), fill=tuple(int(a[i] * (1 - t) + b[i] * t) for i in range(3)))
    for _ in range(12):
        x, y, s = r.randrange(w), r.randrange(h), r.randint(w // 20 + 1, w // 5 + 2)
        d.ellipse((x - s, y - s, x + s, y + s), outline=(255, 255, 255), width=max(1, w // 300))
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", max(12, h // 10))
    except OSError:
        font = ImageFont.load_default()
    d.text((w // 20, h // 20), label, fill=(255, 255, 255), font=font)
    return im

img = OUT / "images"
img.mkdir()
gradient(1920, 1080, 1, "landscape 1920x1080").save(img / "landscape.jpg", quality=90)
gradient(1080, 1920, 2, "portrait").save(img / "portrait.jpg", quality=90)
gradient(1024, 1024, 3, "square PNG").save(img / "square.png")
gradient(8000, 1200, 4, "panorama 8000x1200").save(img / "panorama.jpg", quality=85)
gradient(4000, 3000, 5, "12 MP").save(img / "large-12mp.jpg", quality=92)
gradient(800, 600, 6, "WebP").save(img / "photo.webp", quality=85)
gradient(640, 480, 7, "BMP").save(img / "bitmap.bmp")
gradient(64, 64, 8, "").save(img / "icon-64.png")
gradient(16, 16, 9, "").save(img / "tiny-16.png")
rgba = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
ImageDraw.Draw(rgba).ellipse((40, 40, 472, 472), fill=(255, 120, 40, 200))
rgba.save(img / "transparent.png")
frames = []
for i in range(24):
    f = Image.new("RGB", (320, 240), (20, 24, 40))
    d = ImageDraw.Draw(f)
    x = 160 + 110 * math.cos(i / 24 * 6.283)
    y = 120 + 80 * math.sin(i / 24 * 6.283)
    d.ellipse((x - 20, y - 20, x + 20, y + 20), fill=(90, 200, 255))
    frames.append(f)
frames[0].save(img / "animated.gif", save_all=True, append_images=frames[1:], duration=50, loop=0)
(img / "写真").mkdir()
for i in range(6):
    gradient(1200, 800, 20 + i, f"写真 {i + 1}").save(img / "写真" / f"旅行-{i + 1:02d}.jpg", quality=85)
cam = img / "DCIM-100"
cam.mkdir()
for i in range(40):
    gradient(640, 480, 100 + i, f"IMG_{1000 + i}").save(cam / f"IMG_{1000 + i}.JPG", quality=80)

# --- text ---------------------------------------------------------------------
write("text/readme.txt", "XeFM Pocket test files.\n\nPlain UTF-8 text.\n")
write("text/notes.md", "# Notes\n\n## Table\n\n| item | qty |\n|---|---|\n| apples | 3 |\n| pears | 5 |\n\n"
      "- [ ] task one\n- [x] task two\n\n```python\nprint('hello')\n```\n\n> quote\n")
write("text/日本語テキスト.txt", "これは日本語のテキストファイルです。\n全角文字、半角ｶﾅ、絵文字🌸を含みます。\n")
write("text/shift_jis.txt", "シフトJISで保存されたファイルです。\n".encode("shift_jis"))
write("text/utf16.txt", "UTF-16 with BOM\n".encode("utf-16"))
write("text/crlf.txt", "Windows line endings\r\nsecond line\r\n")
write("text/empty.txt", "")
write("text/long-lines.txt", "".join(("word " * 400) + "\n" for _ in range(20)))
write("text/server.log", "".join(
    f"2026-12-06 10:{i // 60 % 60:02d}:{i % 60:02d} {rnd.choice(['INFO', 'INFO', 'WARN', 'ERROR'])} "
    f"request id={i} took {rnd.randint(1, 900)}ms\n" for i in range(20000)))
write("text/data.json", json.dumps({"users": [{"id": i, "name": f"user{i}", "active": i % 3 != 0}
                                              for i in range(50)]}, indent=2, ensure_ascii=False))
write("text/table.csv", "id,name,score\n" + "".join(f"{i},name{i},{rnd.randint(0, 100)}\n" for i in range(500)))
write("text/config.yaml", "server:\n  host: 0.0.0.0\n  port: 8080\nfeatures:\n  - search\n  - tags\n")
write("text/page.html", "<!doctype html>\n<html><head><title>Test</title></head>\n<body><h1>Hello</h1></body></html>\n")
write("text/feed.xml", '<?xml version="1.0"?>\n<feed><entry id="1">one</entry><entry id="2">two</entry></feed>\n')
write("text/script.sh", "#!/bin/sh\necho hello\n")
write("text/main.c", '#include <stdio.h>\n\nint main(void)\n{\n    printf("hello\\n");\n    return 0;\n}\n')
write("text/app.kt", 'fun main() {\n    println("hello")\n}\n')
write("text/binary.bin", bytes(rnd.randrange(256) for _ in range(4096)))
# a pair for the file diff viewer
base = [f"line {i}: the quick brown fox\n" for i in range(200)]
changed = list(base)
changed[10] = "line 10: the QUICK brown fox\n"
del changed[50:55]
changed.insert(120, "inserted line\n")
write("text/diff/before.txt", "".join(base))
write("text/diff/after.txt", "".join(changed))

# --- documents ----------------------------------------------------------------
pages = [gradient(1240, 1754, 200 + i, f"Page {i + 1}") for i in range(3)]
(OUT / "documents").mkdir()
pages[0].save(OUT / "documents" / "sample.pdf", save_all=True, append_images=pages[1:])

# --- audio --------------------------------------------------------------------
aud = OUT / "audio"
aud.mkdir()
def tone(name, freq, secs, *codec, title=None, artist="XeFM Test", album="Test Tones"):
    meta = ["-metadata", f"title={title or name}", "-metadata", f"artist={artist}",
            "-metadata", f"album={album}"]
    ff("-f", "lavfi", "-i", f"sine=frequency={freq}:duration={secs}",
       "-f", "lavfi", "-i", f"sine=frequency={freq * 1.5}:duration={secs}",
       "-filter_complex", "amerge=inputs=2", *meta, *codec, str(aud / name))
tone("tone-440hz.wav", 440, 5)
tone("melody.mp3", 523, 30, "-c:a", "libmp3lame", "-b:a", "192k", title="Melody")
tone("chord.m4a", 330, 20, "-c:a", "aac", "-b:a", "160k", title="Chord")
tone("lossless.flac", 262, 15, "-c:a", "flac", title="Lossless")
tone("voice.opus", 220, 10, "-c:a", "libopus", "-b:a", "64k", title="Voice")
tone("日本語タイトル.mp3", 392, 8, "-c:a", "libmp3lame", title="日本語の曲", artist="テスト")
alb = aud / "Album"
alb.mkdir()
for i, f in enumerate([262, 294, 330, 349, 392], 1):
    ff("-f", "lavfi", "-i", f"sine=frequency={f}:duration=6", "-metadata", f"title=Track {i}",
       "-metadata", "artist=XeFM Test", "-metadata", "album=Album", "-metadata", f"track={i}",
       "-c:a", "libmp3lame", "-b:a", "128k", str(alb / f"{i:02d} - Track {i}.mp3"))

# --- video --------------------------------------------------------------------
vid = OUT / "video"
vid.mkdir()
def clip(name, size, secs, *codec):
    ff("-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={secs}",
       "-f", "lavfi", "-i", f"sine=frequency=440:duration={secs}",
       "-shortest", "-pix_fmt", "yuv420p", *codec, str(vid / name))
clip("testsrc-1080p.mp4", "1920x1080", 10, "-c:v", "libx264", "-preset", "fast", "-crf", "28", "-c:a", "aac")
clip("testsrc-720p.webm", "1280x720", 10, "-c:v", "libvpx-vp9", "-b:v", "1M", "-deadline", "realtime", "-c:a", "libopus")
clip("portrait-720x1280.mp4", "720x1280", 6, "-c:v", "libx264", "-preset", "fast", "-crf", "28", "-c:a", "aac")
clip("clip.mov", "640x480", 5, "-c:v", "libx264", "-preset", "fast", "-c:a", "aac")
clip("動画テスト.mp4", "854x480", 5, "-c:v", "libx264", "-preset", "fast", "-c:a", "aac")
ff("-f", "lavfi", "-i", "mandelbrot=size=1280x720:rate=30", "-t", "60", "-pix_fmt", "yuv420p",
   "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", str(vid / "mandelbrot-60s.mp4"))

# --- archives -----------------------------------------------------------------
arc = OUT / "archives"
arc.mkdir()
src = OUT / "text"
def add_tree(add):
    for p in sorted(src.rglob("*")):
        if p.is_file():
            add(p, "text/" + p.relative_to(src).as_posix())
with zipfile.ZipFile(arc / "text-files.zip", "w", zipfile.ZIP_DEFLATED) as z:
    add_tree(lambda p, n: z.write(p, n))
with zipfile.ZipFile(arc / "日本語の名前.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for p in sorted((img / "写真").iterdir()):
        z.write(p, "写真/" + p.name)
    z.writestr("説明.txt", "日本語のファイル名を含むアーカイブ\n")
with zipfile.ZipFile(arc / "stored-images.zip", "w", zipfile.ZIP_STORED) as z:
    for p in sorted(cam.iterdir())[:10]:
        z.write(p, "DCIM/" + p.name)
for mode, ext in [("w", "tar"), ("w:gz", "tar.gz"), ("w:bz2", "tar.bz2"), ("w:xz", "tar.xz")]:
    with tarfile.open(arc / f"text-files.{ext}", mode) as t:
        add_tree(lambda p, n: t.add(p, n))
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as inner:
    inner.writestr("inner/hello.txt", "inside a zip inside a zip\n")
with zipfile.ZipFile(arc / "nested.zip", "w") as z:
    z.writestr("outer.txt", "outer\n")
    z.writestr("inner.zip", buf.getvalue())
with zipfile.ZipFile(arc / "deep-tree.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for i in range(5):
        for j in range(5):
            z.writestr(f"root/dir{i}/sub{j}/file.txt", f"{i}/{j}\n")
if shutil.which("7z") or shutil.which("7zz"):
    seven = shutil.which("7zz") or shutil.which("7z")
    subprocess.run([seven, "a", "-bd", str(arc / "text-files.7z"), str(src)], check=True,
                   stdout=subprocess.DEVNULL)
shutil.copy(OUT / "projects" / "aurora" / "frames-2026-10.zip", arc / "frames-2026-10.zip")

# --- many files, large file, odd names ----------------------------------------
many = OUT / "many-files"
many.mkdir()
for i in range(500):
    (many / f"file-{i:04d}.txt").write_text(f"file {i}\n" * (i % 50 + 1), encoding="utf-8")
large = OUT / "large"
large.mkdir()
with open(large / "random-256MB.bin", "wb") as f:
    for _ in range(256):
        f.write(os.urandom(1 << 20))
deep = OUT / "deep"
p = deep
for i in range(12):
    p = p / f"level-{i:02d}"
p.mkdir(parents=True)
(p / "bottom.txt").write_text("you found the bottom\n", encoding="utf-8")
odd = OUT / "odd names"
odd.mkdir()
for name in ["スペース を含む 名前.txt", "emoji 🎉 party.txt", "very-" + "long-" * 30 + "name.txt",
             "UPPER.TXT", "lower.txt", "no-extension", "multi.dot.name.tar.gz.txt",
             "#hash & ampersand (paren) [bracket].txt", "Ünïcödé façade.txt", "中文文件名.txt",
             "한국어.txt", ".hidden-file", "-leading-dash.txt"]:
    (odd / name).write_text(name + "\n", encoding="utf-8")
(odd / ".hidden-dir").mkdir()
(odd / ".hidden-dir" / "secret.txt").write_text("hidden\n", encoding="utf-8")
(OUT / "空のフォルダ").mkdir()

total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
count = sum(1 for f in OUT.rglob("*") if f.is_file())
print(f"ok {OUT} files={count} bytes={total}")
