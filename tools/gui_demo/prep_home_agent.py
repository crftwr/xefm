"""Build the demo VM's home for the AI agent demo under OUT: the sample
project (with TODOs, build leftovers and photos across three months), and a
~/.xefm whose AGENTS entry runs the VM's Claude Code.

    PYTHONPATH=. python tools/gui_demo/prep_home_agent.py temp/gui-demo/home-agent [THEME]
"""
import re, shutil, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_demo_gif as tui
from xefm.state_manager import StateManager

out = Path(sys.argv[1])
theme = sys.argv[2] if len(sys.argv) > 2 else "Earth"
shutil.rmtree(out, ignore_errors=True)
projects = out / "projects"
aurora = projects / "aurora"
tui._project(aurora)
tui._project(projects / "aurora-backup", backup=True)

# Work left in the code, for "find every TODO".
edits = {
    "src/aurora/forecast.py": [
        ("    def next_nights(self, count: int):\n",
         "    def next_nights(self, count: int):\n"
         "        # TODO: skip nights when the moon is above the horizon all night\n"),
        ("        moon = abs(",
         "        # FIXME: the moon phase ignores the observer's time zone\n        moon = abs("),
    ],
    "src/aurora/storage.py": [
        ("        frames = sorted(",
         "        # TODO: read frames from S3 as well as the local disk\n        frames = sorted("),
    ],
    "src/aurora/models/cloud_cover.py": [
        ("# Cloud cover from a frame.\n",
         "# Cloud cover from a frame.\n# TODO: replace the threshold with forecast_ml\n"),
    ],
    "scripts/fetch_frames.sh": [
        ("rsync -a", "# FIXME: hard-coded host name\nrsync -a"),
    ],
}
for name, pairs in edits.items():
    p = aurora / name
    text = p.read_text(encoding="utf-8")
    for old, new in pairs:
        assert old in text, (name, old)
        text = text.replace(old, new, 1)
    p.write_text(text, encoding="utf-8")

# Leftovers for "clean up".
junk = {
    "build/aurora.log": "2026-10-31 23:59:01 frames: 480\n" * 40,
    "build/tmp-frames-0412.tmp": "x" * 5000,
    "debug.log": "DEBUG cloud=0.42\n" * 200,
    "src/aurora/__pycache__/forecast.cpython-314.pyc": "\0" * 2400,
    "src/aurora/__pycache__/storage.cpython-314.pyc": "\0" * 1800,
}
for name, text in junk.items():
    p = aurora / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")

