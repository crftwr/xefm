# XeFM Pocket on Google Play — release preparation

What publishing XeFM Pocket on Google Play asks for, what is ready, and what
is still to be decided. Written 2026-11-30 and brought up to date 2026-12-12, before the Play
Console account existed; brought up to date again 2026-12-24, when the app was
set up in Play Console, sent for review with its first closed-test release
and approved the same day. The sections say what was actually entered.

Build side: [android_app/README.md](../../android_app/README.md) ("Release
builds and signing"). The app itself: [ANDROID_APP_SYSTEM.md](ANDROID_APP_SYSTEM.md).

## 1. Status

| Item | State |
|---|---|
| Signed AAB | Ready: `make android-aab` (released PuiKit from PyPI, key from `keystore.properties`, ~79 MB, both ABIs); checked 2026-12-12 with 1.20.0 |
| Developer account | Decided 2026-12-12: a new **personal** account (§7) - so a closed test of 12 testers for 14 days comes before production (§8) |
| Signing key | Made 2026-12-06 (alias `xefm`); the GitHub preview APKs are signed with it, and Play App Signing holds this same key since 2026-12-24 (§9) |
| targetSdk | 36 (#1082), what Play requires since 2026-08-31; native libraries 16 KB-aligned |
| Version | XeFM's `__version__`; versionCode worked out from it (`build.gradle.kts`, android_app/README.md) |
| App icon | Desktop icon in `res/mipmap-*`; the 512x512 Play icon is `src/main/ic_launcher-playstore.png` (`tools/make_icons.py`) |
| Store listing text | `android_app/play/listing/en-US/` (§10); English only for now; entered 2026-12-24 |
| Feature graphic, screenshots | Uploaded 2026-12-24 (§10) |
| All files access declaration | Submitted 2026-12-24 (§2) |
| Foreground service declaration | Submitted 2026-12-24 with two videos (§3); the app handles Android 15's dataSync timeout |
| Data safety form | Submitted 2026-12-24: no data collected or shared (§4) |
| Privacy policy | Ready: PRIVACY.md, published at https://crftwr.github.io/xefm/PRIVACY.html (§5) |
| Downloaded code (extensions) | Decided 2026-11-30: XeFM Pocket fetches no code (§6, #1081) |
| Content rating, target audience | Filled in 2026-12-24 (§11) |
| Internal test | 1.21.0 (versionCode 1210099) since 2026-12-24 |
| Closed test | Live since 2026-12-24 with 1.21.0; collecting 12+ testers for 14 days in a row (§8) |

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

Submitted 2026-12-24 as a **core function** (file management), with the
text split into Play's two boxes: the feature ("File management. XeFM is a
dual-pane file manager: ... Managing the user's own files across the whole
device is the app's core purpose.") and the technical reason (the SAF /
MediaStore paragraph). No video was attached.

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

Submitted 2026-12-24. The form asks which kinds of work the service does,
each with a link to a video (YouTube; give the `watch?v=` form, not
`shorts/`). The links are for Play's reviewers and are not kept here. Two
kinds were checked:

| Kind | What the video shows |
|---|---|
| Network processing - other | A 1.2 GB SFTP upload sent to the background, the "Copy" notification shown |
| Local processing - other | A zip of the same files made in the background |

Both were recorded on the `pocket-fold` emulator's outer display
(`screenrecord --display-id`), with an sshd started in the emulator as user
`shell` on 127.0.0.1:2222 the way `run_test_sshd.sh` does; captions and the
speed-up were put on with ffmpeg. A release build is not debuggable, so the
app-side ssh key and `Host` entry were set up from XeFM's own terminal.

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

## 5. Privacy policy

Play needs a privacy policy URL for an app that asks for a sensitive
permission. XeFM's own [PRIVACY.md](../../PRIVACY.md), written for the
Microsoft Store and served by GitHub Pages at
<https://crftwr.github.io/xefm/PRIVACY.html>, covers XeFM Pocket too: its
"XeFM Pocket (Android)" section says where the app keeps its data, why it
asks for each permission (all files access, notifications, the dataSync
foreground service, network, reorder tasks), that it connects only for SSH /
SFTP the user asks for (no update check, extensions, Python packages or S3:
§6), and what other apps and the clipboard see. Keep it in step with the
manifest's permissions and with §4's data safety answers.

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

## 7. The developer account: personal

Decided 2026-12-12: XeFM goes on Play from a new **personal** developer
account, not an organization one (no D-U-N-S number, no company). The 2014
account `craftware` was closed for inactivity in 2021 and cannot be restored,
so this is a new account, created after 2023-11-13 and under the closed-test
rule of §8. It is made from a new Google account, not the one that held the
2014 account. That account was closed for inactivity, not for a policy
violation, so the new one is not a "related account" of a terminated
developer; the identity verification will still name the same person.

What a personal account shows on the store (Play Console Help, "Creating a
developer account for personal use"; read 2026-12-12, check the console's
own wording when signing up):

- **Developer name** - chosen freely, changeable later: `craftware` keeps the
  name the desktop builds and the GitHub organization use.
- **Legal name** and **country** - from the payments profile, verified
  against an ID. The legal name is shown on the app's page; that is the cost
  of a personal account, and a team name in its place needs an organization
  account.
- **Developer email** - shown; a dedicated address (not the personal one)
  keeps the listing's mail apart.
- **Address and phone** - shown only for a *trader* (an app that is sold,
  sells in-app or shows ads, under the EU DSA). XeFM is free with no ads or
  purchases: declare **not a trader** when Play asks (every developer is asked
  by 2027-02-01), and the address stays private.

In-app purchases may come later (the user, 2026-12-12). Then XeFM becomes a
trader's app, and a personal account shows its **full address and phone
number** on the store (in "App support", for every country, from
2027-03-01). Whether a business address can stand in for the home address
on a personal account is not stated by Google (read 2026-12-12). Two ways
out at that point, decided then, not now:

1. Stay personal and publish the address (after checking whether a
   business address is accepted).
2. Move the app to an organization account (a company with a D-U-N-S
   number) through Play's app transfer: the package name, signing key,
   users and reviews go with the app; orders made before stay with the old
   account. An organization account needs no closed test of its own.

Until purchases exist, nothing here changes: the app is free and not a
trader's. In Japan, selling to consumers also brings the 特定商取引法
seller disclosure, to be looked at with option 1.

Signing up: $25 once, identity verification (an ID document), a phone
number and the developer email verified, and the account must show it holds
a real Android device (Play Console's app on a phone signed in to the
account).

### Android developer verification

From 2026 Android installs, on certified devices, apps from a verified
developer only - sideloaded APKs included (rolled out by region from
September 2026, everywhere in 2027). The Play Console account is that
verification: an app created in Play Console registers its package name,
and a package distributed outside Play is registered on the console's
**Android developer verification** page (Account management > Android
developer verification) with the public certificate of its signing key.

Done, with nothing to enter: checked 2026-12-25, the page lists
`dev.xefm.pocket` as registered, with four verified keys. One of them is the
release key (SHA-256 `bd3f5f...29de`, the one `release_apk.sh` prints and the
GitHub APKs are signed with), which Play App Signing holds since §9; the
others are keys Play uses itself, such as the one it assigned at app
creation. So the GitHub APK keeps installing on devices where verification
is enforced (four countries since 2026-09-30, worldwide from 2027). A new
key for distribution outside Play would be added with **Add key** on the
package's page.

## 8. Closed test

A personal account created after 2023-11-13 applies for production only
after a closed test with **at least 12 testers opted in for the last 14 days
in a row** (Play Console Help, "App testing requirements for new personal
developer accounts"). Internal and open testing do not count. Then Play asks
a few questions about the test (how testers were found, what they reported,
what changed) and reviews the production application, about a week.

- Track: **Closed testing - Alpha**, all countries, testers from the
  Google Group **xefm-pocket-testers** (https://groups.google.com/g/xefm-pocket-testers):
  anyone can join, members and posts visible to the owner only. Each tester
  joins the group, opts in at https://play.google.com/apps/testing/dev.xefm.pocket
  and installs from Play; the opt-in page works only for a group member.
  A tester who opts out drops from the count, so aim for 15 or more.
  Feedback goes to the GitHub issues. The steps for testers are the user
  page [XEFM_POCKET_INSTALL_FEATURE.md](../XEFM_POCKET_INSTALL_FEATURE.md),
  which the README's Android button leads to.
- An internal test alone cannot be sent for review: the publishing
  overview stays locked until a closed-test release exists. The store
  listing, the declarations and the first closed-test release went to
  review together (2026-12-24, 15 changes) and were approved the same day.
  Managed publishing is off, so an approved change goes live at once.
- Testers: people with an Android device, ideally a few with a dual-screen
  handheld. Where to ask: Discussion #1059, the README, people who already
  run the GitHub APK. A tester who has the GitHub APK installed can install
  the Play build over it, since both are signed with the same key (§9).
- Keep a short log of what testers report and what each test build changed:
  the production application asks for it.
- Builds: `make android-aab` at a release tag, as `make android-apk` is -
  not `build.sh bundle`, which packs the `../puikit` checkout. Each upload
  needs a new versionCode, which XeFM's version already gives.

## 9. Play App Signing with the existing key

Play App Signing: on, with **the existing key** - the one in
`keystore.properties` that signs the APKs on the GitHub Releases - not a key
Play generates; otherwise a user who sideloaded the preview cannot update to
the Play app without uninstalling it.

What happened on 2026-12-24, and what to do for another app:

1. Creating the app in Play Console asks nothing about signing: Play
   **assigns a Google-generated key** to the app at once. It can be changed
   only until the first release is uploaded, so change it first.
2. **Test and release > App integrity > App signing > Change app signing
   key**, choose **Export and upload a key from Java keystore** (the
   "provide a copy" option). It hands out Google's `pepk.jar` and an
   encryption public key (`encryption_public_key.pem`). Run (after
   `source android_app/env.sh`):

   ```bash
   java -jar pepk.jar --keystore=$HOME/keys/xefm-android.jks --alias=xefm \
       --output=temp/xefm-play-key.zip --include-cert --rsa-aes-encryption \
       --encryption-key-path=encryption_public_key.pem
   ```

   It asks for the store password, then the key password. The keystore is
   PKCS12, which has one password for both: give the store password twice.
3. Upload the zip and delete it, and `pepk.jar` and the `.pem` with it.
   Check that the SHA-256 of the app signing key the page now shows is the
   keystore's (`keytool -list -v -keystore ... -alias xefm`); it is
   `BD:3F:5F...:29:DE`.
4. Upload the first AAB (`make android-aab`, signed with the same key). The
   same key also serves as the upload key; a separate upload key can be
   registered later and reset if lost, the app signing key cannot.

An upload warns that the bundle has native code without debug symbols. The
native libraries (`libssh.so`, `libsftp.so`, `libarchive.so`, ...) come
prebuilt and stripped into `build/stage/jniLibs/`, so `ndk {
debugSymbolLevel }` would add nothing; the warning only means native crash
reports in Play Console show addresses, not function names.

## 10. Store listing

- App name: **XeFM**, as on the home screen - "Pocket" is a name for these
  pages only, never on the device or the store. 30 characters at most; a descriptor
  ("XeFM - Dual-pane File Manager", 29) is allowed if search needs one.
- Text: drafts in `android_app/play/listing/en-US/` (`title.txt`,
  `short_description.txt` up to 80 characters, `full_description.txt` up to
  4000), kept next to the build so they move with the app. They claim only
  what the Android build does: no AI agents, no extension downloads.
  Japanese and other languages come with the Pocket translations.
- Graphics: the 512x512 icon (`src/main/ic_launcher-playstore.png`), a
  1024x500 feature graphic, up to 8 phone screenshots, and 7-inch and
  10-inch tablet screenshots. The phone and both tablet slots take 16:9 or
  9:16 only (16:10 is refused); the foldable slot takes open 1:1, open 4:3
  and folded 10:16. What was uploaded 2026-12-24: phones in portrait and
  landscape, two Retroid Pocket Duo top screens, an on-screen keyboard in
  portrait, tablets both ways, the foldable's three, themes with
  animations (Pelagic, Crystal, Earth, Blocks). The listing video is
  https://www.youtube.com/watch?v=yfuVTaxjUP0. The AI asset declaration:
  no labels (no generated images).
- Category: Tools. Contact email: the developer email of §7. Website:
  https://github.com/crftwr/xefm.

## 11. Play Console forms

What was entered 2026-12-24:

- App access: no login, nothing to provide. Ads: none. Advertising ID: not
  used (the merged manifest has no `AD_ID` permission).
- Content rating: category "All other app types", every question No -
  ESRB Everyone, ClassInd L.
- Target audience: 18 and over only; the box that restricts users Google
  judges to be minors left unchecked.
- Data safety (§4): no data collected, none shared.
- Government, financial, health app: no. News app: no.
- Category: Tools. Privacy policy: §5.
- Permissions declarations: §2, §3.

## Open questions

- How many closed-test testers have a dual-screen handheld.
