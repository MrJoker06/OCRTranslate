"""Hidden smoke test against an independently supplied original Tencent GGUF."""
import json
import tempfile
import time
from pathlib import Path

from desktop import wait_until_idle
from languages import LANGUAGES
from translation_engine import EngineChoice, FAST, QUALITY


def engine_self_test(root, basic, doc, book, model, result):
    root.withdraw()
    choice = basic.pipeline.choice
    assert choice.engine == "m2m" and choice.hy is None
    assert doc.pipeline is basic.pipeline
    checks = {"fast_default": True}
    term = "Hierarchical Gaussian Mixture Normalizing Flows"
    basic.source.set(LANGUAGES["en"])
    basic.target.set(LANGUAGES["zh"])
    basic.left.insert("1.0", term)
    basic.start()
    wait_until_idle(basic)
    checks["m2m100"] = basic.right.get("1.0", "end-1c")
    assert "地理混合物" in checks["m2m100"]
    with tempfile.TemporaryDirectory(dir=result.parent, prefix="engine-check-") as scratch:
        path = Path(scratch)
        config = path / "settings.json"
        choice.settings = config
        assert basic.engine_bar._apply("hy", model)
        assert choice.hy is None and basic.engine_bar.value.get() == QUALITY
        read = EngineChoice(choice.runtime, config, choice.threads)
        assert read.engine == "hy" and read.model == model.resolve() and read.hy is None
        assert not basic.right.get("1.0", "end-1c")
        t0 = time.monotonic()
        basic.start()
        wait_until_idle(basic)
        checks["hy_en_zh"] = basic.right.get("1.0", "end-1c")
        checks["hy_en_zh_first_s"] = round(time.monotonic() - t0, 2)
        assert all(word in checks["hy_en_zh"] for word in ("高斯", "混合", "流")), checks
        assert ("归一化" in checks["hy_en_zh"] or "正规化" in checks["hy_en_zh"]), checks
        engine = choice.hy
        assert engine is not None
        book.select(1)
        fixture = path / "test.txt"
        fixture.write_text("Unused original; editing replaces this line.", encoding="utf-8")
        doc.load(fixture)
        def wait():
            deadline = time.monotonic() + 170
            while doc.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            assert not doc.busy and not doc.error, doc.error
        wait()
        def no_ocr(*args, **kwargs):
            raise AssertionError("translation attempted OCR")
        basic.pipeline.process_image = no_ocr
        doc.original.delete("1.0", "end")
        doc.original.insert("1.0", "Low-rank adaptation of large language models")
        root.update()
        doc.translate()
        wait()
        checks["hy_document_edit_zh"] = doc._get(doc.translated)
        assert "低秩" in checks["hy_document_edit_zh"] and choice.hy is engine, checks
        doc.source.set(LANGUAGES["ja"])
        doc.target.set(LANGUAGES["zh"])
        doc._changed_language(None)
        doc.original.delete("1.0", "end")
        doc.original.insert("1.0", "ファイルが保存されました。")
        root.update()
        doc.translate()
        wait()
        checks["hy_ja_zh"] = doc._get(doc.translated)
        assert "文件" in checks["hy_ja_zh"] and "保存" in checks["hy_ja_zh"], checks
        assert basic.engine_bar._apply("m2m")
        assert basic.engine_bar.value.get() == FAST and choice.hy is None
        assert json.loads(config.read_text(encoding="utf-8"))["engine"] == "m2m"
        assert not doc._get(doc.translated) and "保存" in doc._get(doc.original)
        checks["shared_engine_edit_switch_and_persistence"] = True
        read.model = path / "missing.gguf"
        try:
            read.run("test", "en-zh", lambda *_: "unexpected fallback")
        except RuntimeError as error:
            assert "缺失" in str(error), str(error)
        else:
            raise AssertionError("missing model should not silently switch to M2M100")
        checks["missing_model_rejected"] = True
    result.write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")