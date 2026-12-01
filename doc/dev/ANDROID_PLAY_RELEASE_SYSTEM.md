# XeFM Pocket on Google Play — release preparation

What publishing XeFM Pocket on Google Play asks for, what is ready, and what
is still to be decided. Written 2026-11-30, before any Play Console account
exists for it; the policy summaries were read then and are to be checked
again against Play Console's own wording when the forms are filled in.

Build side: [android_app/README.md](../../android_app/README.md) ("Release
builds and signing"). The app itself: [ANDROID_APP_SYSTEM.md](ANDROID_APP_SYSTEM.md).

## 1. Status

| Item | State |
|---|---|
| Signed AAB | Ready: `build.sh bundle`, key from `keystore.properties` (~81 MB, both ABIs) |
| Upload key | **To make** (the user; README has the `keytool` line) |
| targetSdk | **35; Play needs 36** for new apps since 2026-08-31 (Open questions) |
| Version | `pocketVersionCode` / `pocketVersionName` in `gradle.properties` (1 / 0.1) |
| App icon | Desktop icon in `res/mipmap-*`; Play wants a 512x512 PNG too (`tools/make_icons.py` can render it) |
| All files access declaration | Draft below (§2) |
| Foreground service declaration | Draft below (§3); the app now handles Android 15's dataSync timeout |
| Data safety form | Draft answers below (§4) |
| Privacy policy | Draft below (§5); needs a public URL |
| Downloaded code (extensions) | Decided 2026-11-30: XeFM Pocket fetches no code (§6, #1081) |
| Store listing, content rating, target audience | To fill in Play Console (§7) |
| Closed test | A new personal developer account must run one before production (§7) |

## 2. All files access (`MANAGE_EXTERNAL_STORAGE`)

Play allows the permission for apps whose core purpose needs broad file
access, and names **file managers** among them; the app must still submit the
Permissions Declaration Form and say why the Storage Access Framework and
MediaStore are not enough. XeFM Pocket qualifies on its core purpose. Draft
for the form:

> XeFM Pocket is a dual-pane file manager. Its core function is to browse,
> copy, move, rename, delete, compare and edit files and folders anywhere in
> shared storage, chosen by the user, including folders other apps created
> (Download, DCIM, Documents, Android-wide project folders). It works on plain
> paths: it compares two folders entry by entry, copies whole trees with
> their timestamps, watches folders for changes, opens archives in place and
> runs the user's command-line tools (ssh, an editor, a shell) on the files.
> The Storage Access Framework grants one document tree at a time through a
> content URI and gives no file paths, so a tree copy, a folder comparison,
> a terminal working in the same folder, and change notification cannot work
> through it; MediaStore covers media files only. The permission is asked
> for when the app starts on a device that has not granted it, with an
> explanation, and the app keeps working within its own storage if it is
> refused.

Play's review usually asks for a short video of the core flow: open the app,
grant the permission, copy a folder from Download to Documents, compare two
folders. The emulator recording set-up of ANDROID_APP_SYSTEM.md §6 can make
it.

## 3. Foreground service (`dataSync`)

`WorkService` runs while a job (copy, transfer) is under way so Android keeps
the process when the app is out of sight; its notification names the job.
Play asks apps targeting Android 14+ to declare each foreground service type
in Play Console with its use and a video. Draft:

> Type: dataSync. Used only while a file operation the user started is
> running - copying or moving files, transferring to or from an SFTP server
> - so it completes when the user switches away. It starts when the
> operation starts and stops when the last one ends; the notification shows
> what is running. Stopping it would interrupt the user's copy.

Android 15 gives `dataSync` 6 hours in the background per 24 hours. The
service now stops itself in `onTimeout` (an app that does not is ended with
an exception), and `MainActivity.backgroundWork` no longer crashes when
Android refuses to start it; the job carries on without the keep-alive until
the app is brought back. Not exercised on the emulator (it needs a job
running in the background past the limit); `adb shell am compat enable
FGS_INTRODUCE_TIME_LIMITS dev.xefm.pocket` with a shortened timeout can,
once a long job is set up.

## 4. Data safety

The app has no analytics, no ads, no accounts and no server of the
developer's. What leaves the device does so at the user's request, to the
place the user names:

| Traffic | To | Answer |
|---|---|---|
| SFTP / SSH sessions | Servers the user configures | Not collected by the developer: user-directed transfer to the user's own server |
| Extension install / update check | - | Not in XeFM Pocket (§6) |
| XeFM update check | - | Not in XeFM Pocket (§6) |
| Opening a file in another app | That app, through Android's share/open intent | User-initiated; not collected |

Draft answers: *Does your app collect or share any of the required user data
types?* **No.** *Is all of the user data collected by your app encrypted in
transit?* Not applicable (none collected); SSH/SFTP is encrypted anyway.
*Do you provide a way for users to request that their data is deleted?* Not
applicable. If Play's reviewer reads the SFTP transfer as collection, the
type is "Files and docs", not shared, not required, user-initiated.

## 5. Privacy policy (draft)

Play needs a privacy policy URL for an app that asks for a sensitive
permission. A page on the docs site or the repository would do. Draft:

> **XeFM Pocket privacy policy**
>
> XeFM Pocket is a file manager. It does not collect, store or share any
> personal information with its developer or anyone else. It has no
> analytics, advertising or tracking, and no account.
>
> The app reads and changes files on your device because that is what you
> use it for; it asks for access to all files for that purpose only. Files
> leave your device only when you send them: to an SSH/SFTP server you
> configured, or to another app you open them with. Connection settings and
> keys you create stay on your device, in the app's private storage.
>
> Contact: (the project's issue tracker or e-mail).

## 6. Downloaded code: extensions, Python packages, update check

Play's Device and Network Abuse policy forbids an app to download executable
code from anywhere but Google Play; code run in an interpreter that gives only
*indirect* access to Android APIs (JavaScript in a WebView is Play's example)
is exempt. XeFM's extensions are Python run by Chaquopy, which can call any
Java API directly (`from java import jclass`), so the exemption is doubtful.
Today the Android build has every desktop path for fetching code:
**Install Extension** from `https://` and `github:` sources, **Check for
Extension Updates** / upgrade, and Python package installs for extensions.

Options:

1. **A Play build that fetches no code.** A build flag (set by
   `build.sh bundle`) hides network installs and upgrades of extensions and
   Python packages and XeFM's own update check. Extensions the user places
   in the extensions folder themselves, and `config.py`, still load: that
   is the user's own code, not code the app downloaded. Lowest review risk.
2. **Keep everything and explain it in review.** Extensions are opt-in,
   chosen by the user, from a source the user names, shown and checked
   before install. Possible, but a rejection or a later takedown costs more
   than option 1.
3. **Distribute outside Play only** (GitHub releases APK, F-Droid-style).
   No restriction, but no Play reach.

**Decided (2026-11-30): 1, for every XeFM Pocket build** (#1081) - whether
Python extensions are exempt has no answer yet, so the app does not lean on
it. `updates.install_kind()` is `"android"` on Android and
`updates.fetches_code()` false there: Install Extension refuses `github:`
and `https://` sources (also through `xefmctl ext install`) before anything
is downloaded, and Check for Extension Updates, Sync Python Packages and
Check for Updates log why and do nothing; their menu items are left out. A
package on the device (a folder or a `.zip`) still installs, and `config.py`
runs. Revisit if Play's policy, or a reviewer, says Python extensions are
fine - then a GitHub-release APK could fetch again while the Play build does
not.

## 7. Play Console checklist

- Developer account: a new **personal** account must run a closed test with
  at least 12 testers opted in for 14 days in a row before it can apply for
  production (Play's rule since late 2023; 12 since late 2024 - check the
  current number). An organization account is exempt but needs a D-U-N-S
  number.
- Store listing: short and full description, 512x512 icon, 1024x500
  feature graphic, at least two phone screenshots (the emulator's two
  displays can provide them), category Tools.
- Content rating questionnaire (no user-generated content shared, no
  violence: expected "Everyone"), target audience 18+ or 13+ (not children),
  ads: none, news app: no, government app: no.
- Data safety (§4), permissions declarations (§2, §3), privacy policy URL (§5).
- App access: no login, nothing to provide.
- Play App Signing: on (default for new apps); the key in
  `keystore.properties` is the upload key.

## Open questions

- Where the privacy policy is hosted.
- Personal or organization developer account (decides the closed test).
- **`targetSdk` must be 36.** Since 2026-08-31 Play takes new apps and
  updates only when they target Android 16 (API 36); the app targets 35.
  Raising it needs SDK platform 36 in `install_toolchain.sh` (`POCKET_API`)
  and a check of Android 16's target-36 behavior on an API 36 emulator image:
  edge-to-edge can no longer be opted out of (the fullscreen theme, insets on
  the panes and the control panel), and on large screens orientation and
  resizability requests are ignored.
