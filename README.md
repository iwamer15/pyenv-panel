# Python環境統一管理ツール（プロトタイプ）

設計書「Python環境統一管理ツール_設計書.docx」で定義したアーキテクチャの
プロトタイプです。PySide6で実装しています。

## 画面構成

左のサイドバーで3つの画面を切り替える。サイドバーの下部には現在の対象Python・共有フォルダを表示する（クリックで「設定」へ）。

| 画面 | 内容 |
|---|---|
| 🧰 ツール | 起動時に開く。左にツールの一覧、右に「すべてのツール」の一覧表、またはツールの詳細（3つのタブ） |
| 🏢 組織標準 | 組織として決めた Python・ライブラリ（マニフェスト）への準拠状況。タブ「このPCの準拠状況」（旧: 端末モード）／「全端末の集計（管理者）」（旧: 管理者モード） |
| 🔧 設定 | 対象Python・共有フォルダ・ライブラリの取得元（PyPI）・Node.js の有無 |

ツール画面:

- **すべてのツール**: ツールごとに 言語・環境・状態（✔使えます／! 要対応／⚙ 専用環境 未作成／⚠ 競合あり）と
  「▶ 実行」「詳細」を一覧表示する。バナーから「要対応をまとめて導入」「未作成の専用環境を作成」を一括で実行できる
- **ツールの詳細**: 見出しに 言語・環境・フォルダ と「▶ 実行」、状態バナー（必要な操作のボタン付き）。タブは次の3つ
  - ライブラリ: そのツールの環境に必要なライブラリと判定・導入（既定は「必要なもの」だけ表示。共用の環境のツールは「共用環境のすべて」も選べる）
  - 環境と実行: 共用の環境／専用の仮想環境の切替・作成場所・作り直し、起動するファイル・起動用ファイル、▶ 実行
  - 構成（フローチャート）: ソース解析（処理の流れ・モジュール構成、依存ファイルへの記載漏れの確認）
- 追加は「📁 フォルダから一括登録」が基本。1件ずつの追加や requirements.txt のドラッグ&ドロップにも対応

1366×768 程度のノートPCでも収まるよう、起動時の大きさは画面に合わせて調整する。

## できること

- 組織標準（このPCの準拠状況）
  - `runtime/config/manifest.json`（共有サーバ上の「あるべき構成」）を読み込む
  - 対象Pythonのバージョン・インストール済みライブラリをスキャンし、マニフェストと差分表示
  - 「まとめて同期」で `pip install --no-index --find-links=<共有wheels>` を実行し、不足/不一致分を解消
  - Pythonバージョン自体が不一致の場合、「Pythonをインストール」ボタンで
    `runtime/python/<version>/` のインストーラをローカルにコピーし、サイレントインストール
    （`app/python_installer.py`。既存のPATH上のPythonには影響しない専用領域に導入）
  - 同期結果を `runtime/status/<hostname>.json` に書き出す
