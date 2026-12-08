# Tree files (.xft)

An `.xft` file is a tree of **references to places**: groups that hold other
groups or references, and references that each stand for a file or folder
anywhere (a local path, or a URI such as `ssh://...` or `s3://...`). XeFM
browses it like an archive. It is a good way to hand back a **grouped
result**: search hits by kind, duplicate sets, a review list, files to look
at that live in many folders.

The full specification is
https://crftwr.github.io/xefm/doc/XFT_FORMAT.html. What follows is enough for
a tree of groups and references.

## The minimal shape

UTF-8 JSON, one object, saved with the extension `.xft`:

```json
{
  "format": "xft",
  "version": 1,
  "title": "Large logs by service",
  "nodes": [
    {
      "name": "api (2)",
      "children": [
        {"name": "api.log", "target": "/var/log/app/api.log"},
        {"name": "api.log.1", "target": "/var/log/app/api.log.1",
         "attrs": {"size": 52428800, "mtime": 1760340000.0}}
      ]
    },
    {"name": "worker.log", "target": "ssh://build-host/var/log/worker.log"}
  ]
}
```

- Top level: `format` (always `"xft"`), `version` (`1`) and `nodes` are
  required; `title` says in a few words what the tree is.
- A node has a `name` and at least one of:
  - `children`: a list of nodes. The node is a **group**, shown as a folder.
  - `target`: an **absolute** path or a URI. The node is a **reference**;
    opening it opens that place.
- `name` is the label. A `/` or `\` in it shows as `_`; keep names unique
  among siblings (XeFM adds ` [2]` to a repeat). Counting a group's members
  in its name, `api (2)`, is the convention.
- `attrs` on a reference is optional: `size` (bytes), `mtime` (seconds since
  the epoch), `is_dir`. XeFM shows them instead of reading the target, which
  helps when it is on another machine. Leave them out rather than guess.
- `extra` holds your own data per node (a score, a reason). To show such a
  value as a column, declare it in a top-level `attributes`: see *Attributes*
  in the specification.

## Writing it

- **Write it whole, then rename it over.** Write the JSON to a temporary file
  in the same folder and rename it to the final name (`os.replace` in
  Python), so XeFM never reads half a file.
- Choose a new file name. Replacing a file the user already has is
  overwriting it: ask first, as for any change.
- Put it where the user asked; without a word from them, the session's
  folder.

## Showing it

Open it in XeFM: `xefmctl pane cd /full/path/result.xft` shows its top level
in the active pane (`--pane other`, `left` or `right` picks another). The
user browses the groups like folders, and the usual file actions work on the
references inside.
