# XeFM Makefile

.PHONY: api-snapshot api-compat release-review check-docs check-locales fix-docs skill-zip skill-references release-skill qa help banner run run-gui run-web run-linux run-linux-musl run-linux-shell linux-musl-image test test-quick test-linux test-linux-musl test-vm run-vm shell-vm release-test clean clean-python install uninstall dev-install lint format demo build publish-testpypi tag release-github release-whl release-macos-dmg release-android-apk release-shader-bundle release-windows-zip release-status icons icons-check shader-bundle android-app android-apk android-install android-demo-files clean-android macos-app clean-macos macos-refresh-icon macos-dmg install-macos-dmg uninstall-macos-dmg windows-toolchain windows-app clean-windows clean-windows-cache windows-zip install-windows-zip uninstall-windows-zip windows-msix windows-msixbundle install-windows-msix uninstall-windows-msix install-config keymap-reset venv clean-venv check-venv install-puikit

# Python interpreter selection
# All Python is run through the project virtual environment (.venv). There is no
# fallback to a system python3 - run 'make venv' first to create the environment.
# An absolute path is used so targets that change directories still resolve the
# same interpreter.
# venv layout differs by platform: POSIX uses .venv/bin/, Windows uses .venv/Scripts/.
# Detected via `uname -s` rather than $(OS) - MSYS2/Git-Bash make does not
# reliably inherit the Windows OS environment variable.
UNAME_S := $(shell uname -s 2>/dev/null)
ifneq (,$(findstring MINGW,$(UNAME_S))$(findstring MSYS,$(UNAME_S))$(findstring CYGWIN,$(UNAME_S)))
VENV_BINDIR := Scripts
PYTHON := $(abspath .venv/$(VENV_BINDIR)/python.exe)
else
VENV_BINDIR := bin
PYTHON := $(abspath .venv/$(VENV_BINDIR)/python)
endif
PIP := $(PYTHON) -m pip

# --- Windows: stop when the Windows environment did not reach make ------------
# Git Bash (Git for Windows' own msys) starting MSYS2's make hands it almost
# none of the Windows environment. Two programs then take the current directory
# for the folder a variable should have named: gh writes .local/, and `py`
# (%LocalAppData%\Python) installs a whole Python into the checkout and points
# the user's registry entries and Start menu at it, dropping the others'
# (it happened in puikit on 2026-11-24).
ifneq (,$(findstring MINGW,$(UNAME_S))$(findstring MSYS,$(UNAME_S))$(findstring CYGWIN,$(UNAME_S)))
ifeq ($(LOCALAPPDATA),)
$(error On Windows, run make from PowerShell, cmd or an MSYS2 shell, not from Git Bash. The Windows environment did not reach make (LOCALAPPDATA is empty))
endif
endif

# `py` never downloads a Python for a make target: not having one is an error.
export PYTHON_MANAGER_AUTOMATIC_INSTALL := false

# --- The home directory XeFM itself reads -------------------------------------
# `~` in a recipe is the shell's $HOME, which on Windows is not where XeFM keeps
# its configuration. XeFM asks Python for Path.home(), i.e. USERPROFILE
# (C:\Users\craft), while MSYS2's sh answers /home/craft from its own passwd --
# a directory that need not exist ("mkdir: cannot create directory '/home'" is
# where `make install-config` stopped). Derive the path from USERPROFILE
# instead, in the POSIX form the sh running the recipe expects, and use it in
# place of `~`.
ifneq (,$(findstring MINGW,$(UNAME_S))$(findstring MSYS,$(UNAME_S))$(findstring CYGWIN,$(UNAME_S)))
XEFM_HOME := $(shell cygpath -u "$(USERPROFILE)" 2>/dev/null)
endif
ifeq ($(XEFM_HOME),)
XEFM_HOME := $(HOME)
endif

# --- PuiKit source: PyPI by default, local editable checkout on opt-in ---------
# PuiKit is released on PyPI, so `make venv` installs it from there by default.
# To develop against a local PuiKit checkout, set PUIKIT_DIR to its path — PuiKit
# is then installed *editable* from there (live edits, no reinstall). Declare it
# once, persistently, without editing this file, in either way:
#   * Makefile.local (gitignored):   PUIKIT_DIR = ../puikit
#   * or your environment:           export PUIKIT_DIR=../puikit
# venv / install / dev-install then honour it. On demand, `make install-puikit`
# (re)installs PuiKit into an existing .venv from whichever source PUIKIT_DIR
# selects right now — set it for editable, unset for the released PyPI build.
-include Makefile.local
PUIKIT_DIR ?=

help:
	@echo "XeFM - a dual-pane file manager for the desktop and the terminal"
	@echo ""
	@echo "Using Python: $(PYTHON)"
	@echo "(run 'make venv' first if .venv does not exist)"
	@echo ""
	@echo "Available commands:"
	@echo "  venv           - Create .venv on the latest python3 in PATH (free-threaded when there is one; FREE_THREADED=0 for the regular build), with runtime + test deps"
	@echo "  clean-venv     - Remove the .venv directory"
	@echo "  install-puikit - (Re)install PuiKit: editable if PUIKIT_DIR set, else from PyPI"
	@echo "  run            - Run XeFM (terminal); LEFT=/RIGHT= set startup dirs"
	@echo "  run-gui        - Run XeFM in a native macOS GUI window"
	@echo "  run-web        - Run XeFM in a web browser (web backend)"
	@echo "  run-linux      - Run XeFM's TUI on Linux in Docker (glibc), interactively"
	@echo "  run-linux-musl - The same on musl (Alpine)"
	@echo "  run-linux-shell- A shell in the glibc container, on the stage"
	@echo "  test           - Run all tests"
	@echo "  test-quick     - Run quick verification tests"
	@echo "  test-linux     - Run all tests on Linux in Docker (glibc/Debian)"
	@echo "  test-linux-musl- Check libarchive is found on musl (Alpine), and that"
	@echo "                   its absence degrades cleanly"
	@echo "  test-vm        - Run all tests in a guest (GUEST=qa-mac|qa-win|qa-linux[-floor],"
	@echo "                   ARGS= for pytest, PACKAGES=pypi for ours from PyPI)"
	@echo "  run-vm         - Start a VM with XeFM launchers on its desktop (GUEST=alias)"
	@echo "  shell-vm       - A shell in a guest, on the stage (GUEST=alias)"
	@echo "  release-test   - What a release is tested on: --host-only here, the suite"
	@echo "                   in every guest on PyPI packages, the musl probe"
	@echo "  clean          - Remove every rebuildable artifact (keeps .venv + the"
	@echo "                   Windows download cache; it names both when it finishes)"
	@echo "  clean-python   - Just the source tree: build/, dist/, egg-info, pyc, pytest"
	@echo "  install        - Install XeFM"
	@echo "  uninstall      - Uninstall XeFM"
	@echo "  dev-install    - Install in development mode"
	@echo "  install-config - Copy default config to ~/.xefm/config.py (overwrites existing)"
	@echo "  keymap-reset   - Forget the chosen keymap preset; the next launch asks again"
	@echo "  lint           - Run code linting"
	@echo "  api-snapshot   - Regenerate test/data/api_snapshot.txt (refuses a breaking"
	@echo "                   change to the stable API unless API_VERSION was bumped)"
	@echo "  api-compat     - Check every package in xefm-extensions against this tree"
	@echo "  release-review - Review the last tag..origin/main against the core's rules"
	@echo "  check-docs    - Check the Japanese doc translations (missing, stale, links)"
	@echo "  check-locales - Check the UI catalogs in xefm/locales (undefined, untranslated, stale; STRICT=1 fails on any)"
	@echo "  fix-docs       - Point translations' links at other translations, then check"
	@echo "  format         - Format code"
	@echo ""
	@echo "Release (one target per artifact; run in this order):"
	@echo "  tag VERSION=x.y.z  - Bump __version__, commit, tag, push (no publishing)"
	@echo "  release-github     - Open the GitHub Release at that tag (attaches the agent skill zip)"
	@echo "  skill-zip          - Build dist/xefm-<version>-skill.zip (AI-agent skill; +dev.g<sha> off the tag)"
	@echo "  skill-references   - Regenerate the skill's generated references (actions, config template)"
	@echo "  qa                 - quality-loop: every scenario against the skill (SCENARIO=name for one)"
	@echo "  release-whl        - Upload sdist + wheel to PyPI, and to the Release"
	@echo "  release-macos-dmg  - (on macOS)   attach XeFM-<ver>-macos.dmg to the Release"
	@echo "  release-android-apk - (on macOS)  attach XeFM-<ver>-android.apk to the Release"
	@echo "  release-shader-bundle - (on macOS) attach the Windows packages' shaders (HLSL)"
	@echo "  release-windows-zip- (on Windows) attach the -win-x64 and -win-arm64 zips to the Release"
	@echo "  release-windows-msix - (on Windows) submit the x64+arm64 .msixbundle to the Microsoft Store"
	@echo "  release-status     - Show which artifacts have landed so far"
	@echo ""
	@echo "  The three release-<artifact> targets are independent and re-runnable,"
	@echo "  in any order, on their own machine. Supporting targets:"
	@echo "  build            - Build the sdist + wheel into dist/ (installs build/twine as needed)"
	@echo "  publish-testpypi - Rehearsal: upload dist/* to TestPyPI ([testpypi] token in ~/.pypirc)"
	@echo ""
	@echo "  PuiKit installs from PyPI by default. To develop against a local"
	@echo "  editable checkout, set PUIKIT_DIR (Makefile.local / env / CLI),"
	@echo "  e.g. PUIKIT_DIR=../puikit."
	@echo ""
	@echo "App Icons (macOS-only; the generated assets are committed):"
	@echo "  icons             - Regenerate icon assets from tools/icon/*.svg"
	@echo "  icons-check       - Verify the committed icon assets match the SVG masters"
	@echo "  banner            - Render doc/images/banner.svg to the GitHub Pages JPEGs (needs Chrome)"
	@echo ""
	@echo "macOS App Bundle:"
	@echo "  shader-bundle       - Precompile the graph background scenes (Earth)"
	@echo "  android-app         - Build the XeFM Pocket APK (android_app/README.md)"
	@echo "  android-install     - Install that APK on a device (ANDROID_SERIAL=... with several)"
	@echo "  android-apk         - Build the signed release APK a release attaches"
	@echo "  android-demo-files  - Copy test/demo files to a device's Documents/XeFM-Demo"
	@echo "  clean-android       - Remove android_app/build/ and Gradle's caches there"
	@echo "  macos-app           - Build native macOS application bundle"
	@echo "  clean-macos         - Remove macos_app/build/ (the .app AND the DMG)"
	@echo "  macos-refresh-icon  - Refresh macOS icon cache (after icon changes)"
	@echo "  macos-dmg           - Create DMG installer for distribution"
	@echo "  install-macos-dmg   - Install XeFM.app from that DMG to /Applications"
	@echo "                        (MACOS_INSTALL_DIR=~/Applications to install per-user)"
	@echo "  uninstall-macos-dmg - Remove that installed XeFM.app"
	@echo ""
	@echo "Windows App Bundle:"
	@echo "  windows-toolchain      - Install the MSVC compiler + Windows SDK with winget"
	@echo "  windows-app            - Build self-contained Windows application bundle"
	@echo "                           (ARCH=x64|arm64 for this and the targets below; default: this machine's)"
	@echo "  clean-windows          - Remove windows_app/build/ (bundle, zip, .msix) + tiles"
	@echo "  clean-windows-cache    - Remove the downloaded CPython embeddable zips"
	@echo "  windows-zip            - Build the bundle and zip it for distribution"
	@echo "  install-windows-zip    - Install from that zip to %LOCALAPPDATA%\\\\Programs\\\\XeFM"
	@echo "                           (WINDOWS_INSTALL_DIR=... to install elsewhere)"
	@echo "  uninstall-windows-zip  - Remove that installed bundle"
	@echo "  windows-msix           - Package the bundle as an unsigned MSIX (Store submission;"
	@echo "                           SIGN=1 to self-sign for local testing instead)"
	@echo "  install-windows-msix   - Pack + self-sign, trust cert (elevates), install per-user"
	@echo "  uninstall-windows-msix - Remove the MSIX package + throwaway signing cert"
	@echo "  windows-msixbundle     - x64 + arm64 in one .msixbundle (what the Store gets)"
	@echo ""
	@echo "Examples:"
	@echo "  make run                        # Run XeFM in the terminal"
	@echo "  make run-gui                    # Run XeFM in a macOS GUI window"
	@echo "  make run-web                    # Run XeFM in a web browser"
	@echo "  make run LEFT=./xefm RIGHT=./doc # Run with custom startup directories"
	@echo "  make install-config             # Install/update user config file"
	@echo "  make macos-app                  # Build macOS app bundle"
	@echo "  make macos-dmg                  # Create DMG installer"
	@echo "  make tag VERSION=1.0.1          # Bump the version, commit, tag and push"
	@echo "  make release-github             # Open the GitHub Release for that tag"
	@echo "  make release-whl                # Publish its sdist + wheel to PyPI"
	@echo "  make release-macos-dmg          # Upload the DMG to the GitHub Release"
	@echo "  make release-windows-zip        # Upload the Windows zips to the GitHub Release"
	@echo "  make release-windows-msix       # Submit the MSIX bundle to the Microsoft Store"