- ツールのライブラリ管理（[詳細](#ツールのライブラリ管理requirementstxt参照)）
  - 登録したツールごとの `requirements.txt` を読み込み、全ツールのライブラリを一覧表示
  - 選択したツールが必要とするライブラリをハイライトし、インストール済バージョンが要件より
    古い／新しい／一致 かを色と記号で表示（ツール間でバージョン指定が両立しない「競合」も検出）
  - 選択行・ツール単位でワンクリック導入／要件の範囲内で最新へ更新
- 組織標準（全端末の集計）
  - `runtime/status/` 配下の各端末レポートを集計し、組織全体の準拠率・端末別の状況を一覧表示

## セットアップ（開発・動作確認用）

```powershell
# Windows / PowerShell の例
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## 実行方法

```powershell
python -m app.main
```

既定では、以下の優先順位で「共有ランタイムのルート」を解決します（`app/config.py`）。

1. 環境変数 `PYENV_PANEL_RUNTIME_ROOT`
2. `%APPDATA%\PyEnvPanel\config.ini` の `[runtime] root=...`
3. 本番既定値（`app/config.py` の `DEFAULT_RUNTIME_ROOT`、実際のUNCパスに書き換えて使用）
4. exe実行時: exeと同じフォルダの `runtime/` → `sample_runtime/`
   （配布用の `PyEnvPanel-dist.zip` を展開して `PyEnvPanel.exe` を起動すれば、設定なしでサンプルが表示される）
5. 開発用フォールバック: このリポジトリ同梱の `sample_runtime/`

対象Python・共有フォルダは、「設定」画面の「変更…」からも切り替えられる（`config.ini` に保存される。
環境変数が設定されている場合は次回起動時に環境変数が優先される）。

対象Python（スキャン・同期・インストールの対象となるpython実行ファイル）は、環境変数
`PYENV_PANEL_TARGET_PYTHON` または `%APPDATA%\PyEnvPanel\config.ini` の
`[target] python=...` で指定できます。未指定時はPATH上の `python` を使用します。
Pythonインストール成功時は、このツールが自動的に `config.ini` の `[target] python` を
インストール先へ書き換えます。

### すぐ試す（同梱のサンプルデータで動かす場合）

```powershell
py -3.11 -m venv target_env
set PYENV_PANEL_TARGET_PYTHON=%CD%\target_env\Scripts\python.exe
python -m app.main
```

起動直後は `six` / `certifi` が未インストールの状態として表示されるはずなので、
「まとめて同期」を押すと `sample_runtime/wheels/` 内の `.whl` からオフラインインストールされ、
差分が解消されることを確認できます。

## exeビルド（Windows実機）

```powershell
.\build.ps1
```

`dist\PyEnvPanel.exe` が生成されます。中身は `pyenv_panel.spec`（PyInstaller定義）を参照してください。
アイコン（`packaging/app.ico`）とバージョンリソース（`packaging/version_info.txt`）はプレースホルダなので、
実運用時は組織のロゴ・製品名に差し替えてください。

macOS/LinuxではWindows向けexeは作れません（クロスビルド不可）。CI（`.github/workflows/build.yml`、
windows-latest ランナー）か、Windows実機・VMで `build.ps1` を実行してください。

CIでは `v*.*.*` 形式のタグを作成すると、次の2つを配布物として作成します。

- `PyEnvPanel.exe` — 単体exe
- `PyEnvPanel-dist.zip` — そのタグ時点のソース一式 + `PyEnvPanel.exe`。
  展開して `PyEnvPanel.exe` を起動すると、同梱の `sample_runtime/` が自動で読み込まれる

## 実運用に向けた残作業

- [x] 管理者モードからのマニフェスト編集UI（[実装済み](#マニフェスト編集管理者モード)。手動でのJSON編集は不要になった）
- [x] タスクスケジューラ連携による定期自己診断・自動レポート送信（[実装済み](#定期自己診断タスクスケジューラ連携)）
- [x] 共有サーバのアクセス権設定（config/python/wheelsは読取専用、statusは自ホスト名のみ書込可）用のスクリプトを用意
      （[実装済み](#共有サーバのアクセス権設定)。実際のAD/グループ名を渡してWindows実機・実サーバで実行するのはIT側の作業）
- [x] フォルダから一括登録・ソース解析による requirements.txt 作成（[実装済み](#フォルダから一括登録)）
- [x] ツール専用の仮想環境（[実装済み](#ツール専用の仮想環境)）
- [ ] 実際の組織標準ライブラリ（requests / numpy / pandas 等）用に `sample_runtime/config/manifest.json`
  と `sample_runtime/wheels/` を差し替え、UNC共有サーバの実パスに合わせて `DEFAULT_RUNTIME_ROOT` を更新
- [ ] `runtime/python/<version>/` に組織標準のPythonインストーラ（python.org公式インストーラ）を配置し、
  Windows実機で「Pythonをインストール」ボタンの動作を検証（ロジックのみモックで検証済み）
- [ ] exeの社内配布・コードサイニング証明書での署名

### マニフェスト編集（管理者モード）

管理者モード画面の「マニフェスト編集」ボタンから `runtime/config/manifest.json` を直接編集できる
（[app/ui/manifest_editor.py](app/ui/manifest_editor.py)）。手動でのJSON編集は不要。

- 基本設定: Pythonバージョン／インストーラ相対パス／wheelhouseディレクトリ名
- パッケージ一覧: 組織標準ライブラリのマスタ（名前・バージョン）を行単位で追加・編集・削除
- グループ: 配布グループ（`default` 等）ごとの `extends` と参照パッケージを編集

保存時に整合性チェック（未定義パッケージの参照・`extends` の循環参照・`default` グループの存在など、
[app/manifest.py](app/manifest.py) の `validate_raw_manifest`）を行い、問題があれば保存を拒否する。
保存に成功すると `updated_at` が自動更新される。

### 定期自己診断（タスクスケジューラ連携）

GUIを開かずにスキャン・レポート送信（必要なら自動同期）だけを行うヘッドレスモードを追加した
（[app/cli.py](app/cli.py)）。

```powershell
# 開発時（ソースから直接）
python -m app.main check          # スキャンしてレポート送信のみ
python -m app.main check --sync   # 差分があれば自動同期まで実行

# ビルド済みexe（Windows実機）
PyEnvPanel.exe check
PyEnvPanel.exe check --sync
```

Pythonバージョン自体の不一致（サイレントインストールが必要なケース）は無人実行では自動化せず、
「要対応」として `runtime/status/<hostname>.json` に記録するのみに留める
（利用者の同意なくPython本体を差し替えないため）。

`pyenv_panel.spec` は `console=False` でビルドしているためタスクスケジューラ実行時は標準出力が見えない。
そのため実行結果は `runtime/logs/check_<hostname>.log` にも必ず出力する（開発時のターミナル実行では
標準出力にも表示される）。

タスクスケジューラへの登録は [packaging/register_scheduled_task.ps1](packaging/register_scheduled_task.ps1)
を使う（Windows実機で実行）。

```powershell
# 4時間ごとに自己診断＋自動同期を、ログオン中のみ実行するタスクを登録
.\packaging\register_scheduled_task.ps1 -ExePath "C:\Program Files\PyEnvPanel\PyEnvPanel.exe" -Sync

# 登録解除
.\packaging\register_scheduled_task.ps1 -Unregister
```

### 共有サーバのアクセス権設定

[packaging/setup_runtime_acl.ps1](packaging/setup_runtime_acl.ps1) は、共有ランタイムのルートに対して
設計書どおりのNTFSアクセス権（`config/` `python/` `wheels/` は読取専用、`status/` `logs/` は
自ホストが作成したファイルのみ変更可）を設定する（Windowsのファイルサーバ実機で、対象パスへの
アクセス権を持つアカウントで実行する）。

```powershell
.\packaging\setup_runtime_acl.ps1 -RuntimeRoot "\\fileserver\share\runtime" `
    -ReadOnlyGroup "CONTOSO\PyEnvPanel-Clients" -AdminGroup "CONTOSO\PyEnvPanel-Admins"
```

「自分が作成したレポートのみ変更できる（他端末のレポートは読めるが上書き・削除できない）」という
要件は、通常のグループ権限だけでは表現できないため、NTFSの `CREATOR OWNER` 特殊プリンシパルを用いて
実現している（スクリプト内コメント参照）。UNC共有の場合はSMB共有レベルの権限も別途必要になる点に注意。

### ツールのライブラリ管理（requirements.txt参照）

「ツール」画面（[app/ui/tools_view.py](app/ui/tools_view.py)）。
マニフェスト（組織標準）とは別に、「このツールを動かすにはどのライブラリが要るか」を
ツールごとの `requirements.txt` で管理し、自分のPC（対象Python）と比べる。

**ツールの登録**: 基本は「📁 フォルダから一括登録」（[後述](#フォルダから一括登録)）。1件ずつ登録する場合は
「＋ 1件ずつ追加」でツール名と `requirements.txt` を選ぶ（`requirements.txt` を画面へ
ドラッグ&ドロップしても同じダイアログが開く。ツール名はフォルダ名が候補として入る）。
登録内容は `runtime/config/tools.json` に保存される。

- 「共有ランタイムにコピーして保存する」ON（推奨）: `runtime/config/tools/<id>/requirements.txt` にコピーし、
  全端末が同じ内容を参照する
- OFF: 選んだファイルを絶対パスのまま参照する（ツールのリポジトリ内の requirements.txt を直接見る場合など）

```json
{
  "schema_version": 1,
  "allow_online": false,
  "tools": [
    {"id": "report-tool", "name": "帳票出力ツール",
     "requirements": "config/tools/report-tool/requirements.txt", "description": "..."}
  ]
}
```

`allow_online` は「設定」画面の「PyPI（インターネット）からも取得する」に対応する。社内で承認済みの `.whl`
だけを使わせたい場合は `false` にし、`runtime/wheels/` に `.whl` を置く。

**判定**（[app/tool_compare.py](app/tool_compare.py)）:

| 表示 | 意味 |
|---|---|
| ✔ 一致 / ✔ 条件内 / ✔ 導入済 | `==` 指定と一致 / `>=` 等の範囲内 / バージョン指定なしで導入済 |
| ✖ 未インストール | 導入されていない |
| ▼ 古い | 要件より古い（例: `>=25.0` に対して 24.0） |
| ▲ 新しい | 要件より新しい（例: `<60` に対して 65.5.0）。導入すると要件の範囲へ戻す（ダウングレード） |
| ⚠ 競合 | ツール同士の指定が両立しない（例: A は `six==1.16.0`、B は `six>=1.17`）。全ツール合算では導入できないので、ツールを選んで個別に導入する |
| 対象外 | 環境マーカー（`; sys_platform == "win32"` 等）によりこのPCでは不要 |

- 左のツールカードには状態バッジ（✔使えます／! 要対応 n／⚙ 専用環境 未作成／⚠ 競合あり）が付く
- ツール詳細のバナーで「そのまま使える」か「あと n 件の対応で使える」かを表示し、「まとめて導入（n件）」ボタンで一括導入できる
- ライブラリタブは、そのツールの環境の行だけを表示する（専用環境・npm のツールでは、ほかのツールの行は出さない）。
  行にマウスを乗せると、各ツールの指定と定義元（ファイル:行番号）が見られる
- 環境マーカーは、このツール自身ではなく**対象Python側**の値（OS・Pythonバージョン）で評価する
- requirements.txt の `-r 別ファイル`・行継続・コメント・extras に対応。`-e`・URL指定・`--index-url` 等は対象外として警告表示する

**導入・更新**: 各行の「操作」ボタンでその行だけ即実行する（未インストール→「導入」、古い→「更新」、
新しい→「戻す」（ダウングレードのみ確認あり）、要件OK→「最新へ」＝要件の範囲内で最新へ更新）。
複数行は右クリックメニューから、ツール単位はバナーの「まとめて導入」から（こちらは実行前に確認ダイアログを表示）。
実行中は進捗バーを表示し、ログは「ログを表示」で開く（失敗時は自動で開く）。
共有ホイールハウスがあれば常に優先して参照し（`--find-links`）、PyPI取得OFF時は `--no-index` を付ける。

CLIでも同じ比較・導入ができる。

```powershell
python -m app.main tools                                   # 全ツール合算で比較
python -m app.main tools --tool report-tool                # 1ツール分だけ比較
python -m app.main tools --tool report-tool --install      # 要対応分を導入（取得元は tools.json の allow_online）
python -m app.main tools --tool report-tool --install --online   # PyPIからの取得を許可
```

終了コード: 0 すべて要件を満たす（または導入成功）／1 要対応あり（または導入失敗あり）／2 スキャン失敗・未登録ツール

サンプル（`sample_runtime/config/tools.json`）には3ツールを登録してあり、`six`（固定値）と
`setuptools`（範囲指定）でツール同士が競合する例、`pywin32`（Windowsのみ）が対象外になる例を含む。

### フォルダから一括登録

「📁 フォルダから一括登録」でツールを置いているフォルダを選ぶと、その直下の各フォルダを1ツールとして検出する
（[app/tool_discovery.py](app/tool_discovery.py)・[app/ui/discovery_dialog.py](app/ui/discovery_dialog.py)）。
拡張子を集計して言語を判定し、依存ライブラリの一覧ファイルを探す。

| 言語 | 依存ライブラリの一覧 | 導入方法 |
|---|---|---|
| Python | `requirements.txt` → `pyproject.toml`（`[project].dependencies` / Poetry）→ `Pipfile` → `setup.cfg` の順に採用 | pip（対象Pythonへ） |
| Node.js | `package.json`（dependencies / devDependencies） | `npm install --no-save`（各ツールのフォルダへ。package.json は変更しない） |
| その他（PowerShell・バッチ・R・VBA など） | — | 一覧に表示するのみ（対象外） |

- チェックしたツールをまとめて登録し、「登録後、足りないライブラリをまとめて導入する」がONなら続けて導入する。
  複数ツールが同じライブラリを使う場合は、全ツールの要件を同時に満たす指定で1回だけ導入する（競合するものはスキップしてログに出す）
- Node.js の `^1.2.3` / `~1.2.3` / `1.x` / `>=1 <2` 等は、比較用にPEP 440の範囲へ変換して古い・新しいを判定する
  （`||` は先頭の候補のみ、git/URL/ローカル指定は比較対象外）。Node.js（npm）がPCに無い場合は導入時にその旨を表示する
- 共有フォルダにコピーするかどうかを選べる（既定はOFF＝各ツールのフォルダのファイルを直接参照し、更新がそのまま反映される）

### ソース解析（依存ライブラリ一覧の自動作成・フローチャート）

依存ライブラリの一覧が無い Python ツールは、一括登録画面の「解析して作成…」でソースを解析し、
requirements.txt を作ってから登録できる（[app/py_analyzer.py](app/py_analyzer.py)・[app/ui/analysis_dialog.py](app/ui/analysis_dialog.py)）。
登録済みツールもツール詳細の「構成（フローチャート）」タブで、依存ファイルに書かれていない import が無いかを確認できる。

1. 全 `.py` / `.ipynb` の import 文を構文解析（`ast`）で集める。`try/except ImportError` 内のものは「任意」扱い
2. 標準ライブラリ（対象Pythonの `sys.stdlib_module_names`）と、ツール自身のファイル・フォルダ名を除外する
3. import 名を pip のパッケージ名へ変換する
   - 対象Pythonにインストール済み: `importlib.metadata.packages_distributions()` で正確に変換
   - 未インストール: 既知の対応表（`cv2`→`opencv-python`、`PIL`→`Pillow`、`sklearn`→`scikit-learn` 等）、無ければ import 名のまま（推定）
   - ROS2（`rclpy`・`*_msgs` 等）や `google.colab` など pip で入らないものは、コメント行として残す
4. 対象Pythonのインストール済みバージョンで `==`（または `>=` / `~=` / 指定なし）を付けてプレビューし、
   確認後にツールのフォルダへ `requirements.txt` として保存する（既存の requirements.txt は上書きしない）

フローチャートはアプリ内で描画する（ネットにつながらないPCでも表示できる）。

- 処理の流れ: 起点ファイル（`if __name__ == "__main__"` を持つファイル等）から呼ばれる関数を順に並べ、
  自作関数の中身を2段まで右に展開する。外部ライブラリの呼び出しは色分けし、未インストールのものは赤で表示
- モジュール構成: 起動ファイル → 自作モジュール → 外部ライブラリの参照関係
- 「Mermaid形式でコピー」で、Markdown資料に貼り付けられる形で書き出せる

CLIでも同じことができる。

```powershell
python -m app.main discover C:\Tools                 # フォルダ配下のツールと言語・依存ファイルを一覧
python -m app.main analyze C:\Tools\my_tool --mermaid # import 解析結果（requirements.txt の案）と処理の流れ
python -m app.main analyze C:\Tools\my_tool --write   # ツールのフォルダに requirements.txt を保存（既存は上書きしない）
```

### ツール専用の仮想環境

Python のツールは、共用の対象Pythonではなく「ツールごとの専用の仮想環境」に導入できる
（[app/venv_manager.py](app/venv_manager.py)・[app/ui/env_panel.py](app/ui/env_panel.py)）。
ツール同士でライブラリのバージョンが競合しなくなる（例: A は `six==1.16.0`、B は `six>=1.17` でも両方動く）。

- **作成場所**: 既定はツールのフォルダ直下の `.venv`。次の場所では警告を出し、このPCのローカル
  （`%LOCALAPPDATA%\PyEnvPanel\envs\<ツールID>`）に作るのを既定にする
  - OneDrive の同期対象（大量のファイルが同期され、重くなったり壊れたりする）
  - 共有ドライブ・UNCパス（遅い。別のPCから同じ `.venv` を使うと壊れる）
  - 書き込み権限が無いフォルダ
- **作り方**: 標準の `venv`（対象Pythonをベースに作成。追加のソフトやインターネット接続は不要）。
  `.venv` の中に `*` だけを書いた `.gitignore` を置くので、git 管理のツールでもコミット対象に出ない（ツール側の .gitignore は変更しない）
- **起動**: 起動するファイル（`main.py` 等。候補から選べる）を設定すると、
  - ツールのフォルダに `run_venv.bat` を作る（ダブルクリックで専用環境のPythonから起動。
    PyEnvPanel が作ったもの以外の同名ファイルは上書きしない）
  - 画面の「▶ 実行」ボタンでも起動できる（新しいコンソールを開くので出力を確認できる）
- **比較・導入**: 専用環境のツールは、一覧の行が「（専用環境）」としてツールごとに分かれ、その環境の実態と比べる。
  導入・更新はその環境の python に対して行う
- フォルダを移動した等で環境が壊れた場合は「壊れています」と表示し、「作り直す」で再作成できる

設定方法:

- フォルダから一括登録: 「Pythonのツールは、ツールごとの専用の仮想環境に導入する」をON（既定ON）にして登録すると、
  登録 → 各ツールの `.venv` 作成 → 必要なライブラリの導入 → 起動用ファイル作成までまとめて行う。既存の `.venv` があればそれを使う
- 登録済みのツール: ツール詳細の「環境と実行」タブ。共用の環境に戻すこともできる（作成済みの環境は削除しない）

```powershell
python -m app.main venv --tool my_tool --install            # ツールのフォルダ直下に .venv を作って導入
python -m app.main venv --tool my_tool --local --install    # このPCのローカルに作る
python -m app.main venv --tool my_tool --rebuild            # 作り直す
python -m app.main run --tool my_tool                       # 専用環境で起動
```

## ディレクトリ構成

```
prototype/
├─ app/
│  ├─ config.py            共有ランタイムルート／対象Pythonの解決
│  ├─ models.py             データモデル
│  ├─ manifest.py           manifest.json の読み込み・編集UI向けの生JSON入出力／検証
│  ├─ scanner.py             対象Pythonのスキャンと差分計算
│  ├─ syncer.py              pip installによるオフライン同期
│  ├─ python_installer.py    Python本体のサイレントインストール
│  ├─ status.py              端末レポートの読み書き
│  ├─ service.py             GUI/CLI共通のサービス層
│  ├─ cli.py                 ヘッドレス自己診断（`app.main check`）／ツール別比較（`app.main tools`）
│  ├─ requirements_file.py   依存ファイルの解析（requirements.txt / pyproject.toml / Pipfile / setup.cfg / package.json）
│  ├─ tools_registry.py      ツール登録簿（runtime/config/tools.json）の読み書き
│  ├─ tool_compare.py        要件とインストール済バージョンの比較（古い/新しい/一致）・競合検出
│  ├─ tool_discovery.py      フォルダ配下のツール検出（言語判定・依存ファイル探索）
│  ├─ py_analyzer.py         import 解析・requirements.txt 作成・フローチャート用データ
│  ├─ venv_manager.py        ツール専用の仮想環境（作成場所のチェック・作成・起動用ファイル・起動）
│  ├─ ui/
│  │  ├─ main_window.py      サイドバーでの画面切替（ツール／組織標準／設定）・対象Python／共有フォルダの変更
│  │  ├─ tools_view.py       ツール画面（一覧表・詳細の3タブ）
│  │  ├─ env_panel.py        ツール詳細「環境と実行」タブ
│  │  ├─ settings_view.py    設定画面
│  │  ├─ org_view.py         組織標準画面（このPCの準拠状況／全端末の集計のタブ）
│  │  ├─ terminal_view.py    組織標準: このPCの準拠状況（旧: 端末モード）
│  │  ├─ theme.py            全画面共通のスタイルシート・バッジ部品
│  │  ├─ discovery_dialog.py フォルダから一括登録ダイアログ
│  │  ├─ analysis_dialog.py  ソース解析（「構成」タブのパネル／一括登録から開くダイアログ）
│  │  ├─ flowchart.py        フローチャート描画（QGraphicsView）
│  │  ├─ admin_view.py       組織標準: 全端末の集計（旧: 管理者モード）
│  │  └─ manifest_editor.py  マニフェスト編集ダイアログ（管理者モードから起動）
│  └─ main.py                エントリポイント（GUI／`check`サブコマンドでヘッドレス実行を振り分け）
├─ run.py                    PyInstaller用エントリポイント（相対import対策）
├─ pyenv_panel.spec          PyInstallerビルド定義
├─ packaging/
│  ├─ app.ico                       アプリアイコン（プレースホルダ）
│  ├─ version_info.txt              Windowsバージョンリソース情報
│  ├─ register_scheduled_task.ps1   定期自己診断タスクの登録／解除
│  └─ setup_runtime_acl.ps1         共有ランタイムのNTFSアクセス権設定
├─ build.ps1                  Windows実機用ビルドスクリプト
├─ .github/workflows/build.yml  CIでのexeビルド定義
├─ sample_runtime/            UNC共有サーバを模したサンプルデータ（開発・デモ用）
├─ requirements.txt
├─ requirements-dev.txt       requirements.txt + pyinstaller
└─ README.md
```

## 動作確認（このセッションで実施した検証）

- `python -m py_compile` による全モジュールの構文チェック
- `QT_QPA_PLATFORM=offscreen` でのGUI起動確認（端末モード・管理者モードともにウィンドウ生成、
  「Pythonをインストール」ボタンの表示切替まで確認）
- クリーンなテスト用venvを対象Pythonとして、
  スキャン→差分検出→`--no-index --find-links` によるオフライン同期→再スキャンで
  差分が解消されることをコマンドラインから確認
- `app/python_installer.py` の主要ロジック（インストーラ未検出時のエラー、サイレントインストール成功時の
  バージョン検証、既存インストール時のスキップ）を `subprocess.run` をモック化して検証
  （実際のWindowsインストーラ実行はWindows実機での確認が必要）
- `pyenv_panel.spec` を実際にPyInstallerでビルドし、生成物が起動することを確認
  （このセッションはLinux環境のためLinuxバイナリでの検証。Windows向けexeの生成自体は
  CI（windows-latest）またはWindows実機で行う必要がある）

### 追加実装分の動作確認（マニフェスト編集・タスクスケジューラ連携・ACLスクリプト）

- `app/manifest.py` の `load_raw_manifest` / `save_raw_manifest` / `validate_raw_manifest`:
  正常な読み込み・保存（`updated_at` 自動更新）、グループが未定義パッケージを参照するケース、
  `extends` の循環参照ケースをそれぞれ検証し、意図通りにエラー検出・保存拒否されることを確認
- `app/ui/manifest_editor.py` / `admin_view.py` / `main_window.py`:
  `QT_QPA_PLATFORM=offscreen` でダイアログ生成・パッケージ行追加・保存（ファイルへの反映）・
  管理者モードからの起動導線まで確認
- `app/cli.py`（`python -m app.cli check` / `check --sync`）:
  クリーンなテスト用venvに対して、未準拠→`--sync`による自動同期→再チェックで準拠状態になることと、
  終了コード（0/1/2）・`runtime/logs/check_<hostname>.log` へのログ出力を確認
- `packaging/register_scheduled_task.ps1` / `setup_runtime_acl.ps1`:
  このセッションはmacOS環境でPowerShellが無いため実行検証はできていない。内容のレビューで
  `Register-ScheduledTask` の `-Principal` と `-User`/`-Password` 併用不可（パラメータセット競合）の
  バグを検出・修正済み。実際の登録・ACL適用はWindows実機での確認が必要
