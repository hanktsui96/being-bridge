"""字幕只能顯示結構化回應內的文字，串流提早關閉時必須保留失敗狀態。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from translate import _stream_result


def message(content, done=False):
    return json.dumps({"message": {"content": content}, "done": done}).encode()


class StreamingTranslation(unittest.TestCase):
    def test_partial_quoted_text_and_both_scripts(self):
        content = json.dumps({"translation": '火車上寫著 "A7"。'}, ensure_ascii=False)
        quote = content.index('A7') - 1
        first = content.index("火") + 1
        chunks = [message(content[:first]), message(content[first:quote]), message(content[quote:]), message("", True)]
        partials = []
        with patch("translate.time.monotonic", side_effect=[1, 2, 3]):
            result = _stream_result(chunks, lambda trad, simp: partials.append((trad, simp)))
        self.assertEqual(result["message"]["content"], content)
        self.assertEqual(partials[0], ("火", "火"))
        self.assertEqual(partials[-1], ('火車上寫著 "A7"。', '火车上写着 "A7"。'))
        self.assertTrue(all("translation" not in trad for trad, _ in partials))

    def test_incomplete_stream_cannot_become_final(self):
        with self.assertRaisesRegex(RuntimeError, "未完整結束"):
            _stream_result([message('{"translation":"請稍等')], lambda *_: None)

    def test_error_event_after_partial(self):
        with self.assertRaisesRegex(RuntimeError, "串流中止"):
            _stream_result([message('{"translation":"請稍等'), b'{"error":"cancelled"}'], lambda *_: None)


if __name__ == "__main__":
    unittest.main()