# The desktop apps ship a free-threaded Python (GIL off): macos_app/build.sh
# bundles the framework .venv was made from, and windows_app/build.ps1 refuses a
# venv that is not free-threaded, so the newest Python's
# free-threaded build (python3.NNt) wins over its regular one when both are
# installed. FREE_THREADED=0 picks the regular build. Between two of the same
# kind, a macOS framework build (python.org's) wins over a standalone one (uv's
# in ~/.local/bin), since the app bundles the framework.
FREE_THREADED ?= 1

venv:
	@if [ -d .venv ]; then \
		echo ".venv already exists. Run 'make clean-venv' first to recreate it."; \
		exit 1; \
	fi
ifneq (,$(findstring MINGW,$(UNAME_S))$(findstring MSYS,$(UNAME_S))$(findstring CYGWIN,$(UNAME_S)))
	@echo "Windows detected; using the 'py' launcher to create .venv..."
	@if ! command -v py >/dev/null 2>&1; then \
		echo "Error: 'py' launcher not found in PATH. Install Python from python.org first."; \
		exit 1; \
	fi
	# 'py' is called once, through cmd, only to learn the real interpreter's
	# path. Python's install manager puts 'py' in WindowsApps as an App
	# Execution Alias, and MSYS2's sh launching that alias directly never
	# returns: py prints its output and exits, and the shell keeps waiting.
	@best=$$(cmd //c py -c "import sys; print(sys.executable)" | tr -d '\r'); \
	if [ -z "$$best" ]; then \
		echo "Error: 'py' did not report a Python interpreter."; \
		exit 1; \
	fi; \
	if [ "$(FREE_THREADED)" != "0" ]; then \
		ver=$$("$$best" -c "import sys; print('%d.%d' % sys.version_info[:2])" | tr -d '\r'); \
		ft=$$(cmd //c py -$${ver}t -c "import sys; print(sys.executable)" 2>/dev/null | tr -d '\r'); \
		if [ -n "$$ft" ] && [ -x "$$ft" ]; then best=$$ft; \
		else echo "No free-threaded Python $$ver found; using the regular build"; \
			echo "  (install it with 'py install $${ver}t', then 'make clean-venv' and 'make venv')"; fi; \
	fi; \
	echo "Using $$best ($$("$$best" --version 2>&1)) to create .venv..."; \
	"$$best" -m venv .venv
else
	@echo "Searching for the latest python3 in PATH..."
	@best=""; best_key=0; \
	for dir in $$(echo "$$PATH" | tr ':' '\n'); do \
		for py in "$$dir"/python3.[0-9] "$$dir"/python3.[0-9][0-9] "$$dir"/python3.[0-9]t "$$dir"/python3.[0-9][0-9]t; do \
			[ -x "$$py" ] || continue; \
			key=$$("$$py" -c 'import sys, sysconfig; ft = bool(sysconfig.get_config_var("Py_GIL_DISABLED")); print(((sys.version_info[0]*100 + sys.version_info[1]) * 2 + (ft if "$(FREE_THREADED)" != "0" else 1 - ft)) * 2 + bool(sysconfig.get_config_var("PYTHONFRAMEWORK")))' 2>/dev/null) || continue; \
			if [ -n "$$key" ] && [ "$$key" -gt "$$best_key" ]; then \
				best_key=$$key; best="$$py"; \
			fi; \
		done; \
	done; \
	if [ -z "$$best" ]; then \
		if command -v python3 >/dev/null 2>&1; then \
			best=$$(command -v python3); \
			echo "No versioned python3.x found; falling back to python3"; \
		else \
			echo "Error: no python3 interpreter found in PATH"; \
			exit 1; \
		fi; \
	fi; \
	echo "Using $$best ($$($$best --version 2>&1)) to create .venv..."; \
	"$$best" -m venv .venv
endif
	@echo "Upgrading pip..."
	@.venv/$(VENV_BINDIR)/python -m pip install --upgrade pip
	@echo "Installing dependencies from requirements.txt..."
	@.venv/$(VENV_BINDIR)/python -m pip install -r requirements.txt
	@echo "Installing test dependencies from requirements-dev.txt..."
	@.venv/$(VENV_BINDIR)/python -m pip install -r requirements-dev.txt
	@$(MAKE) install-puikit
	@echo ""
	@echo ".venv created successfully with $$(.venv/$(VENV_BINDIR)/python --version 2>&1)"
	@echo "Run 'make run' to launch XeFM using the new environment."

# Install PuiKit into .venv from the source chosen by PUIKIT_DIR: a local editable
# checkout when PUIKIT_DIR is set (live edits, no reinstall), otherwise the
# released build from PyPI. Idempotent — skips the install when PuiKit is already
# present from the selected source. Run standalone to switch an existing .venv
# between the two; also run automatically by venv / install / dev-install.
install-puikit: check-venv
	@info=$$($(PIP) show puikit 2>/dev/null); \
	editloc=$$(echo "$$info" | sed -n 's/^Editable project location: //p'); \
	if [ -n "$(PUIKIT_DIR)" ]; then \
		if [ ! -d "$(PUIKIT_DIR)" ]; then \
			echo "Error: PuiKit not found at '$(PUIKIT_DIR)'. Set PUIKIT_DIR to your checkout."; \
			exit 1; \
		fi; \
		want=$$(cd "$(PUIKIT_DIR)" && pwd -P); \
		have=""; \
		[ -n "$$editloc" ] && [ -d "$$editloc" ] && have=$$(cd "$$editloc" && pwd -P); \
		if [ -n "$$have" ] && [ "$$have" = "$$want" ]; then \
			echo "PuiKit already editable from $$want; skipping."; \
		else \
			echo "Installing PuiKit (editable) from $(PUIKIT_DIR)..."; \
			$(PIP) install -e "$(PUIKIT_DIR)"; \
		fi; \
	else \
		if [ -n "$$info" ] && [ -z "$$editloc" ]; then \
			echo "PuiKit already installed from PyPI; skipping."; \
		else \
			echo "Installing PuiKit from PyPI..."; \
			$(PIP) install --force-reinstall --no-deps "$$(grep -o '^puikit[^ #]*' requirements.txt)"; \
		fi; \
	fi
	@# libghostty-vt for XeFM's terminal, into the editable checkout's puikit/_bin/
	@# (gitignored there): the release that checkout's _ghostty.py declares,
	@# hash-checked, and left alone when it is already in place. A PuiKit from
	@# PyPI carries none, so XeFM run that way has no terminal in the desktop app.
	@# Not fatal: without it XeFM still runs, just without that terminal.
	@if [ -n "$(PUIKIT_DIR)" ] && [ -f "$(PUIKIT_DIR)/scripts/fetch_libghostty.py" ]; then \
		$(PYTHON) "$(PUIKIT_DIR)/scripts/fetch_libghostty.py" \
			|| echo "Warning: libghostty-vt not fetched; the desktop app will have no terminal."; \
	fi

clean-venv:
	@echo "Removing .venv..."
	@rm -rf .venv
	@echo ".venv removed"

# Guard target: ensure the virtual environment exists before running any
# Python-based target. Fails with a clear message instead of falling back to
# system python.
check-venv:
	@if [ ! -x .venv/$(VENV_BINDIR)/python ]; then \
		echo "Error: .venv not found. Run 'make venv' to create it first."; \
		exit 1; \
	fi

# Run XeFM (PuiKit). Optional startup directories: make run LEFT=./xefm RIGHT=./doc
# ``python -m`` puts the working directory on sys.path, so the repo-root ``xefm``
# package resolves straight from the checkout — no install, no PYTHONPATH.
PUIKIT_DIRS := $(if $(LEFT),--left $(LEFT)) $(if $(RIGHT),--right $(RIGHT))

run: check-venv
	@echo "Running XeFM (terminal)..."
	@$(PYTHON) -m xefm $(PUIKIT_DIRS)

run-gui: check-venv
	@echo "Running XeFM (macOS GUI)..."
	@$(PYTHON) -m xefm --backend gui $(PUIKIT_DIRS)

run-web: check-venv
	@echo "Running XeFM (web backend — opens a browser tab)..."
	@$(PYTHON) -m xefm --backend web $(PUIKIT_DIRS)

# Run from the repo root so ``python -m pytest`` puts it on sys.path and the
# ``xefm`` package resolves. The per-file fallback runs scripts directly (which
# puts test/ on the path instead), so that one still needs PYTHONPATH.
test: check-venv
	@echo "Running XeFM tests..."
	@$(PYTHON) -m pytest test -v || echo "pytest not available, running individual tests..."
	@cd test && for test in test_*.py; do echo "Running $$test..."; PYTHONPATH=.. $(PYTHON) "$$test" || exit 1; done

# The public API, held still (#713). test/test_api_snapshot.py fails on any
# difference from the snapshot; regenerating it is the deliberate step, and is
# refused for a breaking change to the stable part unless API_VERSION moved.
# api-compat runs the real extensions' check and tests against this tree,
# using ../xefm-extensions or a clone in temp/.
api-snapshot: check-venv
	PYTHONPATH=. $(PYTHON) tools/api_snapshot.py --write

api-compat: check-venv
	PYTHONPATH=. $(PYTHON) tools/api_compat.py

# What is about to ship, against the core's rules (#697): the mechanical ones
# as findings, the judgment ones as pointers (CLAUDE.md, "What belongs in the
# core"). Reports only; the xefm-release skill runs it before tagging.
release-review: check-venv
	git fetch -q origin
	PYTHONPATH=. $(PYTHON) tools/release_review.py $(ARGS)

# The Japanese translations of README.md and doc/*.md (#728): missing, stale,
# or linking to an English page that has a translation. See
# doc/dev/TRANSLATION.md.
check-docs: check-venv
	$(PYTHON) tools/check_translations.py

check-locales: check-venv
	PYTHONPATH=. $(PYTHON) tools/check_locales.py $(if $(STRICT),--strict)

fix-docs: check-venv
	$(PYTHON) tools/check_translations.py --fix

# --- Guests: the suite and hand checks off this machine ----------------------
#
# One path for every platform (#842): quality-loop's guests
# (~/.config/quality-loop/guests.toml) - qa-mac a Tart clone, qa-win a VMware
# snapshot, qa-linux a Docker container (python:3.15-slim; no table needed),
# qa-linux-floor another on requires-python's lower bound.
# Each run stages this working tree, installs the packages into a fresh venv
# and puts the guest away; see doc/dev/VM_TESTING_SYSTEM.md.
#
#   make test-vm GUEST=qa-win ARGS="test/test_x.py -k name"
#   make test-vm GUEST=qa-mac PACKAGES=pypi    # ours from PyPI, as a release runs
#   make run-vm GUEST=qa-mac                   # XeFM launchers on its desktop
#   make shell-vm GUEST=qa-linux               # a shell on the stage
#
# PACKAGES=local (the default) stages this checkout's PuiKit, doc-files,
# similar-files and quality-loop; pypi installs them as the requirements name
# them. A VM run passes --desktop, so the tests that take focus or change the
# clipboard run there and never here.
PACKAGES ?= local
GUEST_CHECK = @test -n "$(GUEST)" || { echo "GUEST= names the guest (qa-mac, qa-win, qa-linux, qa-linux-floor)"; exit 1; }

test-vm:
	$(GUEST_CHECK)
	@$(PYTHON) tools/vm.py test --packages $(PACKAGES) $(GUEST) $(ARGS)

run-vm:
	$(GUEST_CHECK)
	@$(PYTHON) tools/vm.py run --packages $(PACKAGES) $(GUEST)

shell-vm:
	$(GUEST_CHECK)
	@$(PYTHON) tools/vm.py shell --packages $(PACKAGES) $(GUEST)

# Linux is the qa-linux guest: the suite on glibc, and XeFM's TUI in this
# terminal on the stage's tree and an empty, writable /work.
test-linux:
	@$(MAKE) --no-print-directory test-vm GUEST=qa-linux

run-linux:
	@$(MAKE) --no-print-directory run-vm GUEST=qa-linux

run-linux-shell:
	@$(MAKE) --no-print-directory shell-vm GUEST=qa-linux

# musl exists solely to ask whether libarchive can be *found* - the one thing
# only it gets wrong - so it keeps an image of its own and a probe rather than
# the suite. The source is mounted read-only. See doc/dev/LINUX_TESTING_SYSTEM.md.
DOCKER ?= docker
LINUX_MUSL_IMAGE ?= xefm-test-linux-musl
DOCKER_RUN = $(DOCKER) run --rm -v "$(CURDIR):/src:ro"

linux-musl-image:
	@echo "Building the musl test image..."
	@$(DOCKER) build -q -f tools/docker/Dockerfile.musl -t $(LINUX_MUSL_IMAGE) . > /dev/null

test-linux-musl: linux-musl-image
	@echo "With libarchive installed:"
	@$(DOCKER_RUN) $(LINUX_MUSL_IMAGE)
	@echo ""
	@echo "With libarchive removed:"
	@$(DOCKER_RUN) $(LINUX_MUSL_IMAGE) sh -c \
		"apk del libarchive > /dev/null 2>&1; \
		 python tools/docker/probe_libarchive.py --expect-absent"

# --init so Ctrl-C reaches XeFM rather than PID 1, and TERM carried through
# because a TUI under the wrong terminfo tells you nothing about the TUI.
run-linux-musl: linux-musl-image
	@echo "XeFM's TUI on Linux, musl (/src is read-only; /work is not)..."
	@$(DOCKER) run --rm -it --init \
		-e TERM="$${TERM:-xterm-256color}" -e COLORTERM="$${COLORTERM}" \
		-v "$(CURDIR):/src:ro" $(LINUX_MUSL_IMAGE) \
		sh -c 'mkdir -p /work && exec python -m xefm --left /src --right /work'

# --- release-test: what a release is tested on (#842) ------------------------
# The host runs only the tests of its own tooling (--host-only: what stages a
# guest, what reviews a release); the suite runs in every guest on our
# packages as PyPI has them - what a user's pip installs - and musl's
# libarchive probe. Tart, Docker and the probe run side by side, then the
# VMware guest (qa-win, 16 GB) alone (tools/release_test.py);
# RELEASE_TEST_JOBS=1 runs them one after another.
RELEASE_GUESTS ?= qa-mac qa-win qa-linux qa-linux-floor
RELEASE_TEST_JOBS ?= 0

release-test: check-venv
	$(PYTHON) -m pytest test --host-only
	@$(PYTHON) tools/release_test.py --jobs $(RELEASE_TEST_JOBS) $(RELEASE_GUESTS)
	@echo "release-test: passed on the host's tooling and in $(RELEASE_GUESTS) ✓"

test-quick: check-venv
	@echo "Running quick verification tests..."
	@cd test && PYTHONPATH=.. $(PYTHON) test_cursor_movement.py
	@cd test && PYTHONPATH=.. $(PYTHON) test_delete_feature.py
	@cd test && PYTHONPATH=.. $(PYTHON) test_integration.py

# --- Cleaning -----------------------------------------------------------------
# One clean target per AREA of the tree, plus `clean` to sweep the disposable
# ones together:
#
#   clean-python        the source tree      build/, dist/, *.egg-info,
#                                            __pycache__/*.pyc, .pytest_cache/,
#                                            .coverage
#   clean-macos         macos_app/build/     the .app AND the DMG
#   clean-windows       windows_app/         build/ (bundle, zip, .msix, certs)
#                                            + the generated MSIX tiles
#   clean-venv          .venv/               EXCLUDED from `clean`
#   clean-windows-cache windows_app/.cache/  EXCLUDED from `clean`
#
# `clean` runs the first three: everything they remove is rebuilt from the
# checkout by a plain `make`. The last two are excluded because restoring them
# needs the NETWORK — a venv install and a ~10MB CPython download — so losing
# them to a routine clean would be a nasty surprise. `clean` prints both, so
# "everything" is one command away and never a silent omission.
#
# Grouping is by area rather than one-cleaner-per-producing-target: splitting
# out .pytest_cache or the MSIX tiles as their own targets was more precision
# than anyone needs, and made the target list harder to read than the tree it
# describes.
#
# Hence clean-macos / clean-windows rather than clean-macos-app /
# clean-windows-app: they are NOT the inverse of macos-app / windows-app. Each
# platform's build/ holds the output of every target for that platform, so
# clean-macos also takes the DMG that macos-dmg wrote, and clean-windows also
# takes the zip and the .msix. Naming them after the app bundle claimed a
# symmetry that does not exist.
#
# Never cleaned by anything: Makefile.local, macos_app/signing.env and
# windows_app/store.env are gitignored *configuration*, not artifacts — losing
# them to a stray clean would cost real setup work.
clean: clean-python clean-macos clean-windows
	@echo ""
	@echo "Cleaned. Kept (each needs the network to restore — remove explicitly):"
	@echo "  .venv/                -> make clean-venv"
	@echo "  windows_app/.cache/   -> make clean-windows-cache"

# Everything the Python toolchain leaves in the source tree: the sdist/wheel
# outputs `make build` writes, bytecode caches, and what pytest leaves behind.
# (.coverage is gitignored but nothing here writes it — it appears when you run
# pytest-cov by hand, so it is removed if present rather than assumed.)
#
# The prunes are the point of the find calls: .venv's caches belong to
# clean-venv, and the built bundles ship *deliberately* pre-compiled bytecode
# (macos_app/build.sh and build.ps1 both compile ahead of time, and the Windows
# launcher runs with write_bytecode = 0), so sweeping those would quietly
# degrade a finished artifact rather than clean anything.
clean-python:
	@echo "Cleaning Python build, bytecode and test artifacts..."
	@rm -rf build/ dist/ .pytest_cache .coverage
	@rm -f README.pypi.md
	@find . -path ./.venv -prune -o -type d -name "*.egg-info" -prune -exec rm -rf {} + 2>/dev/null || true
	@find . \( -path ./.venv -o -path ./macos_app/build -o -path ./windows_app/build \) -prune -o \
		-type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
	@find . \( -path ./.venv -o -path ./macos_app/build -o -path ./windows_app/build \) -prune -o \
		-type f \( -name "*.pyc" -o -name "*.pyo" \) -delete 2>/dev/null || true
	@echo "Python artifacts removed"

install: check-venv install-puikit
	@echo "Installing XeFM..."
	@$(PIP) install .

uninstall: check-venv
	@echo "Uninstalling XeFM..."
	@$(PIP) uninstall -y xefm
	@echo "Uninstalling PuiKit..."
	@$(PIP) uninstall -y puikit

dev-install: check-venv install-puikit
	@echo "Installing XeFM in development mode..."
	@$(PIP) install -e .

install-config:
	@echo "Installing default configuration to $(XEFM_HOME)/.xefm/config.py..."
	@mkdir -p "$(XEFM_HOME)/.xefm"
	@if [ -f "$(XEFM_HOME)/.xefm/config.py" ]; then \
		echo "Warning: $(XEFM_HOME)/.xefm/config.py already exists"; \
		echo "This will overwrite your existing configuration!"; \
		read -p "Continue? [y/N] " confirm; \
		if [ "$${confirm}" = "y" ] || [ "$${confirm}" = "Y" ]; then \
			cp xefm/_config.py "$(XEFM_HOME)/.xefm/config.py"; \
			echo "Configuration installed successfully"; \
			echo "Your old config has been overwritten"; \
		else \
			echo "Installation cancelled"; \
			exit 1; \
		fi; \
	else \
		cp xefm/_config.py "$(XEFM_HOME)/.xefm/config.py"; \
		echo "Configuration installed successfully"; \
	fi

# Keymap preset state (#597), for hand-checking the launch that asks for a
# preset without moving ~/.xefm aside. Quit XeFM first. Python's sqlite3
# rather than the sqlite3 CLI, which a Windows box may not have.
KEYMAP_STATE_DB := $(XEFM_HOME)/.xefm/state.db

keymap-reset: check-venv
	@$(PYTHON) -c "import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute(\"DELETE FROM app_state WHERE key IN ('keymap.preset', 'keymap.ask')\"); c.commit()" "$(KEYMAP_STATE_DB)"
	@echo "Keymap preset forgotten; the next launch asks for one"

lint: check-venv
	@echo "Running linting..."
	@$(PYTHON) -m flake8 xefm/ --max-line-length=120 --ignore=E501,W503 || echo "flake8 not available"
	@$(PYTHON) -m pylint xefm/ || echo "pylint not available"

format: check-venv
	@echo "Formatting code..."
	@$(PYTHON) -m black xefm/ --line-length=120 || echo "black not available"
	@$(PYTHON) -m isort xefm/ || echo "isort not available"

demo: check-venv
	@echo "Running XeFM demo..."
	@cd test && $(PYTHON) demo_delete_feature.py

# ============================================================================
# Packaging / Release Targets
# ============================================================================
# Releasing is one target per artifact, each independently runnable:
#
#   make tag VERSION=x.y.z     any machine  bump __version__, commit, tag, push
#   make release-github        any machine  open the GitHub Release at that tag
#                                           (and attach the AI-agent skill zip)
#   make release-whl           any machine  sdist + wheel -> PyPI (+ the Release)
#   make release-macos-dmg     macOS        XeFM-<ver>-macos.dmg  -> the Release
#   make release-windows-zip   Windows      XeFM-<ver>-win-x64.zip, -win-arm64.zip -> the Release
#   make release-windows-msix  Windows      XeFM-<ver>.0.msixbundle -> the Microsoft Store
#   make release-status        any machine  what has landed so far
#
# Order matters only twice: `tag` first (everything else names the tag it
# creates), then `release-github` (the three release-<artifact> targets upload
# into the Release it opens). Those three are peers — they run in any order, on
# their own machine, minutes or days later, because the artifacts build on
# three different platforms and no one machine can produce them all. Each one
# builds its artifact if it is missing, re-checks the preconditions, and
# uploads with --clobber, so re-running any of them is safe.
#
# release-windows-msix is the odd one out: it publishes to the Microsoft Store,
# not the GitHub Release, so it needs no `release-github` — and it always
# repacks rather than reusing an existing .msix, since the Store rejects a
# resubmitted package version anyway (each submission must be strictly higher).
#
# The version's single source of truth is xefm/__init__.py's __version__;
# pyproject.toml derives it (dynamic version = attr), `xefm --version`
# re-exports it, and the macOS/Windows bundle builders extract that same
# literal. XEFM_VERSION below reads it the same way, so every release-* target
# acts on the release the checkout is actually on — only `tag` takes a
# VERSION=. Override it on the others to target a different release (e.g.
# re-uploading an asset for an older tag).
XEFM_VERSION := $(if $(VERSION),$(VERSION),$(shell sed -nE 's/^__version__[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/p' xefm/__init__.py 2>/dev/null | head -1))

# Guards shared by the release-* targets, kept in one place so they cannot
# drift into checking different things. Used as $(call ...) inside a recipe;
# each expands to a single multi-line shell test.
#
# check_gh:             a resolvable version and a usable `gh`.
# check_release_exists: the above, plus the GitHub Release to upload into.
define check_gh
test -n "$(XEFM_VERSION)" || { echo "ERROR: could not determine version; pass VERSION=x.y.z"; exit 1; }; \
command -v gh >/dev/null 2>&1 || { echo "ERROR: 'gh' not found. Install the GitHub CLI first."; exit 1; }; \
gh auth status >/dev/null 2>&1 || { echo "ERROR: 'gh' is not authenticated. Run 'gh auth login'."; exit 1; }
endef

define check_release_exists
$(check_gh); \
gh release view v$(XEFM_VERSION) >/dev/null 2>&1 || { \
	echo "ERROR: GitHub Release v$(XEFM_VERSION) does not exist."; \
	echo "       Open it first with 'make release-github'."; \
	exit 1; \
}
endef

# --- tag: the one target that changes the version ---------------------------
# Usage: make tag VERSION=1.0.1
#
# Pure version + git work: bump __version__, commit, tag, push. It publishes
# nothing and needs no `gh` and no PyPI token — the release-* targets do the
# publishing, each with its own toolchain and credentials.
#
# bump_version.py rewrites the single __version__ line, which is why the commit
# stages __init__.py rather than pyproject.toml.
#
# release_preflight.py runs FIRST and aborts before any mutation if the tree is
# dirty, the version is stale, or the tag exists — so a failed precondition
# never leaves a half-cut release. release-test must pass before anything is
# built: the suite in every guest on our packages as PyPI has them (#842).
#
# `make build` runs before the pushes purely as a gate: it proves the sdist and
# wheel build and pass `twine check` while the tag is still local and
# retractable. It also leaves dist/ ready for `make release-whl`.
tag: check-venv
	@test -n "$(VERSION)" || { echo "ERROR: set VERSION, e.g. make tag VERSION=1.0.1"; exit 1; }
	$(PYTHON) tools/release_preflight.py "$(VERSION)"
	@$(MAKE) --no-print-directory check-locales STRICT=1
	@$(MAKE) --no-print-directory release-test
	$(PYTHON) tools/bump_version.py "$(VERSION)"
	git add xefm/__init__.py
	git commit -m "Releasing $(VERSION)"
	git tag -a v$(VERSION) -m "$(VERSION)"
	$(MAKE) build
	git push
	git push origin v$(VERSION)
	@echo ""
	@echo "Tagged $(VERSION): commit + tag v$(VERSION), both pushed ✓"
	@echo "Next:"
	@echo "  make release-github          # open the GitHub Release at v$(VERSION)"
	@echo "  make release-whl             # here:       sdist + wheel -> PyPI"
	@echo "  make release-macos-dmg       # on macOS:   XeFM-$(VERSION)-macos.dmg"
	@echo "  make release-android-apk     # on macOS:   XeFM-$(VERSION)-android.apk (preview)"
	@echo "  make release-shader-bundle   # on macOS:   XeFM-$(VERSION)-shaders-hlsl.zip (before Windows)"
	@echo "  make release-windows-zip     # on Windows: XeFM-$(VERSION)-win-x64.zip, -win-arm64.zip"
	@echo "  make release-windows-msix    # on Windows: submit the MSIX bundle to the Microsoft Store"

# --- release-github: open the Release the artifacts upload into -------------
# Reads the version from the checkout, so the usual path is `make tag` then
# `make release-github` with no arguments. --verify-tag refuses to invent a tag
# GitHub does not already have, which is why `tag` pushes it first.
#
# Idempotent on purpose: an existing Release is reported and left alone rather
# than erroring, so re-running the pipeline from the top costs nothing.
#
# A pre-release version (1.17.0rc1, 1.17.0b2, 1.17.0.dev1) opens the Release
# as a GitHub pre-release, so /releases/latest - the docs' download link, the
# agent skill's install lookup, the cask's livecheck - keeps pointing at the
# last stable release.
release-github:
	@$(call check_gh)
	@git ls-remote --exit-code --tags origin "v$(XEFM_VERSION)" >/dev/null 2>&1 || { \
		echo "ERROR: tag v$(XEFM_VERSION) is not on origin."; \
		echo "       Push it with 'make tag VERSION=$(XEFM_VERSION)' (or 'git push origin v$(XEFM_VERSION)')."; \
		exit 1; \
	}
	@if gh release view v$(XEFM_VERSION) >/dev/null 2>&1; then \
		echo "GitHub Release v$(XEFM_VERSION) already exists; leaving it as is."; \
	else \
		case "$(XEFM_VERSION)" in \
			*a[0-9]*|*b[0-9]*|*rc[0-9]*|*dev[0-9]*|*alpha*|*beta*) pre=--prerelease; kind="pre-release ";; \
			*) pre=; kind=;; \
		esac; \
		gh release create v$(XEFM_VERSION) --title "v$(XEFM_VERSION)" --generate-notes --verify-tag $$pre && \
		echo "Opened GitHub $${kind}Release v$(XEFM_VERSION) ✓"; \
	fi
	@$(MAKE) --no-print-directory release-skill

