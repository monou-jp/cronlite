# 貢献の手引き

cronlite に関心を持っていただき、ありがとうございます。不具合の報告、提案、プルリクエストを歓迎します。

## 方針

cronlite は「**1ファイル・追加のライブラリなし・常駐なし**」で、共有サーバでもそのまま動くことを大切にしています。

- 本体は `cronlite.py` の1ファイルのままにします
- 標準ライブラリだけを使います
- Python 3.7 でも動く書き方にします（`:=` や `match`、新しい型の書き方は使いません）
- 画面やエラーの文言は、専門用語をなるべく避けた日本語にします

大きな機能を足す前に、Issue で相談していただけると助かります。

## 開発の始め方

```sh
git clone https://github.com/monou-jp/cronlite.git
cd cronlite
python -m unittest discover -s tests -v
```

追加のライブラリは要りません。

## プルリクエスト

1. 変更に合わせてテスト（`tests/`）を追加・修正してください
2. すべてのテストが通ることを確かめてください
3. 利用者に見える変更は `CHANGELOG.md` の先頭に書いてください
4. 必要なら `README.md` と `docs/index.html` も更新してください

## 不具合の報告

次の内容があると、原因を早く見つけられます。

- cronlite の版（`python3 cronlite.py --version`）
- Python の版と OS
- 再現の手順（最小の `jobs.py` など）
- 期待した動きと、実際の動き（出力やエラーの全文）

脆弱性は公開の Issue ではなく、[SECURITY.md](SECURITY.md) の方法でお知らせください。
