### 画面が黒くなったときのための記録を追加

画面の部品の数などの数字を、1分ごとと、開いたとき・閉じたときに、このコンピュータの中だけに残します。直近2時間は1分ごと、それより前は10分に1件で、24時間分以上が残ります。会話の文、メールの件名、相手の名前、パスは残さず、外へも送りません。

- 残る場所: 画面を開いているアプリやブラウザの localStorage（キー `orrery.screen-record.v1`）。Mac アプリでは `~/Library/WebKit/com.orrery.app/` の下の `localstorage.sqlite3`
- 消し方: ブラウザでは開発者ツールで `localStorage.removeItem('orrery.screen-record.v1')`。Mac アプリでは終了してから、上のファイルに `sqlite3 <ファイル> "delete from ItemTable where key='orrery.screen-record.v1'"`