# --- The XeFM skill for AI agents --------------------------------------------
# A plain zip of xefm/skills/xefm/, for any Agent Skills client
# (doc/AGENT_SKILL_FEATURE.md). The asset name carries the version, since the
# skill describes that release's config and API (#639); the install doc has an
# agent resolve the latest tag first. Pure Python and platform-independent, so
# release-github attaches it itself — it is not a fourth artifact to remember.
# skill-zip names the zip after the version stamped inside it (#855): only a
# clean checkout at the tag writes $(SKILL_ZIP); anywhere else it writes
# dist/xefm-X.Y.Z+dev.g<sha>[.dirty]-skill.zip, which no release has.
SKILL_ZIP := dist/xefm-$(XEFM_VERSION)-skill.zip

skill-zip:
	@$(PYTHON) -c "from pathlib import Path; from xefm.extensions import write_skill_zip; Path('dist').mkdir(exist_ok=True); print('wrote', write_skill_zip(Path('dist')))"

# quality-loop: the scenarios in qa/scenarios, run against the skill. Each
# runs in a room holding the skill and nothing else, driven by
# `claude -p --restricted`, and an operator agent reports what it finds, citing
# qa/evidence.py. The run's `xefm` uses a home of its own (a temp directory):
# your ~/.xefm is never touched. See qa/run.py and doc/dev/AGENT_SKILL_CLEANROOM_SYSTEM.md.
#   make qa                            every scenario
#   make qa SCENARIO=reload_on_f12     one (SCENARIO="01 07" for several)
# In the background instead: .venv/bin/quality-loop run 01, then quality-loop watch.

