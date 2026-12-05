"""Offline regressions for stale DOM and reply correlation."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import bot
import chatgpt as cg
import mcp_server as server

class ComposerCheckTest(unittest.TestCase):
    """A composer that got an old draft back is cleared and refilled; nothing extra is ever sent."""
    def run_insert(self, views):
        page = SimpleNamespace(evaluate=lambda *a: views.pop(0))
        with patch.object(cg, 'insert_paragraphs') as ins, patch.object(cg, 'clear_draft') as clr:
            cg.insert_checked(page, 'line one\nline two')
        return ins.call_count, clr.call_count

    def test_clean_insert_is_sent(self):
        self.assertEqual(self.run_insert(['line one\nline two']), (1, 0))

    def test_extra_copy_is_cleared_and_refilled(self):
        self.assertEqual(self.run_insert(['line one line one\nline two', '', 'line one\nline two']), (2, 1))

    def test_extra_copy_that_stays_is_not_sent(self):
        with self.assertRaises(RuntimeError):
            self.run_insert(['line one line one\nline two', ''] * 3)


class ReplyIdentityTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for module, attr, path in ((bot,'STATE_FILE',self.root/'state.json'),
                                   (bot,'MODE_FILE',self.root/'mode.json'),
                                   (bot,'STATUS_FILE',self.root/'status.json'),
                                   (bot,'REPLIES',self.root/'replies'),
                                   (server,'ROOT',self.root),
                                   (server,'STATUS',self.root/'status.json'),
                                   (server,'REPLIES',self.root/'replies')):
            self.enterContext(patch.object(module,attr,path))
        self.enterContext(patch.object(bot,'log'))
        self.worker=bot.Bot(SimpleNamespace(pages=[object()]),False,None)
        self.c=bot.Chat('abc','Task')
        self.worker.chats[self.c.id]=self.c
        self.st=self.worker.state.chat('abc','Task')
        self.old=self.view('u1','a1','old task')
        self.new=self.view('u2','a2','new task')
    def view(self,u,a,p,**extra):
        return dict(path='/c/abc',idle=True,role='assistant',lastKey=a,userKey=u,
                    userHash=cg.prompt_digest(p),userHashLoose=cg.loose_digest(p),unitKeys=[u,a],textLen=20,draft='',**extra)
    def test_prompt_normalization_never_accepts_prefix(self):
        self.assertEqual(cg.user_digest('You said:  new\n task … Show more'),cg.prompt_digest('new task'))
        self.assertNotEqual(cg.user_digest('new … Show more'),cg.prompt_digest('new task'))
        self.assertEqual(cg.user_digest('You said: new\n task\nShow less'),cg.prompt_digest('new task'))
        self.assertNotEqual(cg.user_digest('new Show less'),cg.prompt_digest('new task'))
    def test_dropped_code_fence_matches_loosely_only(self):
        prompt='port\n```ts\nconst a = 1;\n```\n- history is bars'
        shown='port\n```ts\nconst a = 1;\n- history is bars'     # the chat view lost one fence line
        self.worker.begin_task(self.c,prompt,self.old,'request')
        seen=self.view('u2','a2',shown)
        self.assertNotEqual(seen['userHash'],self.st['reply_task']['prompt_sha256'])
        self.assertTrue(self.worker.reply_matches(self.c,seen))
        self.assertFalse(self.worker.reply_matches(self.c,self.view('u2','a2','port const a = 1; - history')))
        self.assertFalse(self.worker.reply_matches(self.c,{**seen,'userKey':'u1'}))
        # A task saved before 0.4.1 has no loose digest: the exact rule still applies.
        del self.st['reply_task']['prompt_loose']
        self.assertFalse(self.worker.reply_matches(self.c,seen))
    def test_loose_capture_card_is_accepted_by_server(self):
        prompt='port\n```\ncode\n```\nend'
        self.worker.begin_task(self.c,prompt,self.old,'request')
        seen=self.view('u2','a2','port\n```\ncode\nend')
        with patch.object(cg,'status',return_value=seen),patch.object(cg,'last_assistant',return_value={'key':'a2','userKey':'u2','full':'ported','code':None}),patch.object(self.worker,'save_pictures',return_value=[]):
            self.worker.capture(self.c,cg.reply_signature(seen))
        self.worker.write_status()
        card=server._card('Task')
        self.assertIsNotNone(card)
        self.assertEqual(card['request_id'],'request')
        self.assertEqual(card['prompt_sha256'],cg.prompt_digest(prompt))
    def test_old_visible_reply_rejected_after_send(self):
        self.worker.begin_task(self.c,'new task',self.old,'request')
        self.assertFalse(self.worker.reply_matches(self.c,self.old))
        self.assertTrue(self.worker.reply_matches(self.c,self.new))
        self.assertFalse(self.worker.reply_matches(self.c,{**self.new,'role':'user'}))
        self.assertFalse(self.worker.reply_matches(self.c,{**self.new,'idle':False}))
        self.assertFalse(self.worker.reply_matches(self.c,{**self.new,'path':'/c/other'}))
    def test_repeated_identical_prompt_requires_new_user_key(self):
        self.worker.begin_task(self.c,'old task',self.old,'request')
        self.assertFalse(self.worker.reply_matches(self.c,self.old))
        self.assertTrue(self.worker.reply_matches(self.c,self.view('u3','a3','old task')))
        self.st['reply_task']['user_key']='u3'
        self.assertFalse(self.worker.reply_matches(self.c,self.view('u4','a4','old task')))
    def test_floor_disallows_stale_window(self):
        self.st['verified_user_key']='u2'
        self.assertFalse(self.worker.reply_matches(self.c,self.old))
        self.assertTrue(self.worker.reply_matches(self.c,self.new))
        later=self.view('u3','a3','manual task')
        later['unitKeys']=['u2','a2','u3','a3']
        self.assertTrue(self.worker.reply_matches(self.c,later))
    def test_capture_rejects_changed_message_identity(self):
        self.worker.begin_task(self.c,'new task',self.old,'request')
        with patch.object(cg,'last_assistant',return_value={'key':'a1','userKey':'u1','full':'old','code':None}):
            self.assertIsNone(self.worker.verified_answer(self.c,self.new))
        with patch.object(cg,'last_assistant',return_value={'key':'a2','userKey':'u2','full':'new','code':None}),patch.object(cg,'status',return_value=self.old):
            self.assertIsNone(self.worker.verified_answer(self.c,self.new))
    def test_pending_invalidates_cached_card_even_with_old_status(self):
        self.st.update(verified_user_key='u1',card_sig=['a1','u1',20])
        self.worker.state.save()
        self.worker.write_status()
        f=self.root/'replies'/'Task'/'latest.json'
        f.parent.mkdir(parents=True)
        card=dict(verified=True,id='abc',chat='Task',user_key='u1',answer_key='a1',request_id=None,prompt_sha256=self.old['userHash'])
        f.write_text(json.dumps(card))
        self.assertIsNotNone(server._card('Task'))
        self.worker.begin_task(self.c,'new task',self.old,'request')
        self.assertIsNone(server._card('Task'))
        # A restart must retain the outstanding prompt.
        restarted=bot.Bot(SimpleNamespace(pages=[object()]),False,None)
        self.assertFalse(restarted.reply_matches(self.c,self.old))
        self.assertTrue(restarted.reply_matches(self.c,self.new))
    def test_successful_capture_creates_correlated_card(self):
        self.worker.begin_task(self.c,'new task',self.old,'request')
        with patch.object(cg,'status',return_value=self.new),patch.object(cg,'last_assistant',return_value={'key':'a2','userKey':'u2','full':'new response','code':None}),patch.object(self.worker,'save_pictures',return_value=[]):
            self.worker.capture(self.c,cg.reply_signature(self.new))
        self.worker.write_status()
        card=server._card('Task')
        self.assertEqual(card['request_id'],'request')
        self.assertEqual(card['prompt_sha256'],cg.prompt_digest('new task'))
        self.assertFalse(self.st['reply_task']['pending'])
    def test_ambiguous_send_is_not_retried_or_reported_done(self):
        with patch.object(cg,'visit_chat'),patch.object(cg,'status',return_value=self.old),patch.object(self.worker,'verified_answer',return_value={'full':'old'}),patch.object(cg,'send_message',side_effect=RuntimeError('uncertain')) as send:
            r=self.worker.run_command(dict(kind='send',title='Task',text='new task',id='request'))
        self.assertEqual(r['status'],'unverified')
        self.assertTrue(self.st['reply_task']['pending'])
        send.assert_called_once()
    def test_same_length_new_message_not_same_signature(self):
        self.assertNotEqual(cg.reply_signature(self.old),cg.reply_signature(self.new))

if __name__=='__main__':
    unittest.main()
