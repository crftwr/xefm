# XeFM Privacy Policy

**Last updated: December 1, 2026**

XeFM is a dual-pane file manager that runs entirely on your own computer - or, as
XeFM Pocket, on your own Android device. It has no user accounts, no advertising, and
no analytics or telemetry of any kind. This policy covers both; what differs on
Android is in [XeFM Pocket (Android)](#xefm-pocket-android).

**The developer of XeFM does not collect, receive, store, or transmit any of your
personal information.**

---

## What XeFM stores on your device

XeFM keeps its settings and session state in a `.xefm` folder inside your home
directory. These files never leave your computer.

| Location | Contents |
|----------|----------|
| `~/.xefm/config.py` | Your settings: key bindings, fonts, colors, favorite directories, file associations, and configured external programs. |
| `~/.xefm/state.db` | Session state so XeFM reopens the way you left it: the directories shown in each pane, recently visited directories, search and filter history, window layout, and the selected theme. It also records running XeFM instances (process ID, start time, and your computer's hostname) so that multiple open windows do not overwrite each other's state. |
| `~/.xefm/ssh_sockets/` | Temporary connection sockets, created only while you are connected to a remote host over SSH. |
| `~/.xefm/tools/` | Optional helper programs that you choose to place there yourself. |

Some of this information — directory paths, filenames, and search terms — can be
personal in nature, because it reflects the files on your own machine. It is stored
locally, in files you own, and is readable only by you. You can delete any of it at
any time by removing the corresponding file or the entire `~/.xefm` folder.

A log file is written **only** when you explicitly start XeFM with the `--log-file`
option. It is off by default.

## Your files

XeFM reads, writes, copies, moves, renames, compares, and deletes files at your
direction — that is what a file manager does. All of this happens locally through your
operating system. The contents of your files are never uploaded, indexed by a remote
service, or sent to the developer.

## Network connections

XeFM does not connect to the internet on its own. It never checks for updates by
itself, never phones home, and never contacts any server operated by the developer.

XeFM makes a network connection **only when you explicitly ask it to**, and only to
the destination that request names:

- **SSH / SFTP** — When you open a remote path, XeFM runs your operating system's own
  `ssh` and `sftp` programs to connect to the host you named. Authentication uses your
  existing SSH configuration and keys (`~/.ssh`). XeFM does not store your passwords or
  private keys.
- **Amazon S3** — When you open an S3 path, XeFM uses the AWS SDK (`boto3`) to contact
  Amazon S3. Credentials come from your existing AWS configuration or environment
  variables. XeFM does not store your AWS credentials.

- **Check for Updates** (Help menu) — XeFM asks the Python Package Index
  (`pypi.org`) for the list of published XeFM versions. The request carries only
  the XeFM version in its User-Agent header. The Microsoft Store version does
  not offer this; the Store updates it.
- **Check for Extension Updates** and installing an extension — XeFM fetches
  the extension package from the location you gave it or that the package names
  (usually GitHub).
- **Sync Python Packages** — XeFM runs `pip`, which downloads the packages listed in
  `~/.xefm/requirements.txt` (and those your extensions need) from PyPI.

The Help menu's **Report an Issue…**, **Release Notes** and **XeFM Documentation**
only open a page in your web browser. A bug report form arrives with your XeFM
version, install type, operating system and terminal filled in; nothing is sent
until you read it and submit it yourself on GitHub.

In every case the connection is directly between your computer and the service you
chose, and any data transferred is governed by that service's own terms and privacy
policy. The developer of XeFM has no access to these connections or their contents.

## External programs

XeFM can launch other applications — an editor, a viewer, a terminal — according to
the file associations and programs you configure. When it does, it passes the relevant
file paths to that program. Anything that program then does with your data is covered
by its own privacy policy, not this one.

## XeFM Pocket (Android)

XeFM Pocket is the same XeFM, and everything above applies to it, with these
differences.

**Where it keeps its data.** Its settings, session state and SSH files are kept in the
app's own private storage on your device, which no other app can read: what is
`~/.xefm` above, and its own `~/.ssh` (the SSH keys you create in the app and the
hosts you add). Uninstalling the app, or clearing its storage in Android's settings,
deletes them. Your files in shared storage are not touched by either.

**Permissions it asks for, and what for.**

| Permission | Why |
|------------|-----|
| All files access | To browse and manage the files and folders you choose anywhere in shared storage, as a file manager does. It is used only for what you do in the app. If you refuse it, XeFM Pocket works within its own storage. |
| Notifications | To tell you when a copy or another job you started finishes while the app is out of sight. |
| Foreground service (data sync) | To keep a copy or a transfer you started running when you switch away; its notification says what is running. |
| Network access | Only for the connections listed below that you ask for. |
| Reorder tasks | To keep the keyboard and gamepad on the file panes after a window opens on the other screen of a dual-screen device. |

**Network connections.** XeFM Pocket connects to the internet only for an SSH or SFTP
connection to a host you named, using the OpenSSH that comes with the app. It does
not check for updates (the app store updates it), does not download extensions or
Python packages, and has no Amazon S3 support. The Help menu's links open your
browser, as above. A terminal session runs the commands you type, and what they do
on the network is up to them.

**Other apps and the clipboard.** When you open or share a file with another app,
Android passes that app access to that one file. When you copy text, it goes to
Android's clipboard, where other apps can read it as with any copy on your device.

## Sharing and selling of data

The developer of XeFM receives no data from the application, and therefore has nothing
to share, sell, or disclose to anyone, including advertisers, data brokers, and law
enforcement.

## Children's privacy

XeFM is a general-purpose utility. It collects no information from anyone, including
children under 13.

## Changes to this policy

If this policy changes, the updated version will be published at this address and the
"Last updated" date above will be revised.

## Contact

Questions about this policy can be raised as an issue at
<https://github.com/crftwr/xefm/issues>, or sent to craftware@gmail.com.
