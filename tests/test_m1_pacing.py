"""在固定時鐘和可控模型下，重現繁忙時的排程、同句校對和追趕。"""
import sys, unittest, io, json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src/m1"))
from live import Session, DraftPacing
from segments import Utterance

def clip(end, num=1, near=False, draft=True):
    return Utterance(num,0,end,bytes(2*int(end*16000)),draft,queued_at=end,near_end=near)

def verified():
    s=Session(SimpleNamespace(json=True,verify=True),io.StringIO())
    s.engines=Mock()
    s.engines.language="auto"
    s.engines.secondary.return_value=("whisper","")
    s.engines.select.return_value="qwen"
    return s

class Adapt(unittest.TestCase):
    def test_updates_after_first_remain_fast_while_idle(self):
        p=DraftPacing()
        for n in range(20):
            t=.64+.4*n
            x=clip(t)
            self.assertFalse(p.skip(x,t))
            p.finish(x,t,t+.28)

    def test_save_work_on_redundant_intermediate_drafts_only(self):
        p=DraftPacing()
        p.finish(clip(.64),0,.9)
        self.assertTrue(p.skip(clip(1.04),1.1))
        self.assertTrue(p.skip(clip(2.14),1.1))
        self.assertFalse(p.skip(clip(1.04,near=True),1.1))
        self.assertFalse(p.skip(clip(1.04,draft=False),1.1))
        self.assertFalse(p.skip(clip(1.04,num=2),1.1))
        self.assertFalse(p.skip(clip(3.24),1.1))

    def test_resume_after_fast_results_or_idle_break(self):
        p=DraftPacing()
        p.finish(clip(1),0,1.2)
        p.finish(clip(2),1.2,1.4)
        self.assertTrue(p.skip(clip(3),1.5))
        p.finish(clip(3),1.6,1.9)
        self.assertFalse(p.skip(clip(3.4),2.1))
        p.finish(clip(4),2.6,3.8)
        self.assertTrue(p.skip(clip(4.4),4))
        self.assertFalse(p.skip(clip(4.4),6.4))

    def test_dropped_draft_cannot_replace_verified_text(self):
        s=verified()
        s.pacing.finish(clip(.64),10,11.0)
        s.audioq.get=Mock(side_effect=[clip(1.04),clip(1.3,near=True),clip(1.3,draft=False),None])
        s.engines.decode.return_value=("先不要走。","zh")
        with patch("live.time.monotonic",return_value=11.2):
            s.reviewq.put=Mock(side_effect=lambda job:job.future.set_result(("先不要走。","zh")))
            s.recognize()
        events=[json.loads(x) for x in s.output.getvalue().splitlines()]
        self.assertEqual([d['phase'] for d in events],["draft","original","review"])
        self.assertEqual(s.engines.decode.call_count,1)
        self.assertEqual(s.count['reviews'],1)
        self.assertEqual(s.count['dropped'],0)

    def disagreement(self, timeout=False, backlog=False, manual=False, unrelated=False, bad=False):
        s=verified()
        s.pacing.slow=2
        s.engines.language="yue" if manual else "auto"
        item=clip(1.5,draft=False)
        other="你想要卡片嗎？" if not unrelated else "你想要Cards嗎？"
        original="你想要Cards呀？"
        proposal="你想要Card呀？"
        job=s.begin_review(1,'whisper',item.wav())
        job.future.set_result((other,"zh"))
        order=[]
        with patch("live.time.monotonic",return_value=10) as clock:
            def hear(model, data):
                order.append('primary')
                clock.return_value+=.66 if timeout else .42
                if backlog:s.audioq.put(clip(2.2,num=2,draft=False))
                return proposal,"yue"
            def parallel(verify):
                self.assertTrue(verify.cantonese)
                self.assertEqual(verify.wav,item.wav())
                order.append('secondary')
                verify.future.set_result("你唔想要Card呀？" if bad else "你想要card呀？")
            s.engines.decode.side_effect=hear
            s.reviewq.put=Mock(side_effect=parallel)
            out, meta=s.verify_source(item,item.wav(),"qwen","yue",original)
        return order,out,meta["review"]

    def test_parallel_independent_evidence_during_slowdown(self):
        self.assertEqual(self.disagreement(),(["secondary","primary"],"你想要Card呀？","corrected"))

    def test_parallel_does_not_override_deadline_backlog_or_negation(self):
        for key in ("timeout","backlog","bad"):
            with self.subTest(key=key):
                order,out,status=self.disagreement(**{key:True})
                self.assertEqual((order,out,status),(["secondary","primary"],"你想要Cards呀？","retained"))

    def test_never_force_language_on_manual_or_unrelated_utterance(self):
        for key in ("manual","unrelated"):
            with self.subTest(key=key):
                order,out,status=self.disagreement(**{key:True})
                self.assertNotIn("secondary",order)
                self.assertEqual((out,status),("你想要Cards呀？","retained"))
    def test_only_slow_ordinary_cross_language_paraphrases_skip_optional_replay(self):
        for when,slow,alt,code,expected in [
             (2.7,2,"你今天吃了什麼？","zh",0),
             (2.7,0,"你今天吃了什麼？","zh",1),
             (1.6,2,"你今天吃了什麼？","zh",1),
             (2.7,2,"你今天吃了什麼？","yue",1),
             (2.7,2,"你今天沒有吃嗎？","zh",1),
             (2.7,2,"你今天吃了三個嗎？","zh",1),
             (2.7,2,"你今天吃了pasta嗎？","zh",1),
             (2.7,2,"你今日食咗咩呀？","zh",0)]:
            with self.subTest(when=when,slow=slow,alt=alt,code=code):
                s=verified(); s.pacing.slow=slow
                x=clip(1.5,draft=False)
                txt="你今日食咗咩呀？"
                s.begin_review(1,"whisper",x.wav()).future.set_result((alt,code))
                s.engines.decode.return_value=(txt,"yue")
                with patch("live.time.monotonic",return_value=when):
                    chosen,info=s.verify_source(x,x.wav(),"qwen","yue",txt)
                self.assertEqual(chosen,txt)
                self.assertEqual(info['review'],"agree" if alt==txt else "retained")
                self.assertEqual(s.count['reviews'],1)
                self.assertEqual(s.engines.decode.call_count,expected)
if __name__=='__main__':unittest.main()