# Notes with tables of different widths, for "find the Markdown files with a
# table of three or more columns" (the skills video): some have one, some a
# two-column table only, most none. Spread over several folders.
notes = {
    "docs/setup-guide.md": (
        "# Setup guide\n\n"
        "Aurora runs on a Raspberry Pi next to an all-sky camera. This guide takes\n"
        "you from a bare Pi to the first nightly forecast.\n\n"
        "## Mount the camera\n\n"
        "Mount the camera facing north, level, away from street lights and the\n"
        "warm air of a chimney. A dew heater keeps the dome clear on humid nights.\n\n"
        "## Install\n\n"
        "Install Python 3.10 or later, then `pip install -e .` in the checkout.\n"
        "Copy `data/config.json`, set your station's latitude and longitude, and\n"
        "run `aurora --nights 3` once by hand to check that frames arrive.\n\n"
        "## Run every night\n\n"
        "Add a cron entry that runs `aurora` at sunset. Frames older than thirty\n"
        "days are removed automatically; the forecasts are kept.\n"),
    "docs/camera-options.md": (
        "# Camera options\n\n"
        "| Model | Sensor | Field of view | Price |\n"
        "|---|---|---|---|\n"
        "| AllSky-340 | IMX462 | 180° | $420 |\n"
        "| SkyEye 2 | IMX585 | 150° | $690 |\n"
        "| Pi HQ + fisheye | IMX477 | 185° | $160 |\n\n"
        "We use the AllSky-340: the best low-light response for the price.\n"),
    "docs/faq.md": (
        "# FAQ\n\n"
        "**Does it work in the southern hemisphere?** Yes: set a negative latitude.\n\n"
        "**Can it run without a network?** Yes, forecasts are computed locally.\n"),
    "docs/glossary.md": (
        "# Glossary\n\n"
        "| Term | Meaning |\n|---|---|\n"
        "| Seeing | Steadiness of the air |\n"
        "| Transparency | Clarity of the air |\n"
        "| Frame | One exposure from the camera |\n"),
    "docs/meetings/2026-09-14.md": (
        "# Meeting 2026-09-14\n\n- Agreed to try the SkyEye 2 for a month.\n"
        "- Moon phase weighting stays at 0.3 for now.\n"),
    "docs/meetings/2026-10-05.md": (
        "# Meeting 2026-10-05\n\n"
        "| Owner | Task | Due | Status |\n|---|---|---|---|\n"
        "| Aki | Dew heater wiring | 10/12 | done |\n"
        "| Ben | Frame storage on S3 | 10/20 | in progress |\n"
        "| Chen | Cloud model retrain | 10/31 | not started |\n"),
    "docs/meetings/2026-10-19.md": (
        "# Meeting 2026-10-19\n\n- S3 storage slipped a week.\n"
        "- Orionids night was clear: good test data.\n"),
    "docs/research/moon-phase.md": (
        "# Moon phase and sky brightness\n\n"
        "| Phase | Illumination | Sky brightness (mag/arcsec²) |\n|---|---|---|\n"
        "| New | 0% | 21.8 |\n| First quarter | 50% | 20.9 |\n| Full | 100% | 19.4 |\n\n"
        "A full moon costs about two magnitudes of limiting brightness.\n"),
    "docs/research/cloud-models.md": (
        "# Cloud models\n\nThe threshold model misreads thin cirrus as clear sky.\n"
        "A small CNN trained on 4,000 labelled frames halves the error.\n"),
    "docs/research/sites.md": (
        "# Candidate sites\n\n"
        "| Site | Altitude | Bortle | Clear nights / year | Drive |\n"
        "|---|---|---|---|---|\n"
        "| Mauna Kea | 4,207 m | 1 | 280 | 2 h |\n"
        "| Haleakalā | 3,055 m | 2 | 250 | 3 h |\n"
        "| Waimea | 814 m | 4 | 190 | 30 min |\n"),
    "docs/changelog.md": (
        "# Changelog\n\n## 0.4.0\n\n- Moon phase in the score.\n\n"
        "## 0.3.0\n\n- Nightly reports in Markdown.\n"),
}
for name, text in notes.items():
    p = aurora / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
# A few nightly reports carry an hourly table (four columns), one a
# two-column summary.
for day in (3, 9, 21):
    p = aurora / f"reports/2026-10/forecast-2026-10-{day:02d}.md"
    p.write_text(p.read_text(encoding="utf-8") + (
        "\n| Hour | Cloud | Moon | Score |\n|---|---|---|---|\n"
        "| 21:00 | 0.10 | 0.20 | 0.72 |\n| 00:00 | 0.05 | 0.35 | 0.70 |\n"
        "| 03:00 | 0.20 | 0.40 | 0.58 |\n"), encoding="utf-8")
p = aurora / "reports/2026-10/forecast-2026-10-15.md"
p.write_text(p.read_text(encoding="utf-8")
             + "\n| Best hour | Score |\n|---|---|\n| 01:00 | 0.81 |\n", encoding="utf-8")

# Photos across three months, for "sort by month".
import ast  # noqa: E402
_src = (Path(__file__).resolve().parent / "prep_home.py").read_text(encoding="utf-8")
_sky = next(n for n in ast.parse(_src).body if isinstance(n, ast.FunctionDef) and n.name == "sky")
_ns = {}
exec("import math, random\nfrom PIL import Image, ImageChops, ImageDraw, ImageFilter\n"
     + ast.get_source_segment(_src, _sky), _ns)
