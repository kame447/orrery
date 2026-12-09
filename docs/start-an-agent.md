# agent を起動して依頼する

![New agent にタスクを入れて Launch。入力欄から依頼を送り、Reader で返事を開く](images/guides/start-an-agent.gif)

1. 左上の **New agent**（`+` アイコン）を押し、タスク、モデル、作業フォルダーを選んで **Launch** を押します。
2. 左の一覧で起動した agent を選び、中央の下にある入力欄に依頼を書いて **Enter** を押します。
3. ペイン上部の Reader アイコンを押すと、作業の流れと返事を読みやすく確認できます。

科学者の肖像を選ぶと名前が決まり、形容詞は変えられます。OpenCode Go・DeepSeek・Local LLM は[接続の初回設定](native-setup.md)を済ませ、**Harness** で dsh または Hermes を選びます。[Telemetry の dashboard](view-telemetry.md) から起動するときは、Telemetry の **NEW AGENT** を使います。

## Gemini Web に相談する

Claude Code または Codex CLI を選ぶと、道具欄の `Gemini Web` をオンにできます。[Gemini Web 接続の準備](https://github.com/kame447/orrery-telemetry/blob/master/integrations/gemini_web/README.md)を済ませ、専用ブラウザで Google にログインしてから起動してください。この選択は、起動する agent に Web 版 Gemini へ質問する MCP ツールを渡します。Gemini 自体を作業用 agent として起動するものではありません。

設定がない場合は起動エラーを表示し、下書きを残します。選択は下書きの再表示時にも保持しますが、モデルの提供元や Harness を切り替えた場合はオフに戻ります。実行中の agent の道具は変更しません。

[English](en/start-an-agent.md) · [画面一覧](cockpit-map.md) · [NEW AGENT の詳しい設定](usage.md#new-agent)
