# Lineage の Mail 表示（fork #88 の参考画面）

対象: [kame447/orrery #88](https://github.com/kame447/orrery/pull/88)、表示コードの commit `3f8c40bb5bd99fccf7a8394a6b6a5b21607f581b`。

2026-12-14 に、既存の隔離ブラウザー fixture を使って撮影しました。表示用のコードは対象 commit のままです。架空の8エージェントを設定し、1600 × 1000 の viewport から Lineage ダイアログの上部 1180 × 500 を切り出しています。

- 上段の Coordinator、Audit、Review は独立したエージェントです。Coordinator と両隣との Mail 接続は直線です。
- WorkerA〜E は Coordinator の子です。Mail がある WorkerA〜D は親子の経路をそのまま使います。
- 黄色は Mail の履歴がある接続、白い WorkerE の線は親子関係だけです。全員を待機中にしています。
- 通信の件数は表示確認用の仮データです。実際のエージェント・通信内容・本番 API は使用していません。

元データは `bridge/tests/test_mini_orrery_selection.py` の `test_idle_lineage_mail_is_visible_for_all_delivered_pairs` と同じ構造です。Mini Graph と全画面の両方に6本の Mail 接続があることを確認しました。

## 再生成

この checkout で `scripts/test-browser.sh start` を実行し、出力された `ORRERY_TEST_CDP_URL` を環境変数に設定します。開発用 Python で `python -m pytest -q docs/images/review-657/capture.py` を実行すると PNG が更新されます。終了後は `scripts/test-browser.sh stop` で撮影専用ブラウザーを停止します。