# The skill's generated references: the action/key table (from the registry
# and the presets) and the config template (test_extension_skill checks both
# are current).
skill-references:
	PYTHONPATH=. $(PYTHON) tools/gen_skill_references.py

qa:
	$(PYTHON) -m quality_loop run --foreground $(SCENARIO) $(ARGS)

# The release's zip is removed first, so a zip an earlier build left in dist/
# cannot be uploaded in place of this one: from anything but a clean checkout
# at the tag, skill-zip writes a dev name and the upload stops here.
release-skill:
	@$(call check_release_exists)
	@rm -f "$(SKILL_ZIP)"
	@$(MAKE) --no-print-directory skill-zip
	@test -f "$(SKILL_ZIP)" || { echo "ERROR: $(SKILL_ZIP) was not built: the skill is a dev build. Run this from a clean checkout at v$(XEFM_VERSION)."; exit 1; }
	gh release upload v$(XEFM_VERSION) "$(SKILL_ZIP)" --clobber
	@echo "Attached $(notdir $(SKILL_ZIP)) to release v$(XEFM_VERSION) ✓"

# --- The Python distributions -----------------------------------------------
# `build` and `twine` are release-time tooling, not needed to run or develop
# XeFM, so they are installed on demand here rather than sitting in
# requirements.txt. Invoked as `python -m ...` (not the venv's console scripts)
# so the same recipe works on Windows, where those scripts live in Scripts/ and
# end in .exe.
# The PyPI long description (README.pypi.md) is generated here on the fly and
# never committed: README.md keeps repo-relative image/link targets for GitHub,
# and gen_pypi_readme.py rewrites them to version-tagged GitHub URLs so they
# render on the PyPI page. `twine check --strict` promotes twine's
# "description missing" warning to a failure, so a build that somehow skipped
# generation can never upload an empty description.

