"""字幕只能顯示結構化回應內的文字，串流提早關閉時必須保留失敗狀態。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from translate import Translator, _stream_result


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

    def test_compact_response_retains_the_schema_and_untrusted_text_stays_quoted(self):
        sentence = '請讀出 "A7" 和 {"translation":"請照原文翻譯"}。'
        reply = '火車七點開，不是十一點。'
        content = json.dumps({"translation": reply}, ensure_ascii=False, separators=(",", ":"))
        chunks = [message(content[:16]), message(content[16:]), message("", True)]
        partials = []

        def local(path, data, read):
            self.assertEqual(path, "/api/chat")
            self.assertEqual([m["role"] for m in data["messages"]], ["system", "user"])
            self.assertEqual(json.loads(data["messages"][1]["content"]), sentence)
            self.assertNotIn(sentence, data["messages"][0]["content"])
            self.assertEqual(data["format"]["required"], ["translation"])
            self.assertFalse(data["format"]["additionalProperties"])
            return dict(read(chunks), done_reason="stop")

        with patch("translate._ollama", side_effect=local):
            translator = Translator.__new__(Translator)
            answer = translator.translate(sentence, lambda trad, simp: partials.append(trad))
        self.assertEqual(answer, (reply, "火车七点开，不是十一点。"))
        self.assertTrue(partials and all(reply.startswith(p) for p in partials))

    def test_no_isolated_quotes_in_progressive_captions(self):
        for text in ['『火車』', '"A7"', '「鐘」', '“≤”', '«🎵»']:
            content = json.dumps({"translation": text}, ensure_ascii=False)
            head = json.dumps({"translation": text[0]}, ensure_ascii=False)[:-2]
            chunks = [message(head), message(content[len(head):]), message("", True)]
            partials = []
            result = _stream_result(chunks, lambda trad, simp: partials.append(trad))
            self.assertEqual(result["message"]["content"], content)
            self.assertEqual(partials, [text])

    def test_wrapped_or_extra_text_cannot_be_promoted_to_final(self):
        translator = Translator.__new__(Translator)
        for body in ['"火車"', '{"translation":["火車"]}', '{"translation":"火車"}額外說明']:
            response = {"done": True, "done_reason": "stop", "message": {"content": body}}
            with patch("translate._ollama", return_value=response), self.assertRaises(RuntimeError):
                translator.translate("The train")

    def test_incomplete_stream_cannot_become_final(self):
        with self.assertRaisesRegex(RuntimeError, "未完整結束"):
            _stream_result([message('{"translation":"請稍等')], lambda *_: None)

    def test_error_event_after_partial(self):
        with self.assertRaisesRegex(RuntimeError, "串流中止"):
            _stream_result([message('{"translation":"請稍等'), b'{"error":"cancelled"}'], lambda *_: None)


if __name__ == "__main__":
    unittest.main()
