# XeFM Pocket（Android）のインストール

[English](XEFM_POCKET_INSTALL_FEATURE.md) \| 日本語

Android で動く XeFM、[XeFM Pocket](XEFM_POCKET_FEATURE.ja.md) は、Google Play でクローズドテスト中です。テストに参加すると、Play ストアからインストールでき、新しいバージョンもアップデートとして届きます。Play ストアのない端末や、Play ストアを使いたくない場合は、代わりに GitHub Releases から APK をインストールしてください。どちらの方法でも、Android 10 以降が必要です。

## Google Play のテストに参加する

Google Play は、新しいデベロッパーのアプリを、12 人以上のテスターが 14 日間インストールし続けてからでないと公開しません。テスターお一人お一人が力になります。

1. Google グループ [xefm-pocket-testers](https://groups.google.com/g/xefm-pocket-testers) に、端末の Play ストアで使っている Google アカウントでログインして参加します。誰でも参加でき、メンバーが誰かはグループのオーナーにしか見えません。
2. 同じアカウントでテストページ [play.google.com/apps/testing/dev.xefm.pocket](https://play.google.com/apps/testing/dev.xefm.pocket) を開き、**テスターになる**（Become a tester）を選びます。このページはグループに入っているアカウントでしか使えず、参加した直後は数分待つ必要があることがあります。
3. [Play ストア](https://play.google.com/store/apps/details?id=dev.xefm.pocket)から XeFM をインストールします。テストページのリンクからでも、端末で検索してもかまいません。少なくとも 14 日間はインストールしたままにしてください。

不具合やアイデアは [GitHub の Issues](https://github.com/crftwr/xefm/issues) で知らせてください。テストをやめるときは、同じテストページで **プログラムから退出**（Leave the program）を選びます。

## GitHub Releases から APK をインストールする

[XeFM の各リリース](https://github.com/crftwr/xefm/releases/latest)の **Assets** に、アプリが `XeFM-<バージョン>-android.apk` として添付されています。

1. 端末のブラウザーで最新のリリースを開き、`XeFM-<バージョン>-android.apk` をタップしてダウンロードします。
2. ダウンロードしたファイルを、ブラウザーのダウンロード一覧かファイルアプリから開きます。
3. このソースからのインストールは許可されていないと表示されたら、**設定** を選んで **この提供元のアプリを許可** をオンにし、戻ってインストールします。

APK は自動ではアップデートされません。アップデートするには、次のリリースの APK を同じ方法でインストールします。今の XeFM に上書きでインストールされ、設定はそのまま残ります。

APK と Play 版は同じ鍵で署名されているので、アンインストールせずに行き来できます。APK の上に Play 版を、Play 版の上に同じかそれより新しいバージョンの APK をインストールでき、どちらでも設定は残ります。
