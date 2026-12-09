# XeFM の設定

[English](CONFIGURATION_FEATURE.md) \| 日本語

## 概要

XeFM は Python で書かれた設定ファイルでカスタマイズします。初回起動時に XeFM がテンプレートからこのファイルを作成するので、それを編集して外観、動作、キーバインド、外部プログラムとの連携を変更します。以下で紹介するオプションはすべて設定クラスの実際の属性です。正式な定義と詳しいコメントは、テンプレートである `xefm/_config.py` を参照してください。

XeFM が作成するファイルには、使っているプラットフォームで何の効果もない設定（XeFM Pocket 以外でのゲームパッドの設定など）は含まれません。それらにも既定値は適用されており、必要ならテンプレートから書き足せます。

## 設定ファイルの場所

XeFM は設定を次の場所に保存します。

```
~/.xefm/config.py
```

初回起動時に、XeFM はこのファイルを既定の設定で作成します。どのテキストエディターでも編集できます。

`~/.xefm/extensions/` に置いた Python モジュールは、このファイルから import できます。[自分のモジュール](CUSTOMIZATION_FEATURE.ja.md#自分のモジュールxefmextensions)を参照してください。

## クイックスタート

```bash
# View it
cat ~/.xefm/config.py

# Edit it
vim ~/.xefm/config.py        # or: nano / code / your editor of choice
```

変更は次に XeFM を起動したときに反映されます。

## 設定の編集と再読み込み

XeFM から離れずに設定を編集して適用することもできます。どちらのアクションも **Tools** メニューにあります（既定ではどちらもキーに割り当てられていません）。

- **Edit Configuration…**（設定ファイルを編集）は、設定した `TEXT_EDITOR` で `~/.xefm/config.py` を開きます。ファイルがなければ、先にテンプレートから作成します。ターミナルのエディター（`vim` など）なら、保存して終了したときに XeFM が自動で再読み込みします。GUI のエディター（VS Code など）では編集の終わりを XeFM が判断できないので、保存してから **Reload Configuration** を実行してください。
- **Reload Configuration**（設定を再読み込み）は、エディターを開かずに `~/.xefm/config.py` をディスクから読み直して適用します。別のウィンドウでファイルを編集しているときに便利です。

どちらかのアクションをキーに割り当てるには、`KEY_BINDINGS` に追加します。

```python
KEY_BINDINGS = {
    'edit_config':   ['Y'],
    'reload_config': ['Ctrl-Y'],
}
```

再読み込みは、キーバインド、ファイルの関連付け、外部プログラム、お気に入り、確認メッセージ、テキストエディター／差分ツールの設定、テーマ、`MONO_FONT_NAME`／`FONT_SIZE`（デスクトップモード）に**その場で**反映されます。`UI_FONT_NAME`、ペインの分割比とログの高さの比率、ファイル監視の間隔は起動時に一度だけ読み込まれるので、反映されるのは**次回の起動時**です。再読み込みのたびに、XeFM はそのことをログに残します。

編集した設定に Python のエラーがあっても、XeFM はクラッシュせず、エラーをログに記録して内蔵の既定に戻ります。範囲外の値はそのまま適用されますが、`Config warning:` としてログに記録されます。

## 言語

```python
LANGUAGE = 'auto'   # 'auto' follows the OS; 'en', 'ja', 'zh-Hans', 'es', ... chooses one
```

メニューとアクションの説明、および翻訳を同梱している拡張機能の表示言語です。**ツール → 設定を再読み込み**（Tools → Reload Configuration）で反映されます。[表示言語](LOCALIZATION_FEATURE.ja.md)を参照してください。

## 外観

### フォント（GUI／デスクトップモードのみ）

これらはデスクトップモード（macOS／Windows ネイティブのバックエンド）で有効です。ターミナルのバックエンドはターミナルのフォントを使い、これらの設定項目を無視します。

```python
UI_FONT_NAME  = None   # proportional face for names/labels (None = bundled/OS default)
MONO_FONT_NAME = None  # monospaced face for the aligned grid (None = bundled default)
FONT_SIZE      = 12    # point size applied to BOTH faces (8-72)
```

`MONO_FONT_NAME` には等幅フォントを指定する必要があります。画面のグリッドの列幅は、このフォントから決まります。行の高さは 2 つのフォントのどちらも収まる高さになり、どちらのフォントの文字も同じベースラインに並ぶので、どの組み合わせでも行の中で揃います。`UI_FONT_NAME` のフォントが等幅フォントより背が高いと、行が高くなります。`MONO_FONT_NAME` と `FONT_SIZE` の変更は設定を再読み込みすると反映され、`UI_FONT_NAME` の変更は次回の起動時に反映されます。

`config.py` を編集せずに、しばらくのあいだ文字を大きくしたり小さくしたりするには、**表示 → 文字サイズ**（View → Font Size）の **大きく**、**小さく**、**既定のサイズ**（Larger、Smaller、Default Size）を使います。キーは[キーマッププリセット](KEYMAP_PRESETS_FEATURE.ja.md#すべてのキーの一覧)にあります。大きさは 1 ポイントずつ、8 から 72 の範囲で変わり、保存はされません。次回の起動時には `FONT_SIZE` の大きさに戻ります。`FONT_SIZE` を変更して再読み込みした場合も、その大きさに置き換わります。ターミナルではこのメニューはありません。ターミナル自身のフォント設定を使ってください。

### ターミナルのフォントが全角幅で描く記号（上級者向け）

ターミナルのフォントによっては（HackGen など）、`○ □ ★ ●` のような記号を全角幅で描きます。Unicode ではこれらの幅は「曖昧」とされており、ターミナルは各文字のあとに 1 桁しか進まないので、記号が次の文字に重なってしまいます。そうした文字を `WIDE_CHARS` に指定すると、XeFM はそれぞれに 2 桁を割り当てます。

```python
WIDE_CHARS = '○□★●'   # a string, or a list of single characters
```

- ターミナルの曖昧幅の設定は、既定の**半角（narrow）** のままにしてください。全角にすると、XeFM の枠、スクロールバー、影が崩れます。これらも曖昧幅の文字で描かれているためです。
- 指定するのは、使っているフォントが実際に全角幅で描く記号だけにしてください。ここに指定した文字をフォントが半角幅で描くと、そのあとに空白の桁が入ります。
- 罫線文字（`─ │ ┌` など）は指定しないでください。枠がばらばらになります。
- ASCII 文字と、もともと 2 桁の文字（漢字、かな）はそのまま扱われ、どの文字を無視したかがログに記録されます。
- この設定項目は起動時に読み込まれます。変更したら XeFM を再起動してください。設定の再読み込みでは反映されません。

この設定項目は生成される `config.py` には含まれていないので、自分で行を追加してください。PuiKit 1.12 以降が必要です。それより古い PuiKit では警告がログに記録され、設定は無視されます。

### テーマ／色

XeFM には内蔵テーマ（Dark+、Monokai、Dracula、Nord、Solarized、Gruvbox Dark、Light+、Solarized Light）が付属しています。実行中に **表示 → テーマ**（View → Theme）または **表示 → テーマ ▸ 次のテーマ**（View → Theme ▸ Next Theme）で切り替えられます。XeFM は Dark+ で起動し、最後に使ったテーマを再起動後も覚えています。`COLOR_SCHEME` のような文字列の設定項目はありません。代わりに、名前を付けた独自のテーマを登録します。

```python
THEMES = {
    'Ocean': {                    # builds on Dark+ by default
        'accent':     (0, 120, 160),
        'background': (18, 26, 32),
    },
}
```

テーマのキーの完全なリファレンス（GUI で使える、省略可能な CRT／蛍光体風の `post_effect` を含む）は[配色](COLOR_SCHEMES_FEATURE.ja.md)を参照してください。

## 表示とレイアウト

```python
SHOW_HIDDEN_FILES       = False  # show hidden files (toggle at runtime with toggle_hidden)
DEFAULT_LEFT_PANE_RATIO = 0.5    # left pane width as a ratio (0.1 - 0.9)
PANE_ARRANGEMENT        = 'side_by_side' # 'side_by_side', 'stacked' or 'auto' (stacked in an upright window)
DEFAULT_LOG_HEIGHT_RATIO = 0.25  # log pane height as a ratio (0.1 - 0.5)
LOG_PLACEMENT           = 'auto' # 'pane', 'tab' or 'auto' (the tab while the control panel is open)
DATE_FORMAT             = 'short'  # 'short' (YY-MM-DD HH:mm) or 'full' (YYYY-MM-DD HH:mm:ss)
SEPARATE_EXTENSIONS     = True   # show extensions in their own column
MAX_EXTENSION_LENGTH    = 5      # longer extensions stay with the filename
```

実行中は `[`／`]` でペインの分割位置を、`{`／`}` でログペインの高さを調整できます。`DEFAULT_LOG_HEIGHT_RATIO` は、ドラッグや `{`／`}` で調整していない間のログペインの高さを決めます。手で設定した高さは再起動後も保持され、設定より優先されます。`reset_log_height` アクションで設定した既定に戻ります（高さも再び設定に従うようになります）。レイアウトの比率は起動時に読み込まれるので、設定で変更したものは次の起動時に反映されます。

`PANE_ARRANGEMENT` は、2 つのファイルペインのウインドウでの並べ方を決めます。既定の `'side_by_side'` は、ウインドウの形にかかわらず左右に並べます。`'stacked'` は常に上下に並べます。`'auto'` では左右に並べ、ウインドウが横より縦に長い間は上下に並べます。縦に持ったスマートフォンのように、左右に並べると各ペインが数桁しか使えない場合のためで、ウインドウの向きが変わると並べ方も変わります。上下に並べたときは左ペインが上になり、`DEFAULT_LEFT_PANE_RATIO` は高さに占める割合になります。

`LOG_PLACEMENT` は、ログを表示する場所を決めます。`'pane'` ではファイルペインの下に表示します。`'tab'` では **アクティビティ**（Activity）タブに、バックグラウンドタスクと一緒に表示します。このタブはファイルマネージャーのタブの隣に常にあって閉じられないので、ペインがウインドウ全体を使えます。既定の `'auto'` は、[操作パネル](CONTROL_PANEL_FEATURE.ja.md)が開いている間は `'tab'`、それ以外は `'pane'` です。変更は **ツール → 設定を再読み込み** で反映されます。

`DATE_FORMAT` は、ファイルペインでの更新日時の表示形式を選びます。`'short'` は `YY-MM-DD HH:mm`（コンパクトで秒なし）、`'full'` は `YYYY-MM-DD HH:mm:ss`（4 桁の年と秒あり）です。どちらも ISO-8601 の順序で、長い形式では日付の列が自動で広がります。設定項目を編集したあと、**ツール → 設定を再読み込み**（Tools → Reload Configuration）を実行すれば再起動せずに反映されます。

## インクリメンタルサーチ（Migemo）

```python
MIGEMO_SEARCH    = True  # add Migemo (romaji -> Japanese) matches to incremental search
MIGEMO_MIN_LENGTH = 3    # shortest pattern handed to Migemo
```

Migemo を有効にすると、インクリメンタルサーチ（ファイルペイン、テキスト／差分ビューアー、絞り込みリストのダイアログ）で、入力したローマ字から日本語の名前にもマッチします。`kensaku` で `検索` が見つかります。通常のマッチングも常に行われ、glob パターン（`* ? [`）はワイルドカードとしての動作をそのまま保ち、`MIGEMO_MIN_LENGTH` より短いパターンには Migemo を使いません。[Migemo 検索](MIGEMO_SEARCH_FEATURE.ja.md)を参照してください。

## テキストビューアーのエンコーディング

```python
TEXT_ENCODINGS = ['utf-8', 'cp932', 'euc-jp', 'iso-2022-jp', 'latin-1']
```

テキストビューアーでエンコーディングを手動で選ぶとき（ビューアーの `change_encoding`）に表示される候補です。自動判定は内蔵されていて、常にそれが既定です。このリストは、判定がファイルのエンコーディングを誤ったときのための選択肢を決めるだけです。[Python のコーデック名](https://docs.python.org/3/library/codecs.html#standard-encodings)ならどれでも使えます。[テキストのエンコーディング](TEXT_ENCODING_FEATURE.ja.md)を参照してください。

## ソート

```python
DEFAULT_SORT_MODE    = 'filename'  # 'filename', 'extension', 'size', 'timestamp'
DEFAULT_SORT_REVERSE = False
```

実行中は、**表示 → 並べ替え ▸**（View → Sort By ▸）、ソートダイアログ（`sort`）、`quick_sort_*` アクションでソートを変更できます。

名前のソートは**自然順**（英数字順）です。名前に含まれる数字は数値として比較されるので、`file2` は `file10` より前に並び、先頭にゼロが付いた名前（`Report001`、`Report010`）も期待どおりの順になります。大文字と小文字は区別せず、`'filename'` のソートモードでは常に適用され、無効にはできません。`'size'` と `'timestamp'` のモードには影響しません。ソートモードにかかわらず、ディレクトリは常にファイルより前に表示されます。

## 確認

```python
CONFIRM_DELETE          = True   # before deleting files/directories
CONFIRM_QUIT            = True   # before quitting XeFM
CONFIRM_COPY            = True   # before copying
CONFIRM_MOVE            = True   # before moving
CONFIRM_EXTRACT_ARCHIVE = True   # before extracting an archive
CONFIRM_ARCHIVE_CREATE  = True   # before creating an archive
```

## キーバインド

```python
KEY_BINDINGS = {
    'quit': ['Q'],
    'help': ['F1'],
    'toggle_hidden': ['.'],
    # ... many more actions
}
```

各アクションはキーのリストに対応付けられます。キーには 1 文字（`'a'`、`'Q'`）か特殊キーの名前（`'HOME'`、`'END'`、`'F1'`…`'F12'`、`'UP'`、`'DELETE'` など）を使えます。英字のキーは**大文字と小文字を区別しません**。`'q'` だけと `'Q'` だけは*同じ*物理キーに割り当てられます（既定のテンプレートでは、たまたま `'Q'`、`'C'`、`'M'`、`'K'` のように大文字で書かれています）。Shift を押した大文字のキーだけを割り当てるには、`Shift-<letter>` を使います（例：`'Shift-F'`）。`'?'` や `'/'` のような英字以外の文字は大文字と小文字を区別したままです。

一部のアクションでは、選択状態を考慮した拡張形式を使います。

```python
KEY_BINDINGS = {
    'copy_files':       {'keys': ['C'], 'selection': 'required'},
    'create_directory': {'keys': ['M'], 'selection': 'none'},
}
```

選択モードは `'any'`（既定）、`'required'`（選択項目があるときのみ）、`'none'`（選択項目がないときのみ）です。アクションの一覧は[キーバインド](KEY_BINDINGS_FEATURE.ja.md)を参照してください。各アクションに最初から割り当てられているキーはキーマッププリセットによって異なります。[キーマッププリセット](KEYMAP_PRESETS_FEATURE.ja.md#すべてのキーの一覧)を参照してください。

モーダルなビューアーの*中*のキーも名前の付いたアクションで、同じ方法で割り当て直せます。キーに自分の関数を割り当てることもできます。どちらも[カスタマイズ](CUSTOMIZATION_FEATURE.ja.md)で説明しています。

## カスタマイズ

```python
ACTIONS = {}       # your own functions, bound by name in KEY_BINDINGS
EVENT_HOOKS = {}   # your own functions, run when something happens
```

この設定ファイルをスクリプトの場として使うための API です。ペインを操作する Python 関数をキーに割り当てたり、起動時、終了時、ディレクトリの移動時、ファイルを開いたときに関数を実行したりできます。`ACTIONS` は安定版、`EVENT_HOOKS` はまだプレビューです。どの部分がどちらにあたるかは[カスタマイズ](CUSTOMIZATION_FEATURE.ja.md)を参照してください。

## お気に入り

```python
FAVORITES = [
    {'name': 'Home', 'path': '~'},
    {'name': 'Documents', 'path': '~/Documents'},
    {'name': 'Projects', 'path': '~/Projects'},
]
```

お気に入りは **移動 → お気に入りへ移動…**（Go → Go to Favorite…、`favorites`）で開きます。[ナビゲーションダイアログ](NAVIGATION_DIALOGS_FEATURE.ja.md)を参照してください。

## ドライブの場所

```python
DRIVE_LOCATIONS = None   # built-in: Home, Root, Documents, Downloads, Desktop (Android: shared storage folders)
```

ドライブダイアログ（**移動 → ドライブ…**（Go → Drives…））の上部に並ぶ固定の場所です。リストを設定すると独自の場所に置き換わり、`[]` にするとマウント済みのボリュームだけが表示されます。

```python
DRIVE_LOCATIONS = [
    {'name': 'Work', 'path': '~/work'},
    {'name': 'NAS', 'path': 'ssh://nas/'},
]
```

[ナビゲーションダイアログ](NAVIGATION_DIALOGS_FEATURE.ja.md)を参照してください。

## 履歴とログ

```python
MAX_HISTORY_ENTRIES = 100    # directory-history entries kept
MAX_LOG_MESSAGES    = 1000   # messages retained in the log pane
```

[ログ](LOGGING_FEATURE.ja.md)を参照してください。

## 進捗のアニメーション

```python
PROGRESS_ANIMATION_PATTERN = 'spinner'  # spinner, dots, progress, bounce, pulse, wave, clock, arrow
PROGRESS_ANIMATION_SPEED   = 0.2        # frame interval in seconds
```

## 外部ツール

```python
# Editor launched by edit_files / edit_file. String ('vim') or list (['code', '--wait']).
# The default goes by what is installed: 'vim' in the terminal; in XeFM's own
# window 'code' where VS Code's command is found, else micro, vim or vi in a
# terminal session.
TEXT_EDITOR = default_text_editor()
# Different editors in the terminal and the window:
# TEXT_EDITOR = 'vim' if in_terminal() else 'code'

# Diff tool launched from the diff viewers. Same string/list forms; chosen like TEXT_EDITOR.
TEXT_DIFF   = default_text_diff()
```

### 外部プログラム

```python
PROGRAMS = [
    {'name': 'Git Status', 'command': ['git', 'status']},
    {'name': 'Disk Usage', 'command': ['du', '-sh', '*']},
]
```

各エントリは `name`、`command`（リストまたは文字列）、省略可能な `options`（`vim` や `less` のような全画面のプログラムには `{'terminal': True}` など）を持ちます。プログラムは **ツール → 外部プログラム…**（Tools → External Programs…、`programs`）で開きます。[外部プログラム](EXTERNAL_PROGRAMS_FEATURE.ja.md)を参照してください。

### AI エージェント

```python
AGENTS = [
    {'name': 'Claude Code', 'command': ['claude'], 'preset': 'claude-code'},
]
AGENT_RULES = ""   # your own rules for every agent session
AGENT_PROMPTS = {  # requests listed in Ask AI Agent...
    'Summarize': 'Summarize these files, a few lines each.',
}
```

**ツール → AI エージェントへ移動**（Tools → Go to AI Agent、`agent`）、**New AI Agent Here**（`new_agent`）、**Ask AI Agent…**（`ask_agent`）が起動するエージェントと、それにできることを設定します。[AI エージェントのセッション](AI_AGENT_SESSIONS_FEATURE.ja.md)を参照してください。

### ファイルの関連付け

```python
FILE_ASSOCIATIONS = [
    {'pattern': '*.pdf', 'open|view': ['open', '-a', 'Preview']},
    {'pattern': ['*.jpg', '*.jpeg', '*.png', '*.gif'], 'open|view': ['open', '-a', 'Preview']},
]
```

各エントリは `pattern`（fnmatch の文字列 1 つ、またはそのリスト）と、`open`／`view`／`edit`（またはそれらをまとめた `open|view`）のうち 1 つ以上を持ちます。コマンドはリストか文字列です。[ファイルの関連付け](FILE_ASSOCIATIONS_FEATURE.ja.md)を参照してください。

## キャッシュ

```python
S3_CACHE_TTL          = 60    # S3 directory-listing cache TTL (seconds)
SSH_CACHE_TTL         = 30    # SSH/SFTP cache TTL for successful results (seconds)
SSH_CACHE_ERROR_TTL   = 300   # SSH/SFTP cache TTL for cached errors (seconds)
ARCHIVE_CACHE_MAX_OPEN = 5    # idle archives kept open at once
ARCHIVE_CACHE_TTL      = 300  # how long an idle remote archive's download is kept (seconds)
```

## ファイル監視

ディスク上でディレクトリが変更されたときに、ペインを自動で再読み込みします。

```python
FILE_MONITORING_ENABLED                  = True  # enable/disable auto-reload
FILE_MONITORING_COALESCE_DELAY_MS        = 200   # event coalescing window (ms)
FILE_MONITORING_MAX_RELOADS_PER_SECOND   = 5     # rate limit
FILE_MONITORING_FALLBACK_POLL_INTERVAL_S = 5     # polling interval when native events are unavailable (s)
```

[ファイル監視](FILE_MONITORING_FEATURE.ja.md)を参照してください。

## バックエンドとウィンドウ

描画のバックエンドは設定項目では**ありません**。コマンドラインの `--backend` フラグ（既定の `tui`、`curses`（非推奨。Windows では使えません）、`gui`／`macos`）だけで選びます。デスクトップモードでは、ウィンドウのサイズと位置が実行をまたいで自動的に記憶されます。ウィンドウの位置やサイズを指定する設定キーはありません。[デスクトップモードガイド](DESKTOP_MODE_GUIDE.ja.md)を参照してください。

## 設定例

### 素早く作業する（確認を減らす）

```python
SHOW_HIDDEN_FILES = False
CONFIRM_COPY = False
CONFIRM_MOVE = False
MAX_LOG_MESSAGES = 500
```

### パワーユーザー向け

```python
DATE_FORMAT = 'full'
SHOW_HIDDEN_FILES = True
DEFAULT_LEFT_PANE_RATIO = 0.5
DEFAULT_LOG_HEIGHT_RATIO = 0.3
MAX_LOG_MESSAGES = 2000
PROGRESS_ANIMATION_PATTERN = 'wave'
```

### デスクトップの外観（macOS）

```python
MONO_FONT_NAME = 'Menlo'
UI_FONT_NAME   = 'Helvetica Neue'
FONT_SIZE      = 14
TEXT_EDITOR    = 'code'
```

## トラブルシューティング

### 変更が反映されない
1. ファイルのパスを確認します：`~/.xefm/config.py`
2. Python の構文エラーがないか確認します
3. XeFM を再起動します

### 編集後に XeFM が起動しない
構文エラー（引用符、カンマ、括弧の抜け）の可能性が高いです。既定に戻すには次のようにします。

```bash
rm ~/.xefm/config.py   # XeFM recreates it from the template on next run
```

### オプションが見つからない
`xefm/_config.py` を確認してください。使えるすべての設定項目が、詳しいコメント付きで正式に一覧されています。プラットフォームで効果がないために `config.py` から省かれた設定もここにあります。

## 関連ドキュメント

- [配色](COLOR_SCHEMES_FEATURE.ja.md) - テーマと色
- [ログ](LOGGING_FEATURE.ja.md) - ログの設定
- [外部プログラム](EXTERNAL_PROGRAMS_FEATURE.ja.md) - 外部プログラムとの連携
- [ファイルの関連付け](FILE_ASSOCIATIONS_FEATURE.ja.md) - ファイルの種類の関連付け
- [ファイル監視](FILE_MONITORING_FEATURE.ja.md) - ディレクトリの自動再読み込み
- [キーバインド](KEY_BINDINGS_FEATURE.ja.md) - キーバインドの設定
- [カスタマイズ](CUSTOMIZATION_FEATURE.ja.md) - 独自のアクションとイベントフック
- [デスクトップモード](DESKTOP_MODE_GUIDE.ja.md) - デスクトップモード（macOS）
- [XeFM ユーザーガイド](XEFM_USER_GUIDE.ja.md) - 完全なユーザーガイド
