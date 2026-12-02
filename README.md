# fio-ledger-write

小さな JSON の台帳を、**二人が同時に書いても壊さずに書き戻す**ための口です。

Two primitives for small JSON ledgers that several writers touch at once:
an atomic rewrite with a fresh temp file per call, and a lock that spans threads *and* processes.

自律エージェント「フィオ」の中で使っている部品を、そのまま切り出した物です。

## 口は二つ

- `書き換える(道, 中身)` … 呼ぶたびに別の名前の一時ファイル（同じフォルダ）へ書き切って、`os.replace` で置き換えます。Windows で読み手が開いている一瞬は置き換えが断られるので、少し待って試し直します。置き換えられなかった時は一時ファイルを消して例外を上げます（前の中身は残ります）。
- `錠(道)` … 読む→直す→書き戻す、を一本ずつ通します。同じプロセスの中はスレッドの錠、プロセスをまたぐ分は `道 + ".lock"` のファイルの錠（Windows は `msvcrt.locking`、それ以外は `fcntl.flock`）。同じスレッドの入れ子は通します。待ちきれなければ `TimeoutError` を上げます（黙って錠なしで書きません）。

```python
import json, ledger_write as 台帳

with 台帳.錠("tasks.json"):
    今 = json.load(open("tasks.json", encoding="utf-8"))
    今.append({"id": 1})
    台帳.書き換える("tasks.json", json.dumps(今, ensure_ascii=False))
```

⚠ 錠を持ったまま `await` しないでください。同じスレッドの入れ子を通すので、イベントループの上で錠を持って待つと、同じループの別の仕事が素通りします。待ちを挟む台帳は、書き戻す時に錠の中で読み直して合わせます。

## なぜ

固定の一時ファイル名（`道 + ".tmp"`）で書く口を二本並べて撃つと、同じ一時ファイルを取り合って落ちます。もう一つ、読んでから書き戻すまでの間に別の書き手が足した分を、後から書いた側が上書きで消します。どちらも例外を出さずに起きることがあります。

## テスト

```
pip install -e .[dev]
pytest
```

依存はありません（標準ライブラリだけ）。

## License

MIT
