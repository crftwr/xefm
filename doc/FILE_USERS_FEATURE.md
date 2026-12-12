# Programs Using a File

English \| [日本語](FILE_USERS_FEATURE.ja.md)

When a file is open in another program, a delete, a move or a rename can fail:
on Windows, the program holding it keeps anyone else from removing it, and on
every system a drive with files open on it will not eject. XeFM names the
program, so you know which one to close.

## When an operation fails

When a delete, a move to the trash, a move or a copy fails because a file is
open somewhere else, the error message lists each program holding it — its
name, its process ID and, on Windows, its window title:

```
Delete failed for 1 item(s):

- C:\Users\me\report.docx - The process cannot access the file ...
  - In use by WINWORD.EXE (PID 8812) - report.docx - Word
```

Close that program and press **Retry**: XeFM runs the same operation again on
the items that were in use, without asking for confirmation a second time.
**OK** leaves them as they are.

XeFM spends at most two seconds looking before the message comes up, so a
large folder does not hold you up. When that was not enough - or you cancelled
the operation while it looked - the message says so and offers **Find
Programs**, which runs the same lookup as **File → Programs Using It…** with no
time limit, in the background.

A failed rename names the program in the log instead.

On Windows, moving or deleting a folder fails with *access denied* when any
file inside it is open, and the same message also means you lack the rights.
XeFM looks inside the folder and names a program only when it finds one, so a
real permissions problem is still reported as one.

## Asking on demand

Choose **File → Programs Using It…**, or **Programs Using It…** in the
[context menu](CONTEXT_MENU_FEATURE.md), or run `show_file_users` from the
[command palette](COMMAND_PALETTE_FEATURE.md). It lists the programs that have
the selected items — or the item under the cursor — open. It has no key in any
keymap preset; give it one in `KEY_BINDINGS` if you use it often (see
[Key Bindings](KEY_BINDINGS_FEATURE.md)).

- **A file** — the programs that have it open.
- **A folder** — the programs that have any file inside it open.
- **A drive or a mounted volume** — anything open on it: what keeps it from
  being ejected or unmounted.

The directory menu (right-click below the last row) has the same item for the
folder the pane is showing, which is how you ask about a volume you are in.

The lookup runs in the background, and a large folder can take a few seconds.
XeFM itself is listed as *XeFM (this app)* when it is one of them, for
example while the viewer has the file open.

## Limits

- XeFM only names the programs. It never ends another program for you.
- Only items on this computer are looked up: there is no lookup for a remote
  (`ssh://`, `s3://`) or for a file inside an archive.
- **Windows** lists the programs that have a file open, including those of
  other users when the system allows it to see them. A program whose working
  directory is the folder, without any file in it open, is not found. In a
  large folder only the first few thousand files are looked at.
- **macOS and Linux** use `lsof`, which comes with macOS. On Linux without
  `lsof`, XeFM reads `/proc` and finds only your own programs. Programs of
  other users are not shown unless you run XeFM as their owner.