photos = aurora / "photos"
photos.mkdir(parents=True)
dates = ["2026-08-11", "2026-08-12", "2026-08-27", "2026-09-05", "2026-09-19",
         "2026-09-22", "2026-10-03", "2026-10-09", "2026-10-21"]
for i, d in enumerate(dates):
    _ns["sky"](photos / f"night-{d}.jpg", i)
# Three portrait shots, so tiling the photos is not just a grid.
from PIL import Image  # noqa: E402
for i, d in enumerate(["2026-10-25", "2026-10-28", "2026-10-30"]):
    tmp = photos / f"night-{d}.jpg"
    _ns["sky"](tmp, 20 + i)
    im = Image.open(tmp)
    im.crop((500, 0, 1140, 1000)).save(tmp, quality=88)

xefm = out / ".xefm"
xefm.mkdir()
config = (Path("xefm") / "_config.py").read_text(encoding="utf-8")
config = config.replace("    CONFIRM_COPY = True", "    CONFIRM_COPY = False")
config, n = re.subn(
    r"    AGENTS = \[\n(?:        .*\n)+?    \]\n",
    "    AGENTS = [\n"
    "        {'name': 'Claude Code', 'preset': 'claude-code',\n"
    "         'command': ['/Users/admin/.local/bin/claude', '--model', 'sonnet']},\n"
    "    ]\n", config)
assert n == 1
config = config.replace('    AGENT_RULES = ""',
                        '    AGENT_RULES = "Answer in English, in a few short lines."')
config, n = re.subn(
    r"    AGENT_PROMPTS = \{\n(?:        .*\n)*?    \}\n",
    "    AGENT_PROMPTS = {\n"
    "        'Summarize': 'Summarize these files, a few lines each.',\n"
    "        'Sort photos by month':\n"
    "            'Move these photos into folders named YYYY-MM, by the date in their names.',\n"
    "        'Explain this folder': 'What is this folder for? Look around and tell me.',\n"
    "    }\n", config)
assert n == 1
# The Japanese video (PREP_LANG=ja): the interface, the answers and the saved
# requests in Japanese.
import os  # noqa: E402
if os.environ.get("PREP_LANG") == "ja":
    config, n = re.subn(r"    LANGUAGE = 'auto'", "    LANGUAGE = 'ja'", config)
    assert n == 1
    config = config.replace('"Answer in English, in a few short lines."',
                            '"日本語で、短く数行で答えて。"')
    config = config.replace(
        "        'Summarize': 'Summarize these files, a few lines each.',\n"
        "        'Sort photos by month':\n"
        "            'Move these photos into folders named YYYY-MM, by the date in their names.',\n"
        "        'Explain this folder': 'What is this folder for? Look around and tell me.',\n",
        "        '要約': 'これらのファイルを、それぞれ数行で要約して。',\n"
        "        '写真を月ごとに整理': '写真を、名前の日付で YYYY-MM という名前のフォルダーに移動して。',\n"
        "        'このフォルダーの説明': 'このフォルダーは何のため？中を見て教えて。',\n")
    assert "'要約'" in config
(xefm / "config.py").write_text(config, encoding="utf-8")
(xefm / "tools").mkdir()
# A skill written in an earlier take (copied out of the VM), for the takes
# that use it: PREP_SKILLS=temp/gui-demo/skills-saved.
import os  # noqa: E402
if os.environ.get("PREP_SKILLS"):
    shutil.copytree(os.environ["PREP_SKILLS"], xefm / "skills")

st = StateManager(xefm / "state.db")
st.set_state("tips.enabled", False)
st.set_state("keymap.preset", "afx")
st.set_state("theme", theme)
st.set_state("pane.left", {"path": "/Users/admin/projects/aurora", "sort_mode": "name"})
st.set_state("pane.right", {"path": os.environ.get("PREP_RIGHT", "/Users/admin/projects/aurora-backup"),
                            "sort_mode": "name"})
st.close() if hasattr(st, "close") else None
print("ok", out, theme)
