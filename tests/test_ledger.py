# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import ledger_write as 台帳

ROOT = Path(__file__).resolve().parents[1]


def _並べて走らせる(n, 手):
    errors = []

    def 包む(i):
        try:
            手(i)
        except BaseException as e:  # noqa: BLE001 — 柵が拾う
            errors.append(repr(e))

    ts = [threading.Thread(target=包む, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    return errors


def test_同時に書いても一時ファイルを取り合わず残さない(tmp_path):
    道 = str(tmp_path / "x.json")

    def 手(i):
        for k in range(30):
            台帳.書き換える(道, json.dumps({"i": i, "k": k}))

    assert _並べて走らせる(8, 手) == []
    assert json.loads(Path(道).read_text(encoding="utf-8"))["k"] == 29
    assert not list(tmp_path.glob("*.tmp"))


def test_bytesも書ける(tmp_path):
    道 = tmp_path / "b.bin"
    台帳.書き換える(str(道), b"\x00\x01")
    assert 道.read_bytes() == b"\x00\x01"


@pytest.mark.skipif(os.name != "nt", reason="開いている間に置き換えられないのは Windows だけ")
def test_読み手が開いている間は待って置き換える(tmp_path):
    道 = tmp_path / "x.json"
    道.write_text("前", encoding="utf-8")
    f = open(道, encoding="utf-8")
    結果 = []
    t = threading.Thread(target=lambda: 結果.append(台帳.書き換える(str(道), "後")))
    t.start()
    time.sleep(0.3)
    assert 道.read_text(encoding="utf-8") == "前"
    f.close()
    t.join(10)
    assert 結果 == [None]
    assert 道.read_text(encoding="utf-8") == "後"


def test_置き換えられなければ一時ファイルを消して前の中身のまま(tmp_path, monkeypatch):
    道 = tmp_path / "x.json"
    道.write_text("前", encoding="utf-8")

    def 断る(a, b):
        raise PermissionError(13, "held")

    monkeypatch.setattr(台帳.os, "replace", 断る)
    with pytest.raises(PermissionError):
        台帳.書き換える(str(道), "後", 試す回数=3, 間=0.0)
    assert 道.read_text(encoding="utf-8") == "前"
    assert not list(tmp_path.glob("*.tmp"))


def test_錠は同じスレッドの入れ子を通し別のスレッドは待たせる(tmp_path):
    道 = str(tmp_path / "x.json")
    with 台帳.錠(道):
        with 台帳.錠(道):
            pass
        結果 = []

        def 取る():
            try:
                with 台帳.錠(道, 待つ秒=0.2):
                    結果.append("取れた")
            except TimeoutError:
                結果.append("待ちきれない")

        t = threading.Thread(target=取る)
        t.start()
        t.join(5)
        assert 結果 == ["待ちきれない"]
    with 台帳.錠(道, 待つ秒=0.2):
        pass


def test_錠はプロセスをまたぐ(tmp_path):
    道 = str(tmp_path / "x.json")
    合図 = tmp_path / "ready"
    code = (
        "import sys, time, pathlib; sys.path.insert(0, sys.argv[1]);"
        "import ledger_write as t;\n"
        "with t.錠(sys.argv[2]):\n"
        "    pathlib.Path(sys.argv[3]).write_text('1'); time.sleep(2.0)\n"
    )
    p = subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-c", code, str(ROOT), 道, str(合図)])
    try:
        締め = time.monotonic() + 30
        while not 合図.exists():
            assert p.poll() is None, "子が錠を取る前に落ちた"
            assert time.monotonic() < 締め
            time.sleep(0.05)
        with pytest.raises(TimeoutError):
            with 台帳.錠(道, 待つ秒=0.3):
                pass
        assert p.wait(30) == 0
        with 台帳.錠(道, 待つ秒=5):
            pass
    finally:
        if p.poll() is None:
            p.kill()


def test_錠の中で読んで足せば一件も消えない(tmp_path):
    道 = str(tmp_path / "list.json")
    台帳.書き換える(道, "[]")

    def 手(i):
        for k in range(15):
            with 台帳.錠(道):
                今 = json.loads(Path(道).read_text(encoding="utf-8"))
                今.append(f"{i}-{k}")
                台帳.書き換える(道, json.dumps(今))

    assert _並べて走らせる(6, 手) == []
    assert len(json.loads(Path(道).read_text(encoding="utf-8"))) == 90
