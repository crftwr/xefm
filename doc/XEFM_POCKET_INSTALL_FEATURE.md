# Installing XeFM Pocket (Android)

English \| [日本語](XEFM_POCKET_INSTALL_FEATURE.ja.md)

[XeFM Pocket](XEFM_POCKET_FEATURE.md) - XeFM on Android - is in a closed
test on Google Play. Join the test to install it from the Play Store and
get each new version as an update. On a device without the Play Store, or
if you would rather not use it, install the APK from GitHub Releases
instead. Either way it needs Android 10 or later.

## Join the Google Play test

Google Play publishes an app from a new developer only after at least 12
testers have kept it installed for 14 days, so every tester counts.

1. Join the Google Group
   [xefm-pocket-testers](https://groups.google.com/g/xefm-pocket-testers),
   signed in with the Google account the device's Play Store uses. Anyone
   can join, and only the group's owner sees who is in it.
2. Open the test page,
   [play.google.com/apps/testing/dev.xefm.pocket](https://play.google.com/apps/testing/dev.xefm.pocket),
   with the same account and choose **Become a tester**. The page only
   works for an account that is in the group, and a new member may have to
   wait a few minutes for it.
3. Install XeFM from the
   [Play Store](https://play.google.com/store/apps/details?id=dev.xefm.pocket),
   from the test page's link or by searching for it on the device. Keep it
   installed for at least 14 days.

Report bugs and ideas in the
[GitHub Issues](https://github.com/crftwr/xefm/issues). To leave the test,
choose **Leave the program** on the same test page.

## Install the APK from GitHub Releases

Each [XeFM release](https://github.com/crftwr/xefm/releases/latest) carries
the app as `XeFM-<version>-android.apk` under **Assets**.

1. On the device, open the latest release in a browser and tap
   `XeFM-<version>-android.apk` to download it.
2. Open the downloaded file, from the browser's downloads or the Files app.
3. When Android says installing from this source is not allowed, choose
   **Settings**, turn on **Allow from this source**, and go back to install.

The APK does not update itself: to update, install the next release's APK
the same way. It installs over the one you have and keeps your settings.

The APK and the Play build are signed with the same key, so you can switch
between them without uninstalling: install the Play build over the APK, or
an APK of the same or a later version over the Play build, and your
settings stay.
