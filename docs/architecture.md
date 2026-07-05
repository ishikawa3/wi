# アーキテクチャドキュメント（開発者向け）

このドキュメントは、Walkability Index (WI) システムを保守・拡張するソフトウェアエンジニア向けに、
**実装済みのコード**を実際に読んで書かれています。`README.md` は研究計画としての将来像（Phase 0〜7）を
示していますが、本ドキュメントは「今のコードが実際に何をしているか」を優先します。両者に差分がある
箇所は「既知のギャップ」節で明記します。

## 目次

1. [システム概要](#システム概要)
2. [リポジトリ構成](#リポジトリ構成)
3. [データパイプライン](#データパイプライン)
4. [バックエンドアーキテクチャ](#バックエンドアーキテクチャ)
5. [API リファレンス](#apiリファレンス)
6. [フロントエンドアーキテクチャ](#フロントエンドアーキテクチャ)
7. [デプロイ構成（Docker）](#デプロイ構成docker)
8. [開発環境セットアップ](#開発環境セットアップ)
9. [セキュリティ上の注意点](#セキュリティ上の注意点)
10. [既知のギャップ・技術的負債](#既知のギャップ技術的負債)

---

## システム概要

50m四方のグリッドセルごとに、周辺アメニティ（スーパー・学校・病院・公園など）への距離減衰を
プロファイル別の重みで合成し、0〜100点の Walkability Index (WI) スコアを算出するシステム。

処理は大きく2段階に分かれる。

```
[オフライン: バッチ計算]                      [オンライン: API/フロントエンド]
scripts/phase1_download_data.py         backend/src/wi/api/ (FastAPI)
  → OSM/国土数値情報からデータ取得              → 事前計算済みファイルをロードして返すだけ
  → walking_network.graphml 等を保存           → リクエスト時に重い計算はしない
scripts/phase2_compute_wi.py                 frontend/ (React + Leaflet)
  → グリッド生成・経路距離計算・WIスコア算出       → 地図表示、比較、カスタムプロファイル編集、
  → data/processed/*.parquet に保存               PNG/CSV/PDFエクスポート
```

つまり **API サーバーはオンデマンドで WI を計算しているのではなく、`scripts/phase2_compute_wi.py`
が事前に計算して `data/processed/` に書き出した Parquet/GeoJSON を読むだけ**という設計。
唯一の例外が「カスタムプロファイル」機能（後述）で、これは既存の計算結果を重み再配分するだけの
軽量な再計算を API 内で行う。

## リポジトリ構成

```
wi/
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt / requirements-dev.txt
│   ├── scripts/                    # CLIバッチ処理（Phase 1, 2）
│   │   ├── phase1_download_data.py
│   │   ├── phase2_compute_wi.py
│   │   ├── compare_areas.py
│   │   ├── generate_test_amenities.py
│   │   ├── generate_test_data.py
│   │   └── test_setup.py
│   └── src/wi/
│       ├── config.py               # profiles.yaml / amenities_osm.yaml のロード
│       ├── grid/                   # 50mメッシュ生成・空間インデックス
│       ├── network/                # 道路ネットワーク構築・経路距離計算
│       ├── scoring/                # 距離減衰関数・WIスコア計算
│       └── api/
│           ├── main.py             # FastAPIアプリ定義、CORS、ルーター登録
│           ├── dependencies.py     # DI: データディレクトリ・設定の解決
│           ├── models/             # Pydanticスキーマ
│           ├── routers/            # HTTPエンドポイント（薄い層）
│           └── services/           # 実際の読み込み・加工ロジック
│
├── frontend/
│   └── src/
│       ├── App.jsx                 # 画面全体のオーケストレーション
│       ├── api/                    # axiosクライアントとエンドポイント関数
│       ├── stores/appStore.js      # Zustandグローバル状態
│       ├── components/
│       │   ├── Map/                # Leaflet地図（通常/比較/差分ビュー）
│       │   ├── Controls/           # エリア・プロファイル選択、カスタム編集
│       │   ├── Charts/             # ヒストグラム・箱ひげ図・レーダーチャート
│       │   ├── InfoPanel/          # 統計・凡例・お気に入り
│       │   ├── Export/             # PNG/CSVエクスポート
│       │   ├── Report/             # PDFレポート生成UI
│       │   └── Search/             # 住所検索（ジオコーディング）
│       └── utils/                  # 色スケール、PDF生成、URL状態同期 等
│
├── config/                         # profiles.yaml, amenities_osm.yaml, api.yaml
├── data/                           # 生成物置き場（.gitignore、リポジトリには含まれない）
├── docs/                           # ドキュメント（本ファイルもここ）
└── docker-compose.yml
```

> **注意**: リポジトリ直下に `backend/ src/`（`backend/` の下に空白1文字＋`src`という名前の
> ディレクトリ）が誤って存在し、`wi/api/main.py` の重複ファイルが1つだけ入っている。これは
> 初回コミット時に混入した不要なディレクトリで、コードからは一切参照されていない。削除して
> 問題ない（「既知のギャップ」節にも記載）。

## データパイプライン

### Phase 1: `scripts/phase1_download_data.py`

```
python scripts/phase1_download_data.py --area "品川区, 東京都, 日本" [--profile <name>] [--skip-network]
```

- OSM（OSMnx経由）・国土数値情報からアメニティを取得し、`DataMerger` で重複排除・統合
- `amenities_{profile}.geojson` として `output_dir` に保存
- `--skip-network` を付けない限り、OSMnxで歩行ネットワークを取得し、**そのまま**
  `walking_network.graphml` として保存する（後述のグラフクリーニングはここでは行わない）

### Phase 2: `scripts/phase2_compute_wi.py`

```
python scripts/phase2_compute_wi.py --area <name> --profile <profile_id> \
    --data-dir <raw_dir> --output-dir <processed_dir> [--max-distance 1000]
```

処理ステップ:

1. `amenities_{profile}.geojson` と `walking_network.graphml` をロード
2. `WalkingNetworkBuilder.prune_to_largest_component()` で孤立した道路ネットワーク成分を除去
   （ここを飛ばすと、孤立エリアのグリッドセルは経路が見つからず WI が無警告で過小評価される）
3. `GridGenerator` でエリア境界から50mメッシュを生成
4. `WalkingDistanceCalculator`（Dijkstra法、`networkx`）でグリッド重心から各アメニティまでの
   実歩行距離を計算
5. `WalkabilityCalculator` が距離減衰関数とプロファイルの重みからグリッドごとのWIスコアを算出
6. 結果を `wi_{area}_{profile}.parquet` / `.geojson`、`distances_{area}_{profile}.parquet` として保存

### 保存されるファイルの命名規則（`DataLoader` が読む前提）

| ファイル | 内容 |
|---|---|
| `wi_{area}_{profile}.parquet` / `.geojson` | グリッドごとのWIスコア（メイン応答データ） |
| `grid_{area}_{profile}.geojson` | グリッド形状のみ（なければ `wi_*` から代用） |
| `distances_{area}_{profile}.parquet` | グリッド×アメニティの距離ペア |
| `amenities_{area}.parquet` / `.geojson` | アメニティ位置情報（`raw/` 配下） |

`area` と `profile` はこのファイル名にそのまま埋め込まれるため、API側では英数字・`_`・`-` のみを
許可するバリデーションを行っている（詳細は後述のセキュリティ節）。

## バックエンドアーキテクチャ

3層構造になっている。

```
routers/   … HTTPリクエスト/レスポンスの変換、try/exceptによるステータスコード変換のみ
   ↓
services/  … ファイルI/O、フィルタリング、GeoJSON変換など実際の処理
   ↓
grid/ network/ scoring/ config.py … アルゴリズム本体（フレームワーク非依存）
```

### コアモジュール

| モジュール | 主なクラス | 責務 |
|---|---|---|
| `config.py` | `Config`, `get_config()` | `config/profiles.yaml` と `config/amenities_osm.yaml` をロードするグローバルシングルトン |
| `grid/generator.py` | `GridGenerator` | 境界ポリゴンから50m（設定可）メッシュを生成 |
| `grid/spatial_index.py` | `SpatialIndex` | KD-Treeによる近傍アメニティ検索。内部で緯度経度をメートル平面座標に変換して検索する（`cos(緯度)`補正込み） |
| `network/graph_builder.py` | `WalkingNetworkBuilder` | GraphMLの読み書き、エッジ長・歩行時間の付与、`prune_to_largest_component()` による孤立成分除去 |
| `network/routing.py` | `WalkingDistanceCalculator` | Dijkstra法によるグリッド↔アメニティ間の実歩行距離計算（重みは `length`＝メートル） |
| `scoring/decay_functions.py` | `DecayFunction` | 距離減衰関数（`exponential` / `gaussian` / `linear`）。`max_distance <= ideal_distance` は`ValueError` |
| `scoring/calculator.py` | `WalkabilityCalculator` | プロファイルの重みと減衰関数からグリッドごとのWIスコアを合成（効用逓減オプションあり） |
| `scoring/profiles.py` | `ProfileManager` | `Config` のラッパー。プロファイル別パラメータ取得 |

### API層

| ファイル | 役割 |
|---|---|
| `api/main.py` | FastAPIアプリ生成、CORS設定（開発用オリジンをハードコード）、ルーター登録 |
| `api/dependencies.py` | `get_data_dir()` / `get_app_config()` … `DATA_DIR` / `CONFIG_DIR` 環境変数を優先し、無ければリポジトリ相対パスにフォールバック |
| `api/services/data_loader.py` | `DataLoader` — `wi_*` / `grid_*` / `distances_*` ファイルの読み込み（`lru_cache`使用）、利用可能エリア/プロファイル一覧 |
| `api/services/wi_service.py` | `WIService` — `DataLoader`を包み、bboxフィルタ・CRS変換・統計計算・最近傍グリッド検索（`/wi/point`用）を行う |
| `api/services/amenities_service.py` | `AmenitiesService` — アメニティのタイプ/bbox フィルタリング、GeoJSON化 |
| `api/services/custom_wi_service.py` | `CustomWIService` — 既存の `score_{amenity_type}` 列を新しい重みで再合成する軽量再計算（アメニティ検索や経路計算はやり直さない） |
| `api/services/geocoding_service.py` | `GeocodingService` — Nominatim (OSM) への住所検索プロキシ。`asyncio.Lock` で1req/秒のレート制限を直列化 |

`DataLoader` / `AmenitiesService` はルーターの `Depends()` でリクエストごとに**新規インスタンス化**
される。`@lru_cache()` はインスタンスメソッドに付いているため、`self` がキャッシュキーに含まれ、
実質的にリクエストをまたいだキャッシュヒットは発生しない（既知のギャップ節を参照）。

## APIリファレンス

ベースパス: `/api/v1`（フロントエンドは `frontend/nginx.conf` の `/api` プロキシ経由で疎通）

| メソッド | パス | 説明 | 主なクエリ/ボディ |
|---|---|---|---|
| GET | `/health` | ヘルスチェック | — |
| GET | `/profiles` | プロファイル一覧 | — |
| GET | `/profiles/{profile_id}` | プロファイル詳細 | — |
| GET | `/areas` | データが存在するエリア一覧（`data_dir`をスキャン） | — |
| GET | `/areas/{area}/profiles` | 指定エリアで利用可能なプロファイル一覧 | — |
| GET | `/wi/grid` | グリッドWIスコア（GeoJSON FeatureCollection） | `area`, `profile`, `bbox?`, `format?` |
| GET | `/wi/point` | 指定座標に最も近いグリッドのWI | `lat`, `lon`, `area`, `profile` |
| GET | `/wi/statistics` | WIスコアの統計量（mean/min/max/std/median） | `area`, `profile` |
| GET | `/amenities` | アメニティ位置（GeoJSON） | `area`, `amenity_types?`, `bbox?` |
| GET | `/amenities/types` | 指定エリアの利用可能アメニティタイプ一覧 | `area` |
| GET | `/profiles/custom/defaults` | カスタム編集の初期値（既定プロファイルの重み） | `profile_id` |
| POST | `/profiles/custom/calculate` | カスタム重みでWIを再計算 | body: `area`, `profile: {name, weights[]}` |
| GET | `/geocoding/search` | 住所検索（Nominatim経由、日本限定） | `q`, `limit?` |

エラーレスポンスは概ね次の規則:

- 不正なパラメータ（パストラバーサル対策の文字種チェック含む）→ `400`
- 対象データファイルが存在しない → `404`
- それ以外の例外 → `500`（`detail` に例外メッセージをそのまま含めるため、本番運用では
  スタックトレース情報の露出に注意。既知のギャップ節を参照）

## フロントエンドアーキテクチャ

### 全体構成

`App.jsx` が状態のオーケストレーションを一手に担う「God component」に近い構成。
状態管理は `stores/appStore.js`（Zustand）が中心で、`selectedArea` / `selectedProfile` /
`wiData` / `comparisonMode` / `editorMode` などのUIモードもすべてここに集約されている。

データ取得は `@tanstack/react-query`（`useQuery` / `useMutation`）を `api/endpoints.js` の
関数と組み合わせて行う。`api/client.js` の axios インスタンスが `/api/v1` をベースURLとして
すべてのHTTP通信を担う。

### 主要フロー

**1. 通常表示**
`AreaSelector` / `ProfileSelector` で `selectedArea` / `selectedProfile` を確定
→ `fetchWIGrid` で `wiData` を取得 → `MapView` が Leaflet の `GeoJSON` レイヤーとして描画
→ グリッドクリックで `onMapClick` → `fetchWIPoint` → `InfoPanel/Statistics` 等に反映

**2. 比較モード** (`comparisonMode`)
2つ目のプロファイル `selectedProfile2` を選び、`wiData` / `wiData2` を並行取得。
`comparisonDisplayMode` により表示コンポーネントが切り替わる:
- `sideBySide` → `ComparisonMapView`（2つの`MapContainer`を横並び）
- `difference` → `DifferenceMapView`（`wiData1`/`wiData2`を`grid_id`でjoinしてクライアント側で差分計算）

**3. カスタムプロファイル編集** (`editorMode`)
`handleOpenEditor` → `/profiles/custom/defaults` で初期値取得 → `ProfileEditor` で重み/理想距離を編集
→ `handleApplyCustomProfile` → `calculateCustomWI` (`useMutation`) → 成功時に `wiData` を差し替え、
`setEditorMode(false)` でエディタを閉じる。キャンセル時は同じく `setEditorMode(false)`。
（以前は `toggleEditorMode()` で開閉していたため、キャンセル直後に計算が完了するとエディタが
再度開いてしまう競合があった。現在は明示的な `setEditorMode` で固定の状態に遷移させている。）

**4. エクスポート**
- `ExportButtons`: 地図を `html2canvas` でキャプチャしPNG化、または `wiData` をCSV化
- `Report/PDFReportGenerator` + `utils/pdfGenerator.js`: `jsPDF` でグラフ画像・統計表・地図を
  含むPDFを生成。**日本語フォントは組み込まれていない**ため、エリア名・プロファイル名に日本語が
  含まれる場合はPDF上で正しく表示されない（既知のギャップ節を参照）。

### コンポーネント間の注意点

- Leaflet の `bindPopup()` はポップアップHTMLを `innerHTML` として挿入するため、テンプレート
  リテラルでユーザー入力（カスタムプロファイル名など）をそのまま埋め込むとXSSになる。
  `utils/escapeHtml.js` の `escapeHtml()` を通してから埋め込むこと（`MapView.jsx` /
  `ComparisonMapView.jsx` / `DifferenceMapView.jsx` で使用中の既存パターンに倣う）。
- `ErrorBoundary` はReactのクラスコンポーネントで、`componentDidCatch` 内は必ず `this.setState()`
  を使うこと（直接 `this.state = ...` を書くと再描画がスケジュールされない）。

## デプロイ構成（Docker）

`docker-compose.yml` はリポジトリルートを **バックエンドのビルドコンテキスト**として使う
（`context: .`, `dockerfile: backend/Dockerfile`）。これは `config/` がリポジトリルート直下に
あり、`backend/` 単体をコンテキストにすると `COPY config ./config` が失敗するため。

```
docker-compose.yml
├── backend  … build context "." + backend/Dockerfile
│              volumes: ./data:/app/data:ro, ./config:/app/config:ro
│              env: DATA_DIR=/app/data/processed, CONFIG_DIR=/app/config
└── frontend … build context "./frontend"
               nginx が静的ファイル配信 + /api を backend:8000 にプロキシ
```

`backend/src/wi/config.py` と `backend/src/wi/api/dependencies.py` は起動時に
`CONFIG_DIR` / `DATA_DIR` 環境変数を最優先で参照し、未設定ならリポジトリの相対パスから
推測する（ローカル実行と Docker 実行の両方で動くようにするため）。**新しく環境変数を増やす
場合はこの2箇所を両方直すこと。**

`.dockerignore`（リポジトリルート）はビルドコンテキストが拡大したことに合わせて
`frontend/node_modules` や `data/` 等を除外している。

## 開発環境セットアップ

### バックエンド

```bash
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt   # pytest, ruff, mypy 等（テストコード自体は未整備）

# APIサーバー起動（ローカルではCONFIG_DIR/DATA_DIRは未設定でOK、リポジトリ相対パスにフォールバックする）
uvicorn src.wi.api.main:app --reload --port 8000
# → http://localhost:8000/docs でSwagger UI
```

### フロントエンド

```bash
cd frontend
npm install
npm run dev     # http://localhost:5173
npm run build   # dist/ に本番ビルド
npm run preview # ビルド成果物をローカルで確認
```

バックエンドが起動していない状態でも `npm run dev` / `build` は成功する（APIコールは
コンソールにエラーが出るだけでアプリはクラッシュしない。`ErrorBoundary` とReact Queryの
エラーハンドリングによる）。

## セキュリティ上の注意点

- **パストラバーサル**: `area` / `profile` はファイル名に直接埋め込まれるため、
  `DataLoader` / `AmenitiesService` / `CustomWIService` の各メソッド冒頭で
  `^[A-Za-z0-9_-]+$` にマッチしない値を `ValueError`（→ HTTP 400）で弾いている。
  **新しくこれらの値を使ってパスを組み立てるコードを追加する場合は、必ず同じバリデーションを
  再利用すること。**
- **XSS**: Leaflet ポップアップは `innerHTML` 相当で挿入されるため、ユーザー由来の文字列は
  `utils/escapeHtml.js` を通す。
- **CSP**: `frontend/nginx.conf` に `Content-Security-Policy` を設定済み。タイル画像の取得先
  （OpenStreetMap / CARTO）を増やす場合は `img-src` の許可リストを更新すること。
- **エラーメッセージ**: 多くのルーターが `except Exception as e: raise HTTPException(500, detail=str(e))`
  としており、内部の例外メッセージ（ファイルパス等）がそのままクライアントに返る。本番公開する
  場合は要検討（未対応、既知のギャップ）。

## 既知のギャップ・技術的負債

README.md やコード内コメントが前提としているが、**実装が存在しない／実質死んでいる**もの:

| 項目 | 状況 |
|---|---|
| `backend/src/wi/data`（`OSMDataLoader`, `KokudoDataLoader`, `DataMerger`） | `phase1_download_data.py` と `scripts/test_setup.py` がimportするが、モジュール自体がリポジトリに存在しない。Phase 1のデータ取得機能は現状動作しない |
| `backend/src/wi/hedonic/` | README記載のヘドニック分析（重み推定）モジュール。未実装 |
| `backend/src/wi/cache/` | README記載のキャッシング層。未実装（実際のキャッシュはAPI層の`lru_cache`のみで、後述の通り実質効いていない） |
| `config/api.yaml` | CORSオリジンやキャッシュTTL等を定義しているが、**どのコードからも読み込まれていない**。実際のCORS設定は`api/main.py`にハードコード |
| `DataLoader` / `AmenitiesService` の `@lru_cache` | サービスがリクエスト毎に再生成されるため、意図された「ロード済みデータのメモリキャッシュ」は機能していない |
| `backend/ src/`（誤ったディレクトリ名） | `wi/api/main.py` の重複コピーが1つ入っているだけの不要ディレクトリ。削除可能 |
| `async def` のルーターハンドラ内で同期的な `geopandas` I/O | `wi.py` / `amenities.py` / `custom_profile.py` の各ハンドラは `async def` だが中身は同期処理。並行リクエスト数が増えるとイベントループをブロックする |
| PDFレポートの日本語フォント | `jsPDF` の既定フォントにCJKグリフが無く、`pdfGenerator.js` に日本語フォント登録が未実装（コード中に明記されたTODO） |
| テストスイート | `pytest` はrequirements-dev.txtにあるが、`backend/tests/` 相当のテストコードは存在しない。動作確認は `scripts/test_setup.py`（手動実行スクリプト）のみ |

新機能を実装する際は、上記のうち特に「`src/wi/data`が存在しない」「`lru_cache`が効いていない」
「非同期ハンドラ内の同期I/O」の3点は、パフォーマンスや動作に直接影響するため優先して認識しておくこと。