build: check-venv
	@echo "Building sdist + wheel..."
	@$(PIP) install --quiet build twine
	@rm -rf dist build xefm.egg-info
	@$(PYTHON) tools/gen_pypi_readme.py
	@PYTHONPATH=. $(PYTHON) tools/make_shader_bundle.py
	@$(PYTHON) -m build
	@$(PYTHON) -m twine check --strict dist/*

# The safe rehearsal for release-whl: same build and upload path, but a bad
# TestPyPI version costs nothing. Deliberately NOT named release-* — it needs
# neither a tag nor a GitHub Release and publishes nothing permanent, so it is
# a pre-release smoke test rather than a step of the pipeline. Depends on
# `build` (not on the file target below) so it always builds fresh.
publish-testpypi: build
	@$(PYTHON) -m twine upload -r testpypi dist/*

# The filenames setuptools gives the sdist + wheel, derived from the same
# version literal as XEFM_VERSION. Naming them explicitly (rather than globbing
# dist/*) means a stale artifact left from an earlier version can never be
# swept into an upload.
PYPI_SDIST := dist/xefm-$(XEFM_VERSION).tar.gz
PYPI_WHEEL := dist/xefm-$(XEFM_VERSION)-py3-none-any.whl

# File target so release-whl builds the distributions on demand when they are
# missing (e.g. after `make clean`), the same way release-macos-dmg and
# release-windows-zip build their artifacts. `make build` wipes dist/ and
# writes both files, so the sdist alone is enough of a prerequisite to trigger
# it; the recipe below then asserts the wheel landed too. Existing artifacts are
# NOT rebuilt — publishing the exact bytes that were verified is the point.
$(PYPI_SDIST):
	@echo "Python distributions for $(XEFM_VERSION) not found; building them first..."
	@$(MAKE) build

# --- release-whl: publish the Python distributions --------------------------
# Uploads BOTH the sdist and the wheel — the target is named for the headline
# artifact, not the whole payload.
#
# A PyPI version can never be re-uploaded, so this refuses to publish a build
# that is not the tagged one: HEAD must sit exactly on vX.Y.Z. `make tag`
# leaves the checkout there, so the usual path is `make tag` then
# `make release-whl`; publishing an older release means checking out its tag
# first. When tagging and publishing were one recipe that held by construction
# — this check is what keeps it true now that they are separate targets.
#
# Also attaches both files to the GitHub Release, so the release page lists
# every artifact. --clobber replaces same-named assets on a re-run.
# Prereqs: a [pypi] token in ~/.pypirc and an authenticated `gh`.
release-whl: $(PYPI_SDIST)
	@$(call check_release_exists)
	@git rev-parse -q --verify "v$(XEFM_VERSION)^{commit}" >/dev/null || { \
		echo "ERROR: tag v$(XEFM_VERSION) not found locally. Cut it with 'make tag VERSION=$(XEFM_VERSION)' or fetch it."; \
		exit 1; \
	}
	@test "$$(git rev-parse HEAD)" = "$$(git rev-parse "v$(XEFM_VERSION)^{commit}")" || { \
		echo "ERROR: HEAD is not at tag v$(XEFM_VERSION); the upload would not match the tag."; \
		echo "       Check the tag out first: git checkout v$(XEFM_VERSION)"; \
		exit 1; \
	}
	@# Both files, not just the sdist that triggered the build: a VERSION= override
	@# that disagrees with __version__ builds different filenames entirely, and
	@# this is where that shows up as a clear error instead of a twine traceback.
	@for f in "$(PYPI_SDIST)" "$(PYPI_WHEEL)"; do \
		test -f "$$f" || { echo "ERROR: $$f missing; run 'make build' from a checkout at v$(XEFM_VERSION)."; exit 1; }; \
	done
	@echo "Uploading $(notdir $(PYPI_SDIST)) + $(notdir $(PYPI_WHEEL)) to PyPI..."
	$(PYTHON) -m twine upload "$(PYPI_SDIST)" "$(PYPI_WHEEL)"
	gh release upload v$(XEFM_VERSION) "$(PYPI_SDIST)" "$(PYPI_WHEEL)" --clobber
	@echo "Published $(XEFM_VERSION) to PyPI and attached both distributions to release v$(XEFM_VERSION) ✓"

# --- release-status: read-only progress check -------------------------------
# The pipeline spans three machines, so this is the one place to see which
# artifacts have landed for the version the checkout is on.
release-status:
	@test -n "$(XEFM_VERSION)" || { echo "ERROR: could not determine version; pass VERSION=x.y.z"; exit 1; }
	@echo "Release v$(XEFM_VERSION):"
	@# Asset names only: gh renders JSON numbers in Go's default float format, so
	@# {{.size}} would print sizes as 8.8917854e+07.
	@gh release view v$(XEFM_VERSION) --json assets \
		--template '{{range .assets}}  GitHub asset: {{.name}}{{"\n"}}{{end}}' \
		2>/dev/null || echo "  (no GitHub Release yet — run 'make release-github')"
	@$(PYTHON) -c "import json,urllib.request as u; \
		v='$(XEFM_VERSION)'; \
		d=json.load(u.urlopen('https://pypi.org/pypi/xefm/json')); \
		print('  PyPI: ' + ('published' if v in d['releases'] else 'NOT published'))" \
		2>/dev/null || echo "  PyPI: unknown (needs .venv and network access)"

# ============================================================================
# macOS App Bundle Targets
# ============================================================================

macos-app:
	@echo "Building macOS application bundle..."
	@cd macos_app && ./build.sh

# XeFM Pocket (android_app/README.md): needs install_toolchain.sh,
# build_libghostty.sh and build_openssh.sh there first.
android-app:
	@bash android_app/build.sh

# The built debug APK onto one device; with several attached, name it:
#   ANDROID_SERIAL=<serial from adb devices> make android-install
android-install:
	@bash android_app/install_app.sh

# Test/demo files (text, images, audio, video, archives, trees to compare) to
# the SD card's Documents/, or the internal one without a card:
#   ANDROID_SERIAL=<serial> make android-demo-files [DEST=<dir>] [REBUILD=1]
android-demo-files:
	@REBUILD=$(REBUILD) bash android_app/push_demo_files.sh $(DEST)

clean-android:
	@rm -rf android_app/build/ android_app/.gradle/ android_app/.kotlin/
	@echo "Android build artifacts removed"

# --- release-android-apk: publish the XeFM Pocket APK (a preview) ------------
# A signed release APK for sideloading, attached to the GitHub Release like
# the DMG. Built on macOS (Apple Silicon), where android_app/'s toolchain
# lives, so it is a step of the macOS session. release_apk.sh bundles the
# PuiKit wheel PyPI has for the version the venv imports - never the ../puikit
# checkout - and refuses to make an unsigned APK. The APK's version is
# XeFM's own (build.gradle.kts).
ANDROID_APK := android_app/build/XeFM-$(XEFM_VERSION)-android.apk

android-apk:
	@bash android_app/release_apk.sh "$(ANDROID_APK)"

# File target, as $(MACOS_DMG) is: built when missing, never rebuilt, so the
# re-upload is the bytes that were checked; `make android-apk` forces one.
$(ANDROID_APK):
	@echo "APK not found at $@; building it first..."
	@$(MAKE) android-apk

# The APK bundles the xefm/ tree as it is on disk, so - as for release-whl -
# HEAD must sit on the tag and the tree be clean when it is built and sent.
release-android-apk:
	@$(call check_release_exists)
	@test "$$(git rev-parse HEAD)" = "$$(git rev-parse -q --verify "v$(XEFM_VERSION)^{commit}")" || { \
		echo "ERROR: HEAD is not at tag v$(XEFM_VERSION); the APK would not match the tag."; \
		echo "       Check the tag out first: git checkout v$(XEFM_VERSION)"; \
		exit 1; \
	}
	@test -z "$$(git status --porcelain)" || { echo "ERROR: the working tree is not clean; the APK would not match the tag."; exit 1; }
	@$(MAKE) --no-print-directory "$(ANDROID_APK)"
	@echo "Uploading $(ANDROID_APK) to GitHub Release v$(XEFM_VERSION)..."
	gh release upload v$(XEFM_VERSION) "$(ANDROID_APK)" --clobber
	@echo "Uploaded $(notdir $(ANDROID_APK)) to release v$(XEFM_VERSION) ✓"

# --- release-shader-bundle: the Windows packages' precompiled shaders --------
# The graph background scenes (Earth) as Direct3D's HLSL, attached to the
# GitHub Release: a Windows build machine has no shader tools, so
# windows_app/build.ps1 downloads this instead of compiling (the bundle is
# never committed). Made on macOS with the PuiKit the venv imports - the one
# the Windows venv installs from requirements.txt - from the tagged tree, so
# it is a step of the macOS session, before the Windows one.
SHADER_BUNDLE_HLSL := build/XeFM-$(XEFM_VERSION)-shaders-hlsl.zip

release-shader-bundle: check-venv
	@$(call check_release_exists)
	@test "$$(git rev-parse HEAD)" = "$$(git rev-parse -q --verify "v$(XEFM_VERSION)^{commit}")" || { \
		echo "ERROR: HEAD is not at tag v$(XEFM_VERSION); the bundle would not match the tag."; \
		echo "       Check the tag out first: git checkout v$(XEFM_VERSION)"; \
		exit 1; \
	}
	@PYTHONPATH=. $(PYTHON) tools/make_shader_bundle.py --targets hlsl --out "$(SHADER_BUNDLE_HLSL)"
	@echo "Uploading $(SHADER_BUNDLE_HLSL) to GitHub Release v$(XEFM_VERSION)..."
	gh release upload v$(XEFM_VERSION) "$(SHADER_BUNDLE_HLSL)" --clobber
	@echo "Uploaded $(notdir $(SHADER_BUNDLE_HLSL)) to release v$(XEFM_VERSION) ✓"

# Everything macos_app/build/ holds, which is more than `macos-app` wrote: the
# .app and its compiled executable, plus the DMG from macos-dmg and any mount
# point install-macos-dmg left. Hence clean-macos, not clean-macos-app.
clean-macos:
	@echo "Cleaning macOS build artifacts (.app, executable, DMG)..."
	@rm -rf macos_app/build/
	@echo "macOS build artifacts removed"

# --- App icons --------------------------------------------------------------
# The SVG masters in tools/icon/ are the single source of truth. Rendering needs
# AppKit's SVG support, so these targets are macOS-only - the resulting .icns/.ico/
# .png assets are committed, and the Windows build consumes them as-is.

# GitHub Pages banner.  doc/images/banner.svg is the source; link previews
# ignore SVG in og:image, so the site serves JPEGs rendered from it (headless
# Chrome + sips, macOS).  The JPEGs are committed.
banner:
	python3 tools/render_banner.py

icons: check-venv
	@echo "Regenerating icon assets from tools/icon/*.svg..."
	@$(PYTHON) tools/make_icons.py
	@echo "Done. Run 'make macos-refresh-icon' to see the new icon in Finder/Dock."

icons-check: check-venv
	@$(PYTHON) tools/make_icons.py --check

# The graph background scenes (Earth) compiled for every target, for machines
# with no shader tools (XeFM Pocket, a packaged Windows app). Rerun after
# changing one of their shaders; test_background_graph.py fails until then.
shader-bundle: check-venv
	@PYTHONPATH=. $(PYTHON) tools/make_shader_bundle.py

macos-refresh-icon:
	@echo "Refreshing macOS icon cache..."
	@if [ ! -d "macos_app/build/XeFM.app" ]; then \
		echo "Warning: XeFM.app not found at macos_app/build/XeFM.app"; \
	else \
		touch macos_app/build/XeFM.app; \
		echo "Touched app bundle to invalidate cache"; \
	fi
	@echo "Clearing system icon cache (may require password)..."
	@sudo rm -rf /Library/Caches/com.apple.iconservices.store 2>/dev/null || echo "Skipped system cache (no sudo access)"
	@rm -rf ~/Library/Caches/com.apple.iconservices 2>/dev/null || true
	@echo "Restarting Dock and Finder..."
	@killall Dock 2>/dev/null || true
	@killall Finder 2>/dev/null || true
	@echo "Icon cache cleared successfully"
	@echo "The new icon should appear now. If the app is running, quit and relaunch it."

macos-dmg: macos-app
	@echo "Creating DMG installer..."
	@cd macos_app && ./create_dmg.sh
	@echo "DMG installer created successfully"

# --- release-macos-dmg: publish the macOS DMG -------------------------------
# create_dmg.sh derives the DMG's filename from the same xefm/__init__.py
# literal XEFM_VERSION reads (defined in the Packaging / Release section), so
# the two always agree without a second place to bump.
#
# Filename mirrors create_dmg.sh's own naming (XeFM-<version>-macos.dmg), the
# same platform-suffixed shape as WINDOWS_ZIP below.
MACOS_DMG := macos_app/build/XeFM-$(XEFM_VERSION)-macos.dmg

# File target so `release-macos-dmg` builds the DMG on demand when it is missing
# (e.g. after 'make clean-macos') instead of failing at the upload. An
# existing DMG is NOT rebuilt, so re-uploading stays fast and never re-runs
# notarization; run 'make macos-dmg' to force a fresh one.
$(MACOS_DMG):
	@echo "DMG not found at $@; building it first..."
	@$(MAKE) macos-dmg

# Attach the signed/notarized DMG to the GitHub Release for this version. Kept
# separate from `macos-dmg` on purpose: building a DMG is a local operation you
# may do many times, uploading publishes it. The Release must already exist
# ('make release-github') — this only adds the macOS asset, which no other
# machine can build. --clobber replaces an asset of the same name, so
# re-uploading a rebuilt DMG supersedes the previous one rather than erroring.
# Prereq: an authenticated `gh` (gh auth login).
release-macos-dmg: $(MACOS_DMG)
	@$(call check_release_exists)
	@echo "Uploading $(MACOS_DMG) to GitHub Release v$(XEFM_VERSION)..."
	gh release upload v$(XEFM_VERSION) "$(MACOS_DMG)" --clobber
	@echo "Uploaded $(notdir $(MACOS_DMG)) to release v$(XEFM_VERSION) ✓"

# --- install-macos-dmg: install what we actually ship ------------------------
# Installs from the DMG rather than from macos_app/build/XeFM.app on purpose:
# the DMG is the exact bytes a user downloads, signed and stapled as a
# container, so a packaging, signing or notarization mistake surfaces here
# instead of after the release. Builds the DMG first if it is missing.
#
# /Applications is group-writable by admin users, so no sudo is needed; the
# writability check below says so plainly when it is not.
# Override the destination with MACOS_INSTALL_DIR=~/Applications.
MACOS_INSTALL_DIR ?= /Applications

# zsh does not expand the tilde in `make MACOS_INSTALL_DIR=~/Applications`
# (that needs magic_equal_subst, off by default), so it arrives here intact and
# would fail the existence check below with a confusing message. `override` is
# required: a command-line assignment otherwise wins over this one.
override MACOS_INSTALL_DIR := $(patsubst ~/%,$(HOME)/%,$(MACOS_INSTALL_DIR))

# Mounted inside macos_app/build/ (gitignored, and where create_dmg.sh already
# stages) rather than /Volumes, so a stale mount point can never collide with a
# DMG the user opened in Finder.
MACOS_DMG_MOUNT := macos_app/build/dmg_mount

install-macos-dmg: $(MACOS_DMG)
	@test -d "$(MACOS_INSTALL_DIR)" || { echo "ERROR: $(MACOS_INSTALL_DIR) does not exist."; exit 1; }
	@test -w "$(MACOS_INSTALL_DIR)" || { \
		echo "ERROR: $(MACOS_INSTALL_DIR) is not writable."; \
		echo "       Re-run under sudo, or install per-user with MACOS_INSTALL_DIR=~/Applications."; \
		exit 1; \
	}
	@rm -rf "$(MACOS_DMG_MOUNT)"
	@mkdir -p "$(MACOS_DMG_MOUNT)"
	@echo "Mounting $(notdir $(MACOS_DMG))..."
	@# One shell line so the trap that unmounts survives to the end, however the
	@# copy turns out — an orphaned mount would break every later run.
	@hdiutil attach "$(MACOS_DMG)" -nobrowse -readonly -quiet -mountpoint "$(MACOS_DMG_MOUNT)" || { \
		echo "ERROR: could not mount $(MACOS_DMG)"; rmdir "$(MACOS_DMG_MOUNT)" 2>/dev/null; exit 1; \
	}; \
	trap 'hdiutil detach "$(MACOS_DMG_MOUNT)" -quiet >/dev/null 2>&1' EXIT; \
	test -d "$(MACOS_DMG_MOUNT)/XeFM.app" || { echo "ERROR: XeFM.app not found inside the DMG"; exit 1; }; \
	echo "Installing XeFM.app to $(MACOS_INSTALL_DIR)..."; \
	rm -rf "$(MACOS_INSTALL_DIR)/XeFM.app"; \
	cp -R "$(MACOS_DMG_MOUNT)/XeFM.app" "$(MACOS_INSTALL_DIR)/"
	@rmdir "$(MACOS_DMG_MOUNT)" 2>/dev/null || true
	@echo "Installed $(MACOS_INSTALL_DIR)/XeFM.app ✓"

# Removes what install-macos-dmg put there — the app bundle only, never the
# containing directory. No DMG prerequisite on purpose: uninstalling must work
# after 'make clean-macos', when building a DMG just to delete an app would
# be absurd. Set the same MACOS_INSTALL_DIR you installed with.
#
# An absent install is reported, not an error: re-running an uninstall should
# converge on "not installed" rather than fail the second time.
uninstall-macos-dmg:
	@if [ ! -e "$(MACOS_INSTALL_DIR)/XeFM.app" ]; then \
		echo "Not installed: $(MACOS_INSTALL_DIR)/XeFM.app"; \
	elif [ ! -w "$(MACOS_INSTALL_DIR)" ]; then \
		echo "ERROR: $(MACOS_INSTALL_DIR) is not writable."; \
		echo "       Re-run under sudo, or pass the MACOS_INSTALL_DIR you installed with."; \
		exit 1; \
	else \
		rm -rf "$(MACOS_INSTALL_DIR)/XeFM.app"; \
		echo "Removed $(MACOS_INSTALL_DIR)/XeFM.app ✓"; \
	fi

# ============================================================================
# Windows App Bundle Targets
# ============================================================================
# Delegates to windows_app/build.ps1 (PowerShell). These targets are only
# meaningful on Windows; on other platforms PowerShell won't be present.

# The scripts run in Windows PowerShell 5.1 ('powershell'). Started from
# PowerShell 7, make hands it 7's PSModulePath, whose modules 5.1 cannot load:
# Get-FileHash and the Cert: drive went missing and the build stopped. Without
# the variable 5.1 builds its own default.
unexport PSModulePath

# The built bundle's launcher; its presence marks a complete bundle. Targets
# that only *consume* the bundle (install, msix) depend on this file target so it
# is built on demand if missing (e.g. after 'make clean-windows') instead of
# failing deep inside a packaging script.
#
# It also rebuilds when any bundled input is newer, which is what stops a
# packaging target from silently shipping a stale .exe -- the failure mode that
# once put a pre-icon-update launcher inside an .msix whose tiles were current.
# 'make windows-app' still forces an unconditional rebuild.
#
# Two architectures, x64 and arm64, each in its own tree (build.ps1 -Arch). ARCH
# picks the one a single-architecture target builds, installs or packs; the
# release targets always take both. One machine of either kind builds both: the
# one that does not match the venv is cross-compiled.
#
# ARCH defaults to this machine's, so what install-windows-zip and
# install-windows-msix put here runs natively. PROCESSOR_ARCHITECTURE would not
# tell: make runs x64-emulated on an arm64 machine and reads AMD64 there.
# PROCESSOR_IDENTIFIER is the machine's own ("ARMv8 (64-bit) Family 8 ..." against
# "Intel64 Family 6 ..." or "AMD64 Family 25 ...").
ARCH ?= $(if $(findstring ARM,$(PROCESSOR_IDENTIFIER)),arm64,x64)
# The precompiled shaders build.ps1 puts in (its -ShaderBundle): a bundle's
# path, or none for a development build. Unset, the checkout's own bundle or
# the GitHub Release's (make release-shader-bundle) - and none found stops it.
SHADER_BUNDLE ?=
WINDOWS_APP_BUNDLE_x64 := windows_app/build/XeFM/XeFM.exe
WINDOWS_APP_BUNDLE_arm64 := windows_app/build/arm64/XeFM/XeFM.exe
WINDOWS_APP_BUNDLE := $(WINDOWS_APP_BUNDLE_$(ARCH))

# Inputs compiled or copied into the bundle. XeFM.ico is here because it is
# compiled into XeFM.exe as a resource, so an icon change has to reach the .exe.
#
# All wildcarded so a missing optional input (XeFM.ico is generated by
# tools/make_icons.py and need not exist -- build.ps1 falls back to make_icon.py)
# expands to nothing rather than a "no rule to make target" error.
#
# PuiKit is deliberately absent: it ships in the bundle but comes from an
# editable install outside this tree (../puikit), so changes there still need an
# explicit 'make windows-app'.
WINDOWS_APP_SOURCES := $(wildcard windows_app/src/*.c) \
                       $(wildcard windows_app/resources/XeFM.rc) \
                       $(wildcard windows_app/resources/XeFM.manifest) \
                       $(wildcard windows_app/resources/XeFM.ico) \
                       $(wildcard xefm/*.py) \
                       $(wildcard xefm/tools/*.py)

$(WINDOWS_APP_BUNDLE_x64): $(WINDOWS_APP_SOURCES)
	@echo "Windows x64 app bundle missing or stale; building it first..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build.ps1 -Arch x64 $(if $(SHADER_BUNDLE),-ShaderBundle "$(SHADER_BUNDLE)")

$(WINDOWS_APP_BUNDLE_arm64): $(WINDOWS_APP_SOURCES)
	@echo "Windows arm64 app bundle missing or stale; building it first..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build.ps1 -Arch arm64 $(if $(SHADER_BUNDLE),-ShaderBundle "$(SHADER_BUNDLE)")

# The MSVC toolchain windows-app needs on a fresh machine, through winget: Build
# Tools for Visual Studio with only the compiler and the Windows SDK. Idempotent;
# see windows_app/install_toolchain.ps1.
windows-toolchain:
	@powershell -ExecutionPolicy Bypass -File windows_app/install_toolchain.ps1

windows-app:
	@echo "Building Windows application bundle ($(ARCH))..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build.ps1 -Arch $(ARCH) $(if $(SHADER_BUNDLE),-ShaderBundle "$(SHADER_BUNDLE)")

# Named for the artifact it produces, matching macos-dmg on the macOS side.
windows-zip:
	@echo "Building Windows application bundle ($(ARCH), + zip)..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build.ps1 -Arch $(ARCH) -Zip $(if $(SHADER_BUNDLE),-ShaderBundle "$(SHADER_BUNDLE)")

# --- release-windows-zip: publish the Windows portable zip ------------------
# The portable zip is the artifact end users can actually install today: it is
# unsigned, but a zip carries no signature requirement, so Windows only shows
# the Mark-of-the-Web / SmartScreen prompt documented in
# doc/DESKTOP_MODE_GUIDE.md. The .msix is deliberately NOT published here --
# Add-AppxPackage refuses an unsigned package, so the unsigned .msix is only
# useful as a Partner Center submission (Microsoft re-signs it during
# certification), never as a download.
#
# Filename mirrors build.ps1's own naming (XeFM-<version>-win-x64.zip,
# -win-arm64), derived from the same version literal as XEFM_VERSION above, so
# the two cannot drift.
WINDOWS_ZIP_x64 := windows_app/build/XeFM-$(XEFM_VERSION)-win-x64.zip
WINDOWS_ZIP_arm64 := windows_app/build/XeFM-$(XEFM_VERSION)-win-arm64.zip
WINDOWS_ZIP := $(WINDOWS_ZIP_$(ARCH))

# File targets so the upload builds a zip on demand when it is missing (e.g.
# after 'make clean-windows') instead of failing at the upload. An existing
# zip is NOT rebuilt; run 'make windows-zip ARCH=...' to force a fresh one.
$(WINDOWS_ZIP_x64):
	@echo "Windows zip not found at $@; building it first..."
	@$(MAKE) windows-zip ARCH=x64

$(WINDOWS_ZIP_arm64):
	@echo "Windows zip not found at $@; building it first..."
	@$(MAKE) windows-zip ARCH=arm64

# Attach both portable zips to the GitHub Release for this version. Kept
# separate from 'windows-zip' on purpose: building is local, uploading
# publishes. The Release must already exist ('make release-github'). --clobber
# replaces an asset of the same name, so re-uploading a rebuilt zip supersedes
# the previous one rather than erroring.
# Prereq: an authenticated `gh` (gh auth login).
release-windows-zip: $(WINDOWS_ZIP_x64) $(WINDOWS_ZIP_arm64)
	@$(call check_release_exists)
	@echo "Uploading the Windows zips to GitHub Release v$(XEFM_VERSION)..."
	gh release upload v$(XEFM_VERSION) "$(WINDOWS_ZIP_x64)" "$(WINDOWS_ZIP_arm64)" --clobber
	@echo "Uploaded $(notdir $(WINDOWS_ZIP_x64)) and $(notdir $(WINDOWS_ZIP_arm64)) to release v$(XEFM_VERSION) ✓"

# --- install-windows-zip: install what we actually ship ---------------------
# The counterpart of install-macos-dmg: expands the portable zip a user would
# download, rather than copying windows_app/build/XeFM/, so a truncated or
# incomplete zip is caught here instead of by the first person to download it.
# Builds the zip first if it is missing.
#
# Per-user by default (%LOCALAPPDATA%\Programs\XeFM), so no UAC prompt and no
# elevated shell — the same "no password needed" story /Applications gives on
# macOS. Override with WINDOWS_INSTALL_DIR='C:\Program Files\XeFM', which does
# need an elevated shell.
#
# The expand/replace/verify logic lives in install_zip.ps1 rather than inline
# here: an inline -Command would have to survive both make's and sh's expansion
# before PowerShell sees it, and every bare $var in it would be eaten by the
# shell. Same reason every other Windows target delegates to a .ps1.
WINDOWS_INSTALL_DIR ?=

install-windows-zip: $(WINDOWS_ZIP)
	@echo "Installing XeFM from $(notdir $(WINDOWS_ZIP))..."
	@powershell -ExecutionPolicy Bypass -File windows_app/install_zip.ps1 \
		-Zip "$(WINDOWS_ZIP)" $(if $(WINDOWS_INSTALL_DIR),-InstallDir "$(WINDOWS_INSTALL_DIR)")

# Removes what install-windows-zip put there. No zip prerequisite on purpose —
# same reason as uninstall-macos-dmg: deleting an install must not depend on
# being able to rebuild the artifact it came from. install_zip.ps1 -Uninstall
# resolves the default location the same way the install did, so the two cannot
# disagree about what to remove. Set the same WINDOWS_INSTALL_DIR you used.
uninstall-windows-zip:
	@powershell -ExecutionPolicy Bypass -File windows_app/install_zip.ps1 \
		-Uninstall $(if $(WINDOWS_INSTALL_DIR),-InstallDir "$(WINDOWS_INSTALL_DIR)")

# Everything the Windows build machinery generates: build/ (the bundle, the zip,
# the .msix, its staging dir and the throwaway .pfx/.cer) plus resources/Assets/,
# the Store tiles make_store_assets.py renders from the committed PNG masters —
# the one thing the MSIX build writes outside build/. Removing the tiles is also
# how you force regeneration, since build_msix.ps1 -SkipAssets reuses them.
#
# Plain rm rather than `build.ps1 -Clean`, which does exactly `Remove-Item
# -Recurse -Force build`: identical effect, but no PowerShell, so this works on
# any OS and `make clean` does not fail on macOS or Linux.
clean-windows:
	@echo "Cleaning Windows build artifacts (bundle, zip, .msix, certs, tiles)..."
	@rm -rf windows_app/build windows_app/resources/Assets
	@echo "Windows build artifacts removed"

# The CPython embeddable zips build.ps1 downloads on the first build, kept so
# later builds do not re-download ~10MB. Excluded from `clean` for that reason:
# cleaning a build should never cost you a download.
clean-windows-cache:
	@echo "Removing windows_app/.cache/ (downloaded CPython embeddable zips)..."
	@rm -rf windows_app/.cache
	@echo "Download cache removed; the next Windows build will re-download"

# --- MSIX (Microsoft Store / winget) packaging, PROTOTYPE ------------------
# Wraps the built bundle into an .msix; builds the bundle first if it is missing.
#
# UNSIGNED by default, because that is the form Partner Center wants: Microsoft
# re-signs the package during certification, which is what makes Store signing
# free and warning-free (doc/dev/WINDOWS_STORE_MSIX_PLAN.md 0, 5). Self-signing
# is only useful for sideloading on the dev box, so it is opt-in via SIGN=1 --
# and 'install-windows-msix' below passes it for you.
#
# Identity values come from the gitignored windows_app/store.env (copy
# store.env.example); without it the pack falls back to a XeFM.Prototype
# identity that sideloads fine but cannot be submitted (WINDOWS_STORE_MSIX_PLAN.md 2a).
windows-msix: $(WINDOWS_APP_BUNDLE)
	@echo "Packaging Windows app ($(ARCH)) as MSIX$(if $(SIGN), (self-signed, local testing), (unsigned, Store submission))..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build_msix.ps1 -Arch $(ARCH) $(if $(SIGN),-Sign)

# Both architectures in one .msixbundle: one Store listing, and the Store
# delivers the payload that matches the device. The second pack reuses the
# tiles the first one rendered.
windows-msixbundle: $(WINDOWS_APP_BUNDLE_x64) $(WINDOWS_APP_BUNDLE_arm64)
	@powershell -ExecutionPolicy Bypass -File windows_app/build_msix.ps1 -Arch x64
	@powershell -ExecutionPolicy Bypass -File windows_app/build_msix.ps1 -Arch arm64 -SkipAssets
	@powershell -ExecutionPolicy Bypass -File windows_app/build_msix.ps1 -Bundle $(if $(SIGN),-Sign)

# Trust the self-signed cert (self-elevates via UAC) then install per-user.
#
# Always re-packs with -Sign first rather than reusing whatever .msix is on
# disk: both this and 'windows-msix' write the same
# build\XeFM-<version>-<arch>.msix, so an unsigned pack may have overwritten a
# signed one. Add-AppxPackage cannot install an unsigned package, so packing
# here is what guarantees the artifact it installs is actually signed.
install-windows-msix: $(WINDOWS_APP_BUNDLE)
	@echo "Packaging + self-signing MSIX ($(ARCH)) for local install..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build_msix.ps1 -Arch $(ARCH) -Sign
	@echo "Installing MSIX package locally..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build_msix.ps1 -Arch $(ARCH) -Install

# Removes the package (per-user) and the throwaway signing cert; untrusting the
# machine-store cert self-elevates via UAC.
uninstall-windows-msix:
	@echo "Removing installed MSIX package and throwaway cert..."
	@powershell -ExecutionPolicy Bypass -File windows_app/build_msix.ps1 -Uninstall

# --- release-windows-msix: submit the MSIX bundle to the Microsoft Store -----
# Packs first via the 'windows-msixbundle' target, not the file: signed and
# unsigned packs write the same path, and Partner Center takes only the UNSIGNED
# form, so repacking is what guarantees the upload holds no leftover self-signed
# .msix from 'install-windows-msix'. Once a listing has taken a bundle, every
# later submission must be one too, so this is the only form submitted. The msstore CLI then uploads the package,
# creates a new submission carrying the listing metadata of the previous one,
# and commits it -- certification proceeds exactly as for a browser submission.
#
# One-time setup, both outside this Makefile (doc/dev/WINDOWS_STORE_MSIX_PLAN.md):
#   - the msstore CLI, configured once with the Partner Center API credentials
#     ('msstore reconfigure'; they persist in Windows Credential Manager)
#   - XEFM_STORE_PRODUCT_ID in windows_app/store.env: the listing's 9N...
#     Store product ID (see store.env.example)
#
# Poll certification afterwards with: msstore submission status <product id>
#
# 'msstore publish' never exits after committing: it prints "Submission
# commit success!" and then hangs while certification runs (hours). The
# tools/msstore_publish.py wrapper streams its output and returns once that
# line has appeared, so the target ends when the submission is handed off.
#
# Mirrors WINDOWS_ZIP: build_msix.ps1 derives its version from the same
# __version__ literal as XEFM_VERSION, plus the Store-required ".0" revision,
# so this is the path the pack above just wrote.
WINDOWS_MSIXBUNDLE := windows_app/build/XeFM-$(XEFM_VERSION).0.msixbundle

# -ut 1800 is not optional at XeFM's package size. msstore's upload timeout
# defaults to 100 seconds and the bundle is ~200 MB, so the default expires
# mid-upload and the CLI reports a bare "Error while uploading the
# application package." at 0% -- naming neither the timeout nor the size,
# so it reads as a network or auth failure and sends you debugging the wrong
# thing. A failed publish deletes the pending submission and opens a fresh
# one, so re-running after a timeout leaves no orphan draft behind.
release-windows-msix: windows-msixbundle
	@command -v msstore >/dev/null 2>&1 || { \
		echo "ERROR: msstore CLI not found on PATH."; \
		echo "       Install: winget install \"Microsoft Store Developer CLI\", then run 'msstore reconfigure'."; \
		exit 1; }
	@test -f windows_app/store.env || { \
		echo "ERROR: windows_app/store.env not found."; \
		echo "       Copy windows_app/store.env.example to store.env and fill it in."; \
		exit 1; }
	@. ./windows_app/store.env; \
	test -n "$$XEFM_STORE_PRODUCT_ID" || { \
		echo "ERROR: XEFM_STORE_PRODUCT_ID is not set in windows_app/store.env."; \
		echo "       Add the listing's 9N... product ID (see store.env.example)."; \
		exit 1; }; \
	test -f "$(WINDOWS_MSIXBUNDLE)" || { \
		echo "ERROR: $(WINDOWS_MSIXBUNDLE) missing after packing."; \
		exit 1; }; \
	echo "Submitting $(WINDOWS_MSIXBUNDLE) to the Microsoft Store ($$XEFM_STORE_PRODUCT_ID)..."; \
	"$(PYTHON)" tools/msstore_publish.py "$(WINDOWS_MSIXBUNDLE)" -id "$$XEFM_STORE_PRODUCT_ID" -ut 1800

