"""台帳の書き込み — 小さな JSON の台帳を、二人が同時に書いても壊さずに書き戻す口。

作ったきっかけ（2026-11-10）:
  - 道具を並列に撃った時、二つの台帳の書き込みが Windows で WinError 32 になって落ちた。
    どちらも一時ファイルの名前が固定（道 + ".tmp"）で、二本が同じ一時ファイルを取り合っていた。
  - もう一つの穴: 読んでから書き戻すまでの間に別の書き手が足した分を、後から書いた側が上書きで消す。
    送信などの待ちを挟んで書き戻す台帳では、その間に別の口が足した分が消えうる。

口は二つ:
  書き換える(道, 中身)  … 呼ぶたびに別の名前の一時ファイルへ書き切ってから os.replace で置き換える。
                         Windows で読み手が本物を開いている一瞬は置き換えが PermissionError になるので、
                         少し待って試し直す。置き換えられなかった時は一時ファイルを消して例外を上げる
                         （前の中身はそのまま残る）。
  錠(道)              … 読む→直す→書き戻す、を一本ずつ通す。同じプロセスの中はスレッドの錠、
                         プロセスをまたぐ分は 道 + ".lock" のファイルの錠（別のプロセスからも
                         同じ台帳が書かれうる）。同じスレッドからの入れ子は通す。待ちきれなければ
                         TimeoutError を上げる（黙って錠なしで書かない）。
  ⚠ 錠を持ったまま await しない。同じスレッドの入れ子を通すので、イベントループの上で錠を持って
    待つと、同じループの別の仕事が素通りする。待ちを挟む台帳は、書き戻す時に錠の中で読み直して合わせる。
"""
from __future__ import annotations

import contextlib
import os
import tempfile
import threading
import time

_錠の表: dict[str, "_道の錠"] = {}
_表の錠 = threading.Lock()


def _鍵(道: str) -> str:
    return os.path.normcase(os.path.abspath(道))


def 書き換える(道: str, 中身: str | bytes, *, encoding: str = "utf-8", newline: str | None = None,
               試す回数: int = 20, 間: float = 0.05) -> None:
    """道 を 中身 で置き換える。一時ファイルは呼ぶたびに別の名前（同じフォルダ）。"""
    d = os.path.dirname(os.path.abspath(道)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(道) + ".", suffix=".tmp")
    try:
        if isinstance(中身, bytes):
            with os.fdopen(fd, "wb") as f:
                f.write(中身)
                f.flush()
                os.fsync(f.fileno())
        else:
            with os.fdopen(fd, "w", encoding=encoding, newline=newline) as f:
                f.write(中身)
                f.flush()
                os.fsync(f.fileno())
        for i in range(max(1, 試す回数)):
            try:
                os.replace(tmp, 道)
                return
            except PermissionError:
                if i + 1 >= 試す回数:
                    raise
                time.sleep(間)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


class _道の錠:
    def __init__(self, 道: str):
        self.道 = 道
        self.糸 = threading.RLock()
        self.深さ = 0
        self.手 = None

    def _ファイルを取る(self, 締め: float) -> None:
        f = open(self.道 + ".lock", "a+b")
        try:
            while True:
                try:
                    f.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.手 = f
                    return
                except OSError:
                    if time.monotonic() >= 締め:
                        raise TimeoutError(f"台帳の錠を取れない（ほかのプロセスが持っている）: {self.道}")
                    time.sleep(0.02)
        except BaseException:
            f.close()
            raise

    def _ファイルを返す(self) -> None:
        f, self.手 = self.手, None
        if f is None:
            return
        try:
            f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()


@contextlib.contextmanager
def 錠(道: str, 待つ秒: float = 10.0):
    """道 の台帳を一本ずつ通す（プロセスの中も外も）。同じスレッドの入れ子は通す。"""
    鍵 = _鍵(道)
    with _表の錠:
        l = _錠の表.get(鍵)
        if l is None:
            l = _錠の表[鍵] = _道の錠(鍵)
    締め = time.monotonic() + 待つ秒
    if not l.糸.acquire(timeout=max(0.0, 待つ秒)):
        raise TimeoutError(f"台帳の錠を取れない（同じプロセスの別の書き手が持っている）: {道}")
    try:
        if l.深さ == 0:
            l._ファイルを取る(締め)
        l.深さ += 1
        try:
            yield
        finally:
            l.深さ -= 1
            if l.深さ == 0:
                l._ファイルを返す()
    finally:
        l.糸.release()
