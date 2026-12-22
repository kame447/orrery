# メイン / サブの自動追従（オプトイン）

メインにしたマシンが動かしている版（Cockpit と Telemetry のコミットの組）へ、
サブのマシンが追従します。既定は「使わない」で、通常の更新コマンドは変わりません。

## 役割

各マシンの `~/.orrery/fleet.json` に書きます。無い場合と読めない場合は `off` です。

```json
{"schema": 1, "role": "sub", "main": "<接続済み peer のラベル>"}
```

| 役割 | 定期実行がすること |
|---|---|
| `off`（既定） | 何もしません |
| `main` | 自分が動かしている版を報告します。自分は更新しません（`"main": null`） |
| `sub` | 選んだメイン（接続済みの peer）の版へ追従します |

役割はそのマシンの `~/.orrery/fleet.json` に保存します。画面の設定のように同期されず、
他のマシンからは読み書きできません。保存しただけでは何も取得も更新もしません。
定期実行を登録したマシンでは、次の周期からその役割で動きます。

## サブがメインから受け取るもの

手元の Cockpit の peer 接続（今の相互 TLS と証明書の固定）で、メインの
マシン情報を読みます。使うのは 2 つのコミット ID だけです。取得はサブ自身の
Git remote から行い、次のどれかに当てはまる場合は何もしません。

- メインに接続できない、報告が 15 分より古い
- 相手の報告が、自分は main だと示していない（メインの Telemetry が役割を中継しない版を含む）
- メインが版を報告できる状態ではない
- メインの GitHub リポジトリがサブの remote と違う
- どちらかのコミットが、master の push CI に成功していない（または確認できない）
- コミットが remote の master に含まれない、または fast-forward できない

CI は、変わらない側も含めて両方のコミットを毎回確かめます。役割、エージェントの空き、
両方の変更（未追跡を含む）は、CI の確認の後、更新を始める直前にもう一度確かめます。

サブは、稼働中の Telemetry が版を返さない場合、メインが同じ版でも進んだ版でも
更新しません。一度手動で更新してください。

他の更新元へ切り替えることはありません。

メインが版を報告するのは、両方のチェックアウトに変更が無く、稼働中の Cockpit が
チェックアウトと同じで、両方の HEAD が remote の master に含まれる場合だけです。Telemetry は、稼働中の
dashboard が返す commit（インストール時に記録した版）で確かめます。返さない版や、
変更のある checkout から入れた版では報告しません。
**メインに master に無いコミットがある間、サブは追従しません。**

## 定期実行

```sh
python3 scripts/fleet_sync.py
python3 scripts/fleet_schedule.py
python3 scripts/fleet_schedule.py --enable
```

最初の二つは確認のみです。remote 名が origin でない場合は
`--cockpit-remote` と `--telemetry-remote` を指定します。最後は macOS の
LaunchAgent または Linux の user systemd timer を登録し、おおむね5分間隔で実行します。
メインとサブの両方で登録してください。追従の遅れは最大で約10分です。

macOS では desktop の backend 自動再起動、Linux では `orrery-cockpit.service` と
backend lifecycle の停止ガードを使います。`orrery-cockpit.service` はこの機能では
作成しません。無い場合や、新しい backend を読み込めない場合は Cockpit を止めず、
手動の再起動を待ちます。停止後に起動できない場合は起動だけを3回まで試し、失敗として残します。
**この場合、Cockpit は止まったままです。**

## 更新を保留する条件

待機中を含む live agent がいるマシン、チェックアウトに変更があるマシンは保留し、
次の周期でメインを読み直します。常駐の event sink（program が `orrery-muse` /
`orrery-dot`）は数えません。更新はこれらを停止も再起動もしませんが、dashboard の
再起動中はそれを使う呼び出しが失敗します。program が分からない行は保留します。

何も変更する前に更新コマンドが断った場合も保留します。**更新は途中で失敗すると
その状態で止まり、自動では前の版に戻りません。** インストールの途中で失敗・
中断した場合は自動更新を停止します。データベースやサービス状態を安全に巻き戻せる
とは限らないため、自動ロールバックはしません。結果と更新前のコミットは
`~/.local/state/orrery/fleet/<scope>/state.json`（`XDG_STATE_HOME` があればその下）に
記録されます。原因を直した後で `fleet_sync.py --apply --retry` を使ってください。
再起動待ちの間に手動で更新した場合も `--retry` で解除します。

停止は、役割を `off` にするか、Linux では
`systemctl --user disable --now orrery-fleet-sync.timer`、macOS では更新が終わった
ことをログで確認してから LaunchAgent を unload してください。
