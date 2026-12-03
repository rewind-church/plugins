import base64, hashlib, importlib.util, pathlib, sqlite3, sys, tempfile, types, unittest
from unittest.mock import patch

base = pathlib.Path(sys.argv.pop()) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[2]  # engine source
pkg = types.ModuleType('copyreview'); pkg.__path__ = []
core = types.ModuleType('copyreview.core')
state = types.ModuleType('copyreview.state')
state.Store = lambda *_: types.SimpleNamespace(file_fingerprint=lambda _, data: hashlib.sha256(data).hexdigest())
state.local_data_dir = lambda: None
sys.modules.update({'copyreview': pkg, 'copyreview.core': core, 'copyreview.state': state})
spec = importlib.util.spec_from_file_location('copyreview.outlook', base / 'engine/copyreview/outlook.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def addr(value):
    return {'emailAddress': {'address': value}}

class Provider:
    owner, author = 'review@example.test', 'author@example.test'
    def __init__(self):
        self.posts = []
        self.calls = []
        self.account = 'review-account'
        self.sent, self.failure, self.draft = False, '', None
        self.item = {'id': 'message-1', 'conversationId': 'thread-1', 'internetMessageId': '<original@example.test>',
                     'sender': addr(self.author), 'from': addr(self.author), 'toRecipients': [addr(self.owner)],
                     'isDraft': False, 'parentFolderId': 'inbox1', 'hasAttachments': True,
                     'subject': 'News', 'receivedDateTime': '2026-12-02T03:00:00Z'}

    def call(self, method, route, payload=None, missing=False):
        path = route.removeprefix(m.GRAPH).split('?')[0]
        self.calls.append(path)
        if method == 'POST':
            self.posts.append((path, payload))
            if path.endswith('/createReply'):
                self.draft = {'id': 'draft-1', 'conversationId': 'thread-1', 'isDraft': True,
                              'parentFolderId': 'drafts1', 'toRecipients': [addr(self.author)]}
                if self.failure == 'create': raise ValueError('response lost')
                if self.failure == 'recipient': self.draft['toRecipients'] = [addr('other@example.test')]
                return self.draft.copy()
            if self.failure == 'send': raise ValueError('response lost')
            self.draft.update(isDraft=False, parentFolderId='sentitems1', internetMessageId='<sent@example.test>')
            return {}
        if path == 'me': return {'id': self.account, 'mail': self.owner}
        if path.endswith('/inbox/messages'): return {'value': [self.item]}
        if path.startswith('me/mailFolders/'): return {'id': path.split('/')[-1]+'1'}
        if path == 'me/messages/draft-1': return self.draft
        if path.endswith('/attachments'): return {'value': [{'id': 'att-1', 'name': 'news.txt', 'size': 4}]}
        if path.endswith('/attachments/att-1'):
            return {'id': 'att-1', '@odata.type': '#microsoft.graph.fileAttachment', 'isInline': False,
                    'contentBytes': base64.b64encode(b'copy').decode()}
        return self.item

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = sqlite3.connect(':memory:', isolation_level=None)
        self.addCleanup(self.db.close)
        self.provider = Provider()
        self.engine = m.Outlook(self.provider, self.db, self.provider.account,
                                self.provider.owner, self.tmp.name, '2026-12-01T00:00:00Z')

    def discover(self):
        return self.engine.discover()['pending'][0]

    def review(self, item=None):
        item = item or self.discover()
        def finish(*args, **kwargs):
            self.assertEqual(kwargs['sender'], self.provider.author)
            return {'route': 'submitter', 'email': {'body': 'Please check the date.'}}
        with patch.object(core, 'finish', finish, create=True):
            return self.engine.review(item['item_id'], hashlib.sha256(b'copy').hexdigest())

    def test_restored_run_creates_one_draft_and_reconciles_native_send(self):
        item = self.discover(); key = item['item_id']
        self.assertEqual(self.engine.discover()['imported'], 0)
        self.assertEqual(self.review(item)['draft']['status'], 'drafted')
        self.assertEqual(self.review(item)['draft']['status'], 'drafted')
        self.provider.draft.update(isDraft=False, parentFolderId='sentitems1', internetMessageId='<sent@example.test>')
        self.assertEqual(self.engine.delivery(key)['status'], 'sent')
        self.assertEqual(self.engine.delivery(key)['status'], 'sent')
        self.assertEqual(len(self.provider.posts), 1)

    def test_uncertain_create_not_repeated(self):
        item = self.discover()
        self.provider.failure = 'create'
        with self.assertRaisesRegex(ValueError, 'response lost'): self.review(item)
        self.assertEqual(self.review(item)['draft']['status'], 'unknown')
        self.assertEqual(len(self.provider.posts), 1)

    def test_disappeared_draft_stays_unknown(self):
        item = self.discover(); key = item['item_id']
        self.review(item)
        self.provider.draft = None
        self.assertEqual(self.engine.delivery(key)['status'], 'unknown')
        self.assertEqual(len(self.provider.posts), 1)

    def test_wrong_or_modified_recipient_never_sent(self):
        item = self.discover(); key = item['item_id']
        self.provider.failure = 'recipient'
        with self.assertRaisesRegex(ValueError, 'identity does not match'): self.review(item)
        self.assertEqual(self.engine.delivery(key)['status'], 'unknown')
        self.assertEqual(len(self.provider.posts), 1)

    def test_unbound_mailbox_never_reads_inbox(self):
        self.provider.account = 'wrong-account'
        with self.assertRaisesRegex(ValueError, 'does not match'): self.engine.discover()
        self.assertEqual(self.provider.calls, ['me'])

    def test_unbound_reply_to_rejected(self):
        self.provider.item['replyTo'] = [addr('other@example.test')]
        self.assertEqual(self.engine.discover()['pending'], [])
        self.assertEqual(self.provider.posts, [])

    def test_control_needs_original_sender_thread_and_reference(self):
        item = self.discover(); self.review(item)
        self.provider.draft.update(isDraft=False, parentFolderId='sentitems1', internetMessageId='<sent@example.test>')
        self.provider.item.update(id='control-1', hasAttachments=False,
                                  uniqueBody={'contentType':'text','content':'send it on'},
                                  internetMessageId='<control@example.test>', receivedDateTime='2026-12-02T05:00:00Z')
        self.assertEqual(self.engine.discover()['imported'], 0)
        self.provider.item['internetMessageHeaders'] = [{'name':'In-Reply-To','value':'<sent@example.test>'}]
        self.provider.item['sender'] = addr('other@example.test')
        self.assertEqual(self.engine.discover()['imported'], 0)
        self.provider.item['sender'] = addr(self.provider.author)
        self.assertEqual(self.engine.discover()['pending'][0]['kind'], 'control')

    def test_attachment_neighbor_has_distinct_review_key(self):
        class TwoAttachments(Provider):
            def call(self, method, route, payload=None, missing=False):
                p = route.split("?", 1)[0]
                if method == "GET" and p.endswith("/attachments"):
                    return {"value": [
                        {"id": "att-1", "name": "same.txt", "size": 4},
                        {"id": "att-2", "name": "same.txt", "size": 4}]}
                if method == "GET" and p.endswith("/attachments/att-2"):
                    return {"id": "att-2", "@odata.type": "#microsoft.graph.fileAttachment",
                            "isInline": False, "contentBytes": base64.b64encode(b"copy").decode()}
                return super().call(method, route, payload, missing)
        self.engine.graph = TwoAttachments()
        rows = self.engine.discover()["pending"]
        keys = []
        def finish(*args, **kwargs):
            keys.append(kwargs["submission_key"])
            return {"route": "review", "email": None}
        for row in rows:
            with patch.object(core, "finish", finish, create=True):
                self.engine.review(row["item_id"], hashlib.sha256(b"copy").hexdigest())
        self.assertEqual(len(set(keys)), 2)
        self.assertNotEqual(rows[0]["path"], rows[1]["path"])

    def test_unexpected_paginated_host_not_used(self):
        existing = self.provider.call
        def bad(method, route, payload=None, missing=False):
            if "/inbox/messages?" in route:
                return {"value": [], "@odata.nextLink": "https://foreign.example.test/next"}
            return existing(method, route, payload, missing)
        self.provider.call = bad
        with self.assertRaisesRegex(ValueError, "pagination location"):
            self.engine.discover()
        self.assertFalse(any("foreign.example" in path for path in self.provider.calls))

    def test_exact_message_does_not_return_unrelated_pending(self):
        other = self.discover()
        self.provider.item = {**self.provider.item, "id": "message-2",
                              "internetMessageId": "<two@example.test>"}
        chosen = self.engine.discover("message-2")["pending"]
        self.assertEqual(len(chosen), 1)
        self.assertNotEqual(chosen[0]["item_id"], other["item_id"])
        self.assertEqual(len(self.engine.discover()["pending"]), 2)

    def test_control_claim_deduplicates_two_matching_control_replies(self):
        original = self.discover()
        self.review(original)
        self.provider.draft.update(isDraft=False, parentFolderId="sentitems1",
                                   internetMessageId="<sent@example.test>")
        self.provider.item.update(id="control-1", hasAttachments=False,
                                  uniqueBody={"contentType":"text", "content":"send it on"},
                                  internetMessageId="<first-control@example.test>",
                                  receivedDateTime="2026-12-02T05:00:00Z",
                                  internetMessageHeaders=[{"name":"In-Reply-To", "value":"<sent@example.test>"}])
        first = self.engine.discover("control-1")["pending"][0]
        first_message = self.provider.item.copy()
        self.provider.item.update(id="control-2", internetMessageId="<second-control@example.test>")
        second = self.engine.discover("control-2")["pending"][0]
        second_message = self.provider.item.copy()
        api = self.provider.call
        def messages(method, path, payload=None, missing=False):
            route = path.split("?", 1)[0]
            if method == "GET" and route == "me/messages/control-1":
                return first_message
            if method == "GET" and route == "me/messages/control-2":
                return second_message
            return api(method, path, payload, missing)
        self.provider.call = messages
        with patch.object(core, "finish", lambda *_a, **_kw: {"route":"review", "email":None}, create=True):
            fingerprint = hashlib.sha256(b"copy").hexdigest()
            self.assertEqual(self.engine.review(first["item_id"], fingerprint)["status"], "ok")
            self.assertEqual(self.engine.review(second["item_id"], fingerprint)["status"], "skipped")
            self.assertEqual(self.engine.review(first["item_id"], fingerprint)["status"], "ok")

    def _revision_fixture(self, key, *, name="news.txt", ref="<sent@example.test>", content=b"edit"):
        self.provider.draft.update(isDraft=False, parentFolderId="sentitems1", internetMessageId="<sent@example.test>")
        self.assertEqual(self.engine.delivery(key)["status"], "sent")
        self.provider.item.update(id="revision-1", internetMessageId="<revision@example.test>",
                                  receivedDateTime="2026-12-02T05:00:00Z",
                                  internetMessageHeaders=[{"name": "In-Reply-To", "value": ref}])
        original_call = self.provider.call
        def changed(method, route, payload=None, missing=False):
            path = route.split("?", 1)[0]
            if method == "GET" and path.endswith("/revision-1/attachments"):
                return {"value": [{"id": "att-1", "name": name, "size": len(content)}]}
            if method == "GET" and path.endswith("/revision-1/attachments/att-1"):
                return {"id": "att-1", "isInline": False, "@odata.type": "#microsoft.graph.fileAttachment",
                        "contentBytes": base64.b64encode(content).decode()}
            return original_call(method, route, payload, missing)
        self.provider.call = changed

    def test_exact_new_attachment_continues_waiting_series(self):
        original = self.discover()
        self.review(original)
        self._revision_fixture(original["item_id"])
        revised = self.engine.discover("revision-1")["pending"][0]
        self.assertEqual(revised["kind"], "revision")
        self.assertNotEqual(revised["path"], original["path"])
        def finish(*args, **kwargs):
            self.assertEqual(kwargs["submission_key"], "outlook-" + original["item_id"])
            self.assertFalse(kwargs["asked_for_review"])
            return {"route": "review", "round": 2, "email": None}
        with patch.object(core, "finish", finish, create=True):
            result = self.engine.review(revised["item_id"], hashlib.sha256(b"edit").hexdigest())
        self.assertEqual((result["round"], result["route"]), (2, "review"))
        self.assertEqual(self.engine._item(original["item_id"])[3], "closed")

    def test_wrong_attachment_name_does_not_join_prior_round(self):
        original = self.discover()
        self.review(original)
        self._revision_fixture(original["item_id"], name="unrelated.txt")
        self.assertEqual(self.engine.discover("revision-1")["pending"][0]["kind"], "file")
        self.assertEqual(self.engine._item(original["item_id"])[3], "waiting")

    def test_wrong_reply_reference_does_not_join_prior_round(self):
        original = self.discover()
        self.review(original)
        self._revision_fixture(original["item_id"], ref="<other-thread@example.test>")
        self.assertEqual(self.engine.discover("revision-1")["pending"][0]["kind"], "file")

    def test_same_content_reply_not_another_round(self):
        original = self.discover()
        self.review(original)
        self._revision_fixture(original["item_id"], content=b"copy")
        self.assertEqual(self.engine.discover("revision-1")["pending"], [])
        self.db.execute("UPDATE items SET state='closed' WHERE key=?", (original["item_id"],))
        self.assertEqual(self.engine.discover("revision-1")["imported"], 0)
        self.assertEqual(self.engine.discover("revision-1")["pending"], [])

    def test_revision_and_control_share_one_prior_claim(self):
        original = self.discover()
        self.review(original)
        self._revision_fixture(original["item_id"])
        revised = self.engine.discover("revision-1")["pending"][0]
        revision_message = self.provider.item.copy()
        self.provider.item.update(id="control-2", hasAttachments=False,
                                  internetMessageId="<control@example.test>",
                                  uniqueBody={"contentType": "text", "content": "send it on"})
        control = self.engine.discover("control-2")["pending"][0]
        self.assertEqual(control["kind"], "control")
        with patch.object(core, "finish", lambda *a, **kw: {"route": "review", "email": None}, create=True):
            self.engine.review(control["item_id"], hashlib.sha256(b"copy").hexdigest())
        self.provider.item = revision_message
        with patch.object(core, "finish", side_effect=AssertionError("losing reply may not finish"), create=True):
            result = self.engine.review(revised["item_id"], hashlib.sha256(b"edit").hexdigest())
        self.assertEqual(result["status"], "skipped")

    def test_attachment_mutation_rejected(self):
        item = self.discover()
        pathlib.Path(item['path']).write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'file changed'): self.review(item)
        self.assertEqual(self.provider.posts, [])

    def test_outlook_link_metadata_never_contacted(self):
        self.provider.item.update(hasAttachments=False, uniqueBody={'contentType':'text','content':'https://share.example.test/a'})
        item = self.discover()
        self.assertEqual(item['kind'], 'attach_pdf')
        self.assertEqual(self.engine.review(item['item_id'])['draft']['status'], 'drafted')
        self.assertFalse(any('share.example' in v for v in self.provider.calls))

if __name__ == '__main__': unittest.main(verbosity=2)
