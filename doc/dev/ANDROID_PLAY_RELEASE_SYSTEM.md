# XeFM Pocket on Google Play — release preparation

What publishing XeFM Pocket on Google Play asks for, what is ready, and what
is still to be decided. Written 2026-11-30 and brought up to date 2026-12-12, before the Play
Console account exists; the policy summaries were read then and are to be checked
again against Play Console's own wording when the forms are filled in.

Build side: [android_app/README.md](../../android_app/README.md) ("Release
builds and signing"). The app itself: [ANDROID_APP_SYSTEM.md](ANDROID_APP_SYSTEM.md).

## 1. Status

| Item | State |
|---|---|
| Signed AAB | Ready: `make android-aab` (released PuiKit from PyPI, key from `keystore.properties`, ~79 MB, both ABIs); checked 2026-12-12 with 1.20.0 |
| Developer account | Decided 2026-12-12: a new **personal** account (§7) - so a closed test of 12 testers for 14 days comes before production (§8) |
| Signing key | Made 2026-12-06 (alias `xefm`); the GitHub preview APKs are signed with it, so Play App Signing must be given this same key (§9) |
| targetSdk | 36 (#1082), what Play requires since 2026-08-31; native libraries 16 KB-aligned |
| Version | XeFM's `__version__`; versionCode worked out from it (`build.gradle.kts`, android_app/README.md) |
| App icon | Desktop icon in `res/mipmap-*`; the 512x512 Play icon is `src/main/ic_launcher-playstore.png` (`tools/make_icons.py`) |
| Store listing text | Draft in `android_app/play/listing/en-US/` (§10); English only for now |
| Feature graphic, screenshots | To make (§10) |
| All files access declaration | Draft below (§2) |
| Foreground service declaration | Draft below (§3); the app now handles Android 15's dataSync timeout |
| Data safety form | Draft answers below (§4) |
| Privacy policy | Ready: PRIVACY.md, published at https://crftwr.github.io/xefm/PRIVACY.html (§5) |
| Downloaded code (extensions) | Decided 2026-11-30: XeFM Pocket fetches no code (§6, #1081) |
| Content rating, target audience | To fill in Play Console (§11) |
| Closed test | To run: 12+ testers opted in for 14 days in a row (§8) |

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
**Android developer verification** page with the public certificate of its
signing key. Register `dev.xefm.pocket` there with the release key's
certificate (SHA-256 `bd3f5f...29de`, the one `release_apk.sh` prints), so
the GitHub APK keeps installing on devices where verification is enforced,
whether or not the Play listing is out yet. As `dev.xefm.pocket` has already
been installed on devices, the console may ask for an APK signed with the key
as proof: `make android-apk` makes one.

## 8. Closed test

A personal account created after 2023-11-13 applies for production only
after a closed test with **at least 12 testers opted in for the last 14 days
in a row** (Play Console Help, "App testing requirements for new personal
developer accounts"). Internal and open testing do not count. Then Play asks
a few questions about the test (how testers were found, what they reported,
what changed) and reviews the production application, about a week.

- Track: **Closed testing**, a Google Group (or an email list) of the
  testers; each tester opts in from the test's web link and installs from
  Play. A tester who opts out drops from the count, so aim for 15 or more.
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
the Play app without uninstalling it. Play Console offers it when the app is
created: **Use a different app signing key > Export and upload a key from
Java keystore**, which hands out Google's `pepk.jar` and an encryption key;
run (after `source android_app/env.sh`)

```bash
java -jar pepk.jar --keystore=$HOME/keys/xefm-android.jks --alias=xefm \
    --output=temp/xefm-play-key.zip --include-cert --rsa-aes-encryption \
    --encryption-key-path=<the key Play Console gives>
```

and upload the zip; delete it after. Then the first AAB is uploaded signed
with the same key, which also serves as the upload key (a separate upload
key can be registered later and reset if lost; the app signing key cannot).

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
  1024x500 feature graphic, 2 to 8 phone screenshots (16:9 or 9:16, each side
  320-3840 px), and 7-inch / 10-inch tablet screenshots for the tablet
  listing. `screenshot.sh` takes both emulator displays; real-device shots
  of the Retroid Pocket Duo show the two-screen layout best.
- Category: Tools. Contact email: the developer email of §7. Website:
  https://github.com/crftwr/xefm.

## 11. Play Console forms

- Content rating questionnaire (no user-generated content shared, no
  violence: expected "Everyone"), target audience 18+ or 13+ (not children),
  ads: none, news app: no, government app: no.
- Data safety (§4), permissions declarations (§2, §3), privacy policy URL (§5).
- App access: no login, nothing to provide.

## Open questions

- The developer email for the listing: the new account's own address, or
  a separate one kept for contact (it is shown on the store).
- Who the closed-test testers are, and how many have a dual-screen handheld.
