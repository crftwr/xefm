# 表示言語

[English](LOCALIZATION_FEATURE.md) \| 日本語

XeFM のメニューとアクションの説明は、使っている言語で表示できます。拡張機能も、それぞれの翻訳を同梱できます。言語は、指定しなければ OS の言語に従います。

| 言語 | `LANGUAGE` |
|---|---|
| English（英語） | `'en'` |
| 日本語 | `'ja'` |
| 简体中文（中国語・簡体字） | `'zh-Hans'` |
| 繁體中文（中国語・繁体字） | `'zh-Hant'` |
| 한국어（韓国語） | `'ko'` |
| Español（スペイン語） | `'es'` |
| Français（フランス語） | `'fr'` |
| Deutsch（ドイツ語） | `'de'` |
| Português do Brasil（ポルトガル語・ブラジル） | `'pt-BR'` |
| Русский（ロシア語） | `'ru'` |
| Italiano（イタリア語） | `'it'` |
| Nederlands（オランダ語） | `'nl'` |
| Polski（ポーランド語） | `'pl'` |
| Türkçe（トルコ語） | `'tr'` |
| Українська（ウクライナ語） | `'uk'` |
| Svenska（スウェーデン語） | `'sv'` |
| Tiếng Việt（ベトナム語） | `'vi'` |
| Bahasa Indonesia（インドネシア語） | `'id'` |
| ไทย（タイ語） | `'th'` |

日本語訳は確認済みです。それ以外は機械で下訳したもので、ネイティブスピーカーによる修正を待っています。`xefm/locales/<言語>.toml` への Issue や Pull Request を歓迎します。

## 翻訳される範囲

このリリースで翻訳されるのは次のものです。

- メニューバーとそのサブメニュー、ファイルとフォルダーのコンテキストメニュー
- 各アクションの 1 行の説明。**コマンドパレット**とアクションのヘルプページに表示されます

ダイアログ、ログペインのメッセージ、ステータスバー、**キーボードショートカット**のヘルプは、まだ英語です。これらは今後のリリースで翻訳します。まだ翻訳されていないものは英語で表示されるため、一部だけ翻訳された画面では 2 つの言語が混ざります。

次のものは常に英語のままです。

- `config.py` に入力するアクション名（`copy_files`）、設定項目の名前（`KEY_BINDINGS`）、テーマ名、キー名
- XeFM がターミナルやファイルに書き出すもの。`xefm` コマンド、ログファイル、`xefmctl` が AI エージェントに返す内容です

## 言語を選ぶ

`config.py` の `LANGUAGE` 設定で選びます。

```python
LANGUAGE = 'auto'   # follow the OS (the default)
LANGUAGE = 'en'     # English
LANGUAGE = 'ja'     # Japanese - or any code in the table above
```

`'auto'` では、XeFM は OS の言語を使います。ターミナルではロケール変数（`LC_ALL`、`LC_MESSAGES`、`LANG`）が優先されるため、`LANG=ja_JP.UTF-8` なら日本語、`zh_TW` なら中国語（繁体字）になります。これらの変数がない場合（デスクトップアプリでは通常こちらです）は、OS の優先言語を読みます。macOS では **システム設定 → 一般 → 言語と地域** の先頭の言語、Windows では表示言語です。XeFM に翻訳がない言語では英語で表示されます。

変更は **ツール → 設定を再読み込み**（Tools → Reload Configuration）で、再起動せずに反映できます。

## メニューの文字

ターミナルと Windows のデスクトップアプリでは、`Alt` と文字キーでメニューを開き、文字キーで項目を選べます。どの文字で選べるかは名前の頭文字で決まります。アルファベットで書く言語（スペイン語、ロシア語など）では、訳した名前自身の頭文字です。たとえばスペイン語の **Archivo** は `Alt-A` です。メニューバーの見出しで頭文字が重なるときは、Windows のその言語版と同じく、片方が名前の中の別の文字を使います。スペイン語の **Ayuda** は `Alt-U` です。日本語、中国語、韓国語、タイ語では英語の頭文字のままで、Windows と同じように名前のあとにその文字を表示します。たとえば **ファイル(F)**、**反対側のペインへコピー(C)** のようになり、`Alt-F` は英語と同じくファイルメニューを開きます。macOS のメニューバーには、他の Mac アプリと同じく文字は表示されません。

## 拡張機能

拡張機能のメニュー項目とアクションの説明は、その拡張機能が翻訳を同梱していればその言語で、なければ英語で表示されます。

### 拡張機能を翻訳する

テキストは、`xefm-extension.toml` と同じ場所にある `locales/` フォルダーのカタログに書きます。`en.toml` に英語を書き、それ以外の言語はその言語の名前のファイル（`ja.toml`）に書きます。各エントリには ID があり、テキストの種類ごとのテーブル（`menu`、`button`、`title`、`label`、`action`、`message`、`prompt`）にまとめます。

```toml
# locales/en.toml
[message]
"hash.done" = "Hashed {count} files"

[prompt]
"hash.overwrite" = "Overwrite {name}?"
```

```toml
# locales/ja.toml
[menu]
"hash.compute" = "ハッシュを計算…"     # your [contributes.menus] label

[action]
"hash.compute" = "選択したファイルのハッシュを計算"   # its description

[message]
"hash.done" = "{count} 個のファイルのハッシュを計算しました"

[prompt]
"hash.overwrite" = "{name} を上書きしますか？"
```

コードでは、パッケージの翻訳オブジェクト `tr` からテキストを取得します。

```python
from xefm.user_api import extension

def compute(ctx):
    tr = extension(__name__).tr
    ...
    ctx.message(tr.message("hash.done", count=len(paths)))
```

`[menu]` の訳では、文字の前に `&` を置くと、その文字が項目を選ぶキーになります（`"Ay&uda"` は「Ayuda」と表示されます）。`&&` は `&` そのものです。

種類ごとにメソッドがあります（`tr.menu`、`tr.button`、… `tr.prompt`）。ID と `{…}` に入れる値を渡すと、ユーザーの言語のテキストを返します。その言語に翻訳がない場合は英語を返します。

マニフェストのラベルと説明はすでに英語なので、`en.toml` にエントリは不要です。翻訳では、これらをアクション名で指定します。メニューのラベルは `[menu]`、説明は `[action]` に書きます。

`xefm ext check` は、コードで使っているのに `en.toml` にない ID（ID がそのまま表示されてしまいます）、どこからも使われていないエントリ、まだ翻訳されていないテキストを報告します。パッケージが git のチェックアウトであれば、英語のほうがあとから変更された翻訳も報告します。

## 関連項目

- [設定](CONFIGURATION_FEATURE.ja.md)
- [拡張機能](EXTENSIONS_FEATURE.ja.md)
- [メニューバー](MENU_BAR_FEATURE.ja.md)
- [コマンドパレット](COMMAND_PALETTE_FEATURE.ja.md)
