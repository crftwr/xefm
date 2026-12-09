# Background Tasks

English \| [日本語](BACKGROUND_TASKS_FEATURE.ja.md)

Long work in XeFM is a **task**: a copy, duplicate, move or delete, creating
or extracting an archive, writing tags, comparing files, an external program,
a similar-file scan, or an extension's own work. A task can run in the
**background** while you go on using XeFM: browse, view files, even start
another operation.

## Sending an operation to the background

- **When it asks to start.** The Copy, Duplicate and Move confirmations
  have a **Background** button. The operation starts with no progress dialog.
  Delete has none, because deleting is usually over at once. A long delete
  can still be sent back from its progress dialog.
- **While it runs.** Press the progress dialog's **Run in background**
  button. Its other button, **Cancel**, asks before it stops anything.

External programs and similar-file scans start in the background on their own.

## Seeing what is running

The right end of the status bar shows the task:

```
⠋ Copy 42% +1
```

The spinner in front turns while the task runs. `+1` is how many more tasks
run beside it or wait behind it.

**Click it**, or choose **Tools → Background Tasks…** (`tasks`), to list every
task: what it does, from where to where, and how far it is. The list keeps up
while it is open, and closes by itself once the last task has finished.

```
Copy 12 items  ~/photos → s3://bucket/backup — 42% (1.2G / 2.9G)
Similar images (threshold 0.8) ~/Pictures — 63%
Move report.pdf  ~/Downloads → ~/Documents — paused, queued (Enter runs it now)
Copy notes.txt  ~/work → ~/backup — queued (Enter removes it)
```

- **Choose a running task** to bring its progress dialog back. From there
  you can watch it, cancel it, or send it back.
- **Choose a paused task** to run it now, in front, with its progress dialog.
- **Choose a queued task** that has not started to remove it from the queue.

On XeFM Pocket the Activity tab shows the first few tasks over the log, with
how far each is; tap them to open the list.

## One at a time

Background tasks that write run **one after another**, in the order you sent
them, because they usually compete for the same disk or the same server. Only
one of them is ever running.

If you send an operation to the background while another one is running
there, it **pauses and waits its turn**. It pauses once the files it is
working on are done, never in the middle of a file: a transfer to a server
held open that long could time out. When its turn comes, it carries on where
it stopped.

An operation you start in front doesn't join the queue, but it doesn't write
beside the running task either: that task pauses, again once the file it is on
is done, and the operation in front starts as soon as it has. Until then its
progress dialog says `Waiting for Copy to pause…`. When the operation in front
finishes, or you send it to the background, the paused task carries on. The
status bar shows it meanwhile as `Copy 42% paused`.

So only one operation writes at a time. That is what lets each one notice what
another has written into its destination, and ask about it instead of merging
or skipping in silence (see
[File Operations](FILE_OPERATIONS_FEATURE.md#when-something-appears-at-the-destination-later)).

A task that only reads (reading tags, a flat view, an index search, comparing
files, an extension's checksum) neither waits nor makes anything wait: it
runs beside whatever is running. External programs and similar-file scans
never wait either.

## When a task needs an answer

If a background task reaches a question, such as a file that already exists at
the destination, it stops and waits. No dialog pops up in the middle of your
work. The status bar shows instead:

```
⚠ Copy
```

It is drawn highlighted, in the bar's colors swapped, and blinks once a second
for the first ten seconds so that you notice it; then it stays highlighted
until the question is answered.

Click it to open the tasks list, and choose the task. Its progress dialog comes
back with the question, and once you answer, it carries on. Send it back with
**Run in background** if you like.

## When a task finishes

It does what a foreground operation does: the panes refresh, and the log says
what was copied, moved or deleted, and what failed.

## Quitting

If background tasks are still running or queued, **Quit** says so and starts on
**Cancel**. Quitting anyway stops them part-way. Files already copied stay
where they are. XeFM waits a few seconds for the file in progress to be
cleaned up before it exits. A similar-file scan is not stopped; see below.

## External programs

A program started from [External Programs](EXTERNAL_PROGRAMS_FEATURE.md) (one
that is not given a terminal) is a background task while it runs. It has no
percentage, so the list says *Running…*; choosing it brings up its dialog,
where **Cancel** stops the program and everything it started. The editor, diff
and file-association commands from `config.py` (`TEXT_EDITOR`, `TEXT_DIFF`,
`FILE_ASSOCIATIONS`) are not tasks: they may stay open after XeFM quits.

## Similar-file scans

A [Find Similar Files](FIND_SIMILAR_FILES_FEATURE.md) scan is a background task
while it runs, with its progress; **Cancel** in its dialog stops the scan and
keeps the groups found so far. The scan itself runs as a program of its own,
so quitting XeFM does not stop it and Quit does not count it. The next XeFM
shows it as a task again.

A finished scan leaves the tasks list. The status bar says it has finished
until you look at it, and **Tools → Similar File Scans…** (`similar_scans`)
lists every scan, running or finished, to open its groups.

## See also

- [File Operations](FILE_OPERATIONS_FEATURE.md): copying, moving, conflicts
  and cancelling
