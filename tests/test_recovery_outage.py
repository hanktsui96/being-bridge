"""本機翻譯服務短暫停止回應時，保留原文並自動重試。"""
import io
import json
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src/m1"))
from live import Session
from translate import LocalServiceTimeout,_ollama

def meta(num,text):return dict(id=num,source=text,start_s=num,end_s=num+.4)
def session():
    s=Session(SimpleNamespace(json=True,verify=True),io.StringIO())
    s.start=time.monotonic()
    return s

def events(s):
    return [json.loads(x) for x in s.output.getvalue().splitlines()]

class Outage(unittest.TestCase):
    def test_confirmed_failure_preserves_source_and_next_pass_revalidates(self):
        s=session()
        failed=s.translator=Mock()
        failed.translate.side_effect=LocalServiceTimeout("服務暫停")
        resumed=Mock()
        resumed.translate.return_value=("火車", "火车")
        s.transq.get=Mock(side_effect=[(meta(1,"First"),False),(meta(2,"Train"),False),None])
        with patch("live.Translator",return_value=resumed) as reconnect:
            s.translations()
        reconnect.assert_called_once_with(timeout=2)
        a,b=events(s)
        self.assertEqual((a["phase"],a["source"],b["phase"],b["source"]),("translation_error","First","final","Train"))
        self.assertNotIn("traditional",a)
        self.assertEqual((s.count['translation_errors'],s.count['finals']),(1,1))

    def test_invalid_model_never_receives_caption_after_outage(self):
        s=session()
        s.translator=Mock()
        s.translator.translate.side_effect=LocalServiceTimeout()
        s.transq.get=Mock(side_effect=[(meta(1,"First"),False),(meta(2,"Private"),False),None])
        with patch("translate._ollama",return_value={"models":[]}) as request:
            s.translations()
        request.assert_called_once_with("/api/tags",timeout=2)
        self.assertEqual([e["phase"] for e in events(s)],["translation_error","translation_error"])

    def test_failed_partial_does_not_repeat_for_every_new_draft(self):
        s=session()
        s.translator=Mock()
        other=Mock()
        other.translate.return_value=("七點", "七点")
        first,second,last=meta(1,"At"),meta(1,"At nine"),meta(1,"At seven")
        def steps():
            s.draft_meta=first
            yield first,True
            s.draft_meta=second
            yield second,True
            s.closed_draft_through=1
            s.confirmed_meta=last
            yield last,False
            yield None
        s.transq.get=Mock(side_effect=steps())
        s.translator.translate.side_effect=LocalServiceTimeout()
        with patch("live.Translator",return_value=other) as reconnect:
            s.translations()
        reconnect.assert_called_once_with(timeout=2)
        self.assertEqual(other.translate.call_count,1)
        self.assertEqual([e["traditional"] for e in events(s)],["七點"])

    def test_live_stream_idle_timeout_and_preload_have_separate_limits(self):
        connection=Mock()
        connection.getresponse.side_effect=TimeoutError()
        with patch("translate.http.client.HTTPConnection",return_value=connection) as handle:
            for read,limit in [(None,12),(lambda x:x,4)]:
                with self.assertRaises(LocalServiceTimeout):
                    _ollama("/api/chat",{},read=read)
                self.assertEqual(handle.call_args.kwargs["timeout"],limit)
        self.assertEqual(connection.close.call_count,2)

if __name__=='__main__':unittest.main()
