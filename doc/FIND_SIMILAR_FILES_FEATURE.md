# Find Similar Files

English \| [日本語](FIND_SIMILAR_FILES_FEATURE.ja.md)

**Tools → Find Similar Files…** looks through a folder for files you probably
don't need twice:

| Method | Finds | Needs |
|--------|-------|-------|
| **Identical files** | the same content under different names or in different folders | nothing more |
| **Similar images** | the same picture resized, re-encoded or lightly edited | nothing more |
| **Similar videos** | the same video re-encoded or resized, and clips cut from a longer video | [ffmpeg](https://ffmpeg.org) on your `PATH` |
| **Similar audio** | the same recording re-encoded or with its tags changed, excerpts cut from a longer recording, and tracks inside a longer mix | `fpcalc` from [Chromaprint](https://acoustid.org/chromaprint) on your `PATH` (`brew install chromaprint`, `apt install libchromaprint-tools`) |

The detection is done by [similar-files](https://github.com/crftwr/similar-files),
which XeFM runs for you. A method that is missing something shows in the menu
what to install.

## Running a scan

1. Go to the folder to scan, or select the folders and files to scan.
2. Choose **Tools → Find Similar Files…** and pick a method.
3. For similar images, videos or audio, pick how close files must be to
   group together (see [Threshold](#threshold) below). Identical files skip
   this step.
4. XeFM shows what it is about to scan: the folder, or the selected items,
   in this pane and in the other pane. Choose **Scan** to start, or
   **Cancel**.

To find which files in one place already exist in another, show one place
in each pane and choose **Scan Both Panes**. Each pane counts its selection,
or its folder when nothing is selected. A place both panes hold, or a folder
inside the other one, is scanned only once. When the other pane can't add
anything (it shows the same folder, or shows a list or a remote folder),
there is a single **Scan** button for this pane.

The scan starts and **runs as a program of its own**. A video scan can
take hours. You can keep using XeFM, or quit it: the scan carries on, and the
next time XeFM starts it tells you what finished while it was closed.

While it runs, the scan is a [background task](BACKGROUND_TASKS_FEATURE.md):
the status bar's right end shows how it is going, and **Tools → Background
Tasks…** lists it with the others:

```
⠋ Similar videos 42%
```

When it is done, the status bar says so until you look at it:

```
✓ Similar videos: 12 groups
```

With several finished scans not looked at yet, the bar keeps to one entry
(`✓ 3 scans finished`). A stopped scan counts as finished; `⚠` means one
failed or ended without finishing.

**Tools → Similar File Scans…** (`similar_scans`) lists every scan, running or
finished, newest first.

## Threshold

The threshold is a similarity from 0 to 1. Files at least that similar to a
group's first file join the group. Three steps are offered, plus a number of
your own:

| Step | Groups |
|------|--------|
| **Loose** | also heavier edits, with more unrelated files grouped by mistake |
| **Standard** | similar-files' default for the method |
| **Strict** | only close copies |
| **Another value…** | type a number from 0 to 1 (1 means the same) |

Standard is 0.8 for images and 0.7 for video and audio. Loose and strict sit
0.1 below and above it. The scans list shows each scan with the threshold it
used, for example `Similar images (threshold 0.9)`.

## Looking at the results

Click that, or open **Tools → Similar File Scans…**, and choose the scan. Its
results open in a **new tab** of the pane, a [tree file](TREE_FILES_FEATURE.md)
with one folder per group. The folder you were in stays in its own tab, and
closing the results tab (`Ctrl-W`) takes you back to it. In each group, the file the others were compared with comes
first.

- `Enter` on a group shows its files. View and compare them there.
- To delete or move the real files, select them (or whole groups) and run
  `sync_other_to_current` (see [Tree Files](TREE_FILES_FEATURE.md#acting-on-the-real-files)).
  The other pane shows them as one list, wherever they live.
- `Backspace` goes back up to the list of groups.

**You don't have to wait for the end.** While a scan runs, choosing it in the
scans list offers **Look at the groups so far**. The results are rewritten
every few minutes as the scan goes, and the pane follows. Those groups are
provisional: a file the scan reads later can still join a group or start a
new one. The header says so until the scan is done. Groups of identical files
never change once they appear.

Nothing is ever deleted for you. Deciding which copy to keep is up to you.

## Stopping a scan

Choose a running scan in the scans list, then **Stop the scan**; or cancel its
task from **Tools → Background Tasks…**. It stops within a second or so, and
the groups it had found are kept. Quitting XeFM does not stop it.

Stopping, putting the computer to sleep or restarting it doesn't waste the
work done. similar-files remembers what it has already read, so running the
same scan again picks up quickly.

## Clearing finished scans

A finished scan stays in the status bar until you open it. To clear them
without opening each one, open **Tools → Similar File Scans…**:

- **Mark N finished scans as seen**, the last row, clears them all from the
  status bar. Their results stay, and the scans list still shows them.
- The **remove** key (`remove_list_item`, see
  [Keymap Presets](KEYMAP_PRESETS_FEATURE.md)) deletes the highlighted scan:
  its results and its log. A running scan has to be stopped first.

## Things to know

- **Local folders only.** A mounted network share counts as local. Folders on
  `ssh://` or `s3://` can't be scanned from here yet.
- **Results are kept in `~/.xefm/scans/`**, one folder per scan, with the
  results file (`result.xft`) and the scan's log. Nothing is written beside your files. The ten most recent
  finished scans are kept; when there are more, the ones you have already
  looked at go first.
- If a scan ends without finishing (its process was killed, for example), the
  scans list says so, and choosing it shows its log.
- **similar-files comes with XeFM** (0.6 or later), with numpy, which lets a
  library of thousands of videos be grouped in minutes rather than an hour.
  Video and audio scans still need ffmpeg and fpcalc, as listed above.
- On a machine numpy has no ready-made package for (32-bit ARM Linux, for
  example), XeFM installs without it and groups videos more slowly; the
  scan's log says which one it used.

## See also

- [Tree Files](TREE_FILES_FEATURE.md): browsing the results, and acting on the real files
- [Background Tasks](BACKGROUND_TASKS_FEATURE.md): a running scan as a task
