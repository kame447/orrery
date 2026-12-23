### 画面が黒くなったときのための記録を追加

画面の部品の数などの数字を、1分ごとと、開いたとき・閉じたときに、このコンピュータの中だけに残します。直近2時間は1分ごと、それより前は10分に1件で、24時間分以上が残ります。会話の文、メールの件名、相手の名前、パスは残さず、外へも送りません。

- 残る場所: 画面を開いているアプリやブラウザの localStorage（キー `orrery.screen-record.v1`）。Mac アプリでは `~/Library/WebKit/com.orrery.app/` の下の `localstorage.sqlite3`
- 読み方と消し方: Mac アプリは終了してから扱います。読むときは上のファイルの写しを取り、写しを開きます（動いている間に元のファイルを書き換えない）。消すときは終了後に `sqlite3 <ファイル> "delete from ItemTable where key='orrery.screen-record.v1'"`。ブラウザでは開発者ツールで `localStorage.removeItem('orrery.screen-record.v1')`
- 実機の Mac アプリでのファイルの場所は、まだ確かめていません
