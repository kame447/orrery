# マルチマシンの自動更新（オプトイン）

複数の Cockpit と Telemetry の更新先を、CI を通過した同一のリビジョンの組に固定します。
通常の更新コマンドや既存マシンの設定は変更しません。

## 配布元

Cockpit の GitHub リポジトリで Actions の repository variable
`ORRERY_FLEET_TELEMETRY_REPO` に対応する公開 Telemetry リポジトリの
`owner/repository` を設定します。Publish fleet release ワークフローが
Cockpit の master の CI 成功時と毎時、両方の master の最新 push CI を確認します。
どちらかが未完了・失敗している場合は前の配布版を維持します。
`fleet-release` ブランチの `fleet-release.json` にコミットと CI run ID が記録されます。
配布ブランチを信頼できる管理者だけが変更できるようにしてください。

## 各マシン

両リポジトリに配布元を指す Git remote を設定し、既存のチェックアウトを
配布版へ fast-forward できることを確認してください。独自の履歴を消す操作は行いません。
以下は両 remote 名が fork の例です。既定値は origin です。

```sh
python3 scripts/fleet_sync.py --cockpit-remote fork --telemetry-remote fork
python3 scripts/fleet_schedule.py --cockpit-remote fork --telemetry-remote fork
python3 scripts/fleet_schedule.py --cockpit-remote fork --telemetry-remote fork --enable
```

最初の二つは確認のみです。最後は macOS の LaunchAgent または Linux の user
systemd timer を登録します。登録後はおおむね5分間隔で確認し、
ネットワークから復帰した際にも再確認します。macOS では既存の desktop の
backend 自動再起動、Linux では `orrery-cockpit.service` と
backend lifecycle の drain/停止ガードを利用します。対象サービスを使用している
ことを確認してから有効化してください。

初期版は安全を優先し、待機中を含む live agent が存在するマシンでは更新を保留します。
他のマシンから更新コマンドを受け取ったり、任意の remote を追加したりしません。
ローカル変更がある場合も保留します。各マシンが独立に更新するため、一斉切替ではありません。
インストール前のコミットと結果は
`$XDG_STATE_HOME/orrery/fleet/<scope>/state.json`（既定は
`~/.local/state/orrery/fleet/<scope>/state.json`）に記録されます。
途中で失敗・中断した場合は自動更新を停止します。データベースやサービス状態を
巻き戻す安全性は一律に保証できないため、Git reset による自動ロールバックはしません。
原因を確認し復旧した後だけ `fleet_sync.py --apply --retry` を使用してください。
Telemetry の実行中バイナリのコミットは現在 API が返さないため、
インストール成功・チェックアウトの SHA・dashboard health を照合します。

停止時は Linux の `systemctl --user disable --now orrery-fleet-sync.timer` を使います
（進行中の service は停止しません）。macOS は更新処理が終了したことをログで
確認してから LaunchAgent を unload してください。

## 同期状態の表示

Settings → Orrery → Fleet sync から、登録済みマシンごとの最終確認結果を閲覧できます。
Cockpit は稼働中の SHA、Telemetry はインストール済み SHA を配布対象と比較します。
自動同期を実行したマシンの状態は `~/.local/state/orrery/fleet/status.json`
（XDG_STATE_HOME が設定されていればその配下）に保存されます。
マシンごとに1つのスケジューラを設定してください。
古い Telemetry、スケジューラ未設定、通信できないマシンは同期済みとは表示しません。
15分を超える最終確認結果には古い状態である旨を表示します。
設定画面の表示中だけ60秒ごとに読み取り、Refresh で手動再取得できます。
表示は確認専用で、peer への更新指示を行うものではありません。
