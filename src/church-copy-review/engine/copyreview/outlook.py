"""Bound Outlook review transport, independent of direct/folder intake."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import base64
import hashlib
import json
import os
import re
import sqlite3
import subprocess

from . import core
from .state import Store, local_data_dir

GRAPH = "https://graph.microsoft.com/v1.0/"
MESSAGE_FIELDS = (
    "id,conversationId,internetMessageId,sender,from,replyTo,toRecipients,ccRecipients,"
    "bccRecipients,subject,receivedDateTime,isDraft,parentFolderId,hasAttachments,"
    "uniqueBody,internetMessageHeaders"
)
def _date(value):
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            raise ValueError()
        return moment.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Outlook item is missing a valid received time.") from None


MAX_DATA = 24_000_000
SUPPORTED = {".docx", ".pdf", ".pptx", ".jpeg", ".jpg", ".png", ".txt", ".md", ".doc", ".pub"}
CONTROL = {"send it on", "send to review", "send it on.", "send to review."}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def address(value):
    return ((value or {}).get("emailAddress") or {}).get("address", "").strip().casefold()


def require_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_/+=-]{1,2048}", value):
        raise ValueError("Outlook did not return a usable immutable ID.")
    return value


def ident(*fields):
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


class Graph:
    """Make requests only to Microsoft Graph. Never accept a token as tool input."""

    def __init__(self, token):
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, method, path, data=None, missing=False):
        url = path if path.startswith(GRAPH) else GRAPH + path
        parsed = urlsplit(url)
        if (parsed.scheme, parsed.netloc) != ("https", "graph.microsoft.com") or not parsed.path.startswith("/v1.0/"):
            raise ValueError("Invalid Microsoft Graph URL.")
        req = Request(url, method=method,
                      headers={"Authorization": "Bearer " + self.token,
                               "Prefer": 'IdType="ImmutableId", outlook.body-content-type="text"',
                               "Content-Type": "application/json"},
                      data=json.dumps(data).encode() if data is not None else (b"" if method == "POST" else None))
        try:
            with self.opener.open(req, timeout=12) as rsp:
                raw = rsp.read(MAX_DATA + 1)
        except HTTPError as err:
            if missing and err.code == 404:
                return None
            raise ValueError(f"Microsoft Graph returned HTTP {err.code}. Check the Outlook connection.") from None
        except (OSError, URLError):
            raise ValueError("Microsoft Graph did not return a confirmed result.") from None
        if len(raw) > MAX_DATA:
            raise ValueError("Microsoft Graph response exceeded the bounded size.")
        return json.loads(raw) if raw else {}


class Outlook:
    def __init__(self, graph, db, mailbox_id, mailbox_address, workspace, since):
        if not mailbox_id or not re.fullmatch(r"[a-zA-Z0-9-]{5,128}", mailbox_id):
            raise ValueError("Configure the verified Outlook mailbox object ID on this host.")
        if not mailbox_address or "@" not in mailbox_address:
            raise ValueError("Configure the exact Outlook mailbox SMTP address on this host.")
        self.graph, self.db, self.mailbox = graph, db, mailbox_id
        self.smtp, self.ws = mailbox_address.strip().casefold(), Path(workspace).resolve(strict=True)
        self.scope = ident(self.mailbox, str(self.ws))
        self.since = _date(since)
        if not self.ws.is_dir():
            raise ValueError("Choose an existing review folder.")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS items(
                key TEXT PRIMARY KEY, scope TEXT NOT NULL, thread TEXT NOT NULL, kind TEXT NOT NULL,
                path TEXT, state TEXT NOT NULL, meta TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS delivery(
                key TEXT PRIMARY KEY, state TEXT NOT NULL, id TEXT
            );
            CREATE TABLE IF NOT EXISTS cursor(scope TEXT PRIMARY KEY, path TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS control_claim(prior TEXT PRIMARY KEY, control_key TEXT NOT NULL);
        """)

    def bind(self):
        me = self.graph.call("GET", "me?$select=id,mail,userPrincipalName")
        smtp = (me.get("mail") or me.get("userPrincipalName") or "").strip().casefold()
        if me.get("id") != self.mailbox or smtp != self.smtp:
            raise ValueError("The connected Outlook identity does not match the configured review mailbox.")
        inbox = self.graph.call("GET", "me/mailFolders/inbox?$select=id")
        return require_id(inbox.get("id"))

    def msg(self, message_id, missing=False):
        return self.graph.call("GET", "me/messages/" + quote(require_id(message_id), safe="")
                               + "?" + urlencode({"$select": MESSAGE_FIELDS}), missing=missing)

    def source(self, m, inbox):
        mid, thread = require_id(m.get("id")), require_id(m.get("conversationId"))
        origin = address(m.get("from"))
        if (m.get("isDraft") is not False or m.get("parentFolderId") != inbox or not origin
                or origin == self.smtp or address(m.get("sender")) != origin
                or self.smtp not in [address(x) for x in m.get("toRecipients") or []]
                or any(address(x) != origin for x in m.get("replyTo") or [])):
            raise ValueError("Outlook item is not bound to its original sender and this review inbox.")
        headers = {}
        for h in m.get("internetMessageHeaders") or []:
            headers.setdefault(str(h.get("name", "")).lower(), []).append(str(h.get("value", "")))
        if (any(x.lower().strip() != "no" for x in headers.get("auto-submitted", []))
                or any(x.lower().strip() in {"bulk", "list", "junk"} for x in headers.get("precedence", []))
                or headers.get("list-id")):
            raise ValueError("Automated and mailing-list messages are not review submissions.")
        message_id = m.get("internetMessageId")
        if not isinstance(message_id, str) or not re.fullmatch(r"<[^<>\s]{1,998}>", message_id):
            raise ValueError("Source message lacks a verifiable Internet message ID.")
        return dict(message=mid, thread=thread, origin=origin, internet_id=message_id,
                    date=_date(m.get("receivedDateTime")).isoformat(), subject=str(m.get("subject") or "")[:200])

    def _paths(self):
        review = self.ws / "Review"
        if review.is_symlink():
            raise ValueError("Outlook intake cannot use a symlinked Review folder.")
        review.mkdir(exist_ok=True)
        intake = review / ".outlook-intake"
        if intake.is_symlink():
            raise ValueError("Outlook intake cannot use a symlinked intake folder.")
        intake.mkdir(mode=0o700, exist_ok=True)
        return intake

    def _write_item(self, meta, slot, kind, ext="", data=None, *, state="pending"):
        key = ident(self.scope, meta["message"], slot)
        thread = ident(self.scope, meta["thread"], meta["origin"])
        self.db.execute("BEGIN IMMEDIATE")
        try:
            old = self.db.execute("SELECT key FROM items WHERE key=?", (key,)).fetchone()
            if old:
                self.db.commit()
                return None
            dest = None
            if data is not None:
                meta["digest"] = hashlib.sha256(data).hexdigest()
                dest = self._paths() / (key + ext)
                try:
                    with dest.open("xb") as f:
                        f.write(data)
                except FileExistsError:
                    if dest.is_symlink() or hashlib.sha256(dest.read_bytes()).hexdigest() != meta["digest"]:
                        raise ValueError("An existing Outlook import file no longer matches the inbox item.")
            self.db.execute("INSERT INTO items VALUES(?,?,?,?,?,?,?)",
                            (key, self.scope, thread, kind, str(dest) if dest else None, state, json.dumps(meta)))
            self.db.commit()
            return key
        except BaseException:
            self.db.rollback()
            raise

    def _list(self, path, expected_prefix):
        # Provider pagination only. Do not accept a model-supplied URL.
        for _ in range(20):
            if not path.startswith(expected_prefix):
                raise ValueError("Outlook returned an invalid pagination location.")
            result = self.graph.call("GET", path)
            yield from result.get("value", [])
            path = result.get("@odata.nextLink")
            if not path:
                return
        raise ValueError("Too many attachments to process this message safely.")

    def _reply_prior(self, message, meta, filename=None):
        """Find a unique waiting item on an exact, newer reply to an original or verified sent response."""
        refs = [h["value"].strip() for h in message.get("internetMessageHeaders") or []
                if str(h.get("name", "")).lower() == "in-reply-to" and isinstance(h.get("value"), str)]
        if len(refs) != 1:
            return None
        thread = ident(self.scope, meta["thread"], meta["origin"])
        waiting = self.db.execute(
            "SELECT key,meta FROM items WHERE thread=? AND state='waiting' AND kind IN ('file','body','revision')",
            (thread,)).fetchall()
        matches = []
        for key, encoded in waiting:
            prior = json.loads(encoded)
            if filename is not None and (not filename or len(filename) >= 250 or prior.get("name") != filename):
                continue
            if _date(meta["date"]) <= _date(prior["date"]):
                continue
            permitted_ref = prior["internet_id"]
            saved = self.db.execute("SELECT id FROM delivery WHERE key=?", (key,)).fetchone()
            if saved and saved[0]:
                outgoing = self.msg(saved[0], missing=True)
                if outgoing and outgoing.get("isDraft") is False:
                    if self._verify_reply(outgoing, prior) != saved[0]:
                        raise ValueError("Outlook returned a different immutable reply receipt.")
                    sent_id = self.graph.call("GET", "me/mailFolders/sentitems?$select=id")["id"]
                    if outgoing.get("parentFolderId") == sent_id:
                        permitted_ref = outgoing.get("internetMessageId") or permitted_ref
            if refs[0] == permitted_ref:
                matches.append({"prior": key, "series": prior.get("series", key)})
        return matches[0] if len(matches) == 1 else None

    def _intake(self, m, inbox):
        meta = self.source(m, inbox)
        if _date(meta["date"]) < self.since:
            return 0
        path = "me/messages/" + quote(meta["message"], safe="") + "/attachments"
        added, blockers = 0, []
        body = m.get("uniqueBody") or {}
        plain = body.get("content", "").strip() if str(body.get("contentType")).lower() == "text" else ""
        if m.get("hasAttachments"):
            accepted = []
            for a in self._list(GRAPH + path + "?$select=id,name,isInline,size", GRAPH + path + "?"):
                aid = require_id(a.get("id"))
                name = str(a.get("name") or "")[:250]
                ext = Path(name).suffix.lower()
                if a.get("isInline") is True:
                    continue
                if a.get("@odata.type", "").lower() not in {"", "#microsoft.graph.fileattachment"} or ext not in SUPPORTED:
                    blockers.append("unsupported_attachment")
                    continue
                if ext in {".doc", ".pub"}:
                    blockers.append("unsupported_attachment")
                    continue
                if not isinstance(a.get("size"), int) or not 0 < a["size"] <= 10_000_000:
                    blockers.append("attachment_size")
                    continue
                if ext in {".jpg", ".jpeg", ".png"} and (a["size"] < 20_000 or re.fullmatch(
                        r"image\d+\.(png|jpe?g)", name, re.I)):
                    continue
                accepted.append((aid, name, ext, a["size"]))
            for aid, name, ext, size in accepted:
                if self.db.execute("SELECT 1 FROM items WHERE key=?",
                                   (ident(self.scope, meta["message"], aid),)).fetchone():
                    continue
                full = self.graph.call("GET", path + "/" + quote(aid, safe=""))
                if (full.get("id") != aid or full.get("@odata.type", "").lower() != "#microsoft.graph.fileattachment"
                        or full.get("isInline") is not False):
                    raise ValueError("Outlook attachment identity changed during import.")
                data = base64.b64decode(full.get("contentBytes", ""), validate=True)
                if len(data) != size:
                    raise ValueError("Outlook attachment byte count did not match metadata.")
                prior = self._reply_prior(m, meta, filename=name) if len(accepted) == 1 and not blockers else None
                if prior:
                    # An unchanged attachment is not a new round. No duplicate feedback for an exact retry.
                    if self._item(prior["prior"])[4].get("digest") == hashlib.sha256(data).hexdigest():
                        self._write_item({**meta, "attachment": aid, "name": name, **prior},
                                         aid, "revision", state="superseded")
                        continue
                added += bool(self._write_item({**meta, "attachment": aid, "name": name, **(prior or {})},
                                               aid, "revision" if prior else "file", ext, data))
        if blockers:
            added += bool(self._write_item(meta, "attachment-notice", "attach_pdf"))
        if not m.get("hasAttachments"):
            # A control message can route to comms only after independently matching the waiting item.
            if plain.casefold() in CONTROL:
                prior = self._reply_prior(m, meta)
                if prior:
                    added += bool(self._write_item({**meta, **prior}, "control", "control"))
            elif re.fullmatch(r"https?://[^\s]+", plain):
                added += bool(self._write_item(meta, "cloud-link-notice", "attach_pdf"))
            elif plain and len(plain) <= 60_000 and re.match(r"(?i)^(?:please\s+)?(?:check|review)\s", plain):
                _, sep, submission = plain.partition("\n")
                if sep and submission.strip():
                    added += bool(self._write_item(meta, "body", "body", ".txt", submission.encode()))
        return added

    def discover(self, message_id=""):
        inbox = self.bind()
        if message_id:
            m = self.msg(message_id)
            if m.get("id") != require_id(message_id):
                raise ValueError("Outlook returned a different message than the one requested.")
            added = self._intake(m, inbox)
            more = False
        else:
            prefix = GRAPH + "me/mailFolders/inbox/messages?"
            cur = self.db.execute("SELECT path FROM cursor WHERE scope=?", (self.scope,)).fetchone()
            url = cur[0] if cur else prefix + urlencode({"$select": MESSAGE_FIELDS, "$top": 15, "$filter": "receivedDateTime ge " + self.since.strftime("%Y-%m-%dT%H:%M:%SZ")})
            if not url.startswith(prefix):
                raise ValueError("Invalid saved Outlook inbox cursor.")
            page = self.graph.call("GET", url)
            added, quarantined = 0, 0
            for m in page.get("value", []):
                try:
                    added += self._intake(m, inbox)
                except ValueError as err:
                    # Skip only malformed/ineligible source items; retry provider failures from this page.
                    if str(err) not in {
                        "Outlook item is not bound to its original sender and this review inbox.",
                        "Automated and mailing-list messages are not review submissions.",
                        "Source message lacks a verifiable Internet message ID.",
                        "Outlook item is missing a valid received time.",
                    }:
                        raise
                    quarantined += 1
            next_link = page.get("@odata.nextLink")
            if next_link:
                if not next_link.startswith(prefix):
                    raise ValueError("Invalid Outlook inbox pagination location.")
                self.db.execute("INSERT OR REPLACE INTO cursor VALUES(?,?)", (self.scope, next_link))
            else:
                self.db.execute("DELETE FROM cursor WHERE scope=?", (self.scope,))
            more = bool(next_link)
        query = "SELECT key,kind,path,meta FROM items WHERE scope=? AND state='pending'"
        params = (self.scope,)
        if message_id:
            query += " AND json_extract(meta, '$.message')=?"
            params += (message_id,)
        pending = self.db.execute(query + " ORDER BY rowid LIMIT 50", params).fetchall()
        return {"status": "ok", "imported": added, "more_pages": more,
                "pending": [{"item_id": a, "kind": b, "path": self._item(json.loads(m)["prior"])[2] if b == "control" else c} for a, b, c, m in pending],
                **({"skipped_ineligible": quarantined} if not message_id else {})}

    def _item(self, key):
        old = self.db.execute("SELECT thread,kind,path,state,meta FROM items WHERE key=? AND scope=?",
                              (key, self.scope)).fetchone()
        if not old:
            raise ValueError("No Outlook item with this ID in the selected workspace.")
        thread, kind, path, state, meta = old
        return thread, kind, path, state, json.loads(meta)

    def _claim_control(self, prior, control_key):
        self.db.execute(
            "INSERT OR IGNORE INTO control_claim SELECT key, ? FROM items "
            "WHERE key=? AND scope=? AND state='waiting'", (control_key, prior, self.scope))
        owner = self.db.execute("SELECT control_key FROM control_claim WHERE prior=?", (prior,)).fetchone()
        if owner and owner[0] == control_key:
            return True
        self.db.execute("UPDATE items SET state='superseded' WHERE key=? AND state='pending'", (control_key,))
        return False

    def review(self, item_id, doc_id="", model_findings=None, fixes=None, classification=None, rubric_ratings=None):
        inbox = self.bind()
        thread, kind, path, state, meta = self._item(item_id)
        current = self.source(self.msg(meta["message"]), inbox)
        if any(current.get(k) != meta[k]
               for k in ("message", "thread", "origin", "internet_id")):
            raise ValueError("The original Outlook message identity changed.")
        continued = kind in {"control", "revision"}
        series = meta.get("series", meta["prior"]) if continued else item_id
        if continued:
            _, _, original_path, previous_state, original = self._item(meta["prior"])
            if previous_state not in {"waiting", "closed"}:
                raise ValueError("The referenced submission is no longer waiting for this reply.")
            if kind == "control":
                path = original_path
        if path:
            src = Path(path)
            if src.is_symlink() or src.parent != self._paths() or not src.is_file():
                raise ValueError("The imported Outlook file is missing or was redirected.")
            data = src.read_bytes()
            expected = original["digest"] if kind == "control" else meta["digest"]
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("The imported Outlook file changed; do not review different bytes.")
            store = Store(self.ws)
            if store.file_fingerprint(src, data) != doc_id:
                raise ValueError("Review the exact Outlook-imported document first.")
            if continued and not self._claim_control(meta["prior"], item_id):
                return {"status": "skipped", "reason": "That review already has a different continuation."}
            # Caller does not control recipient, submission key, or asked_for_review.
            result = core.finish(doc_id, str(self.ws), model_findings, fixes, classification,
                                 submission_key="outlook-" + series,
                                 sender=meta["origin"], title=meta.get("name") or meta["subject"],
                                 mode="submission", asked_for_review=kind == "control",
                                 rubric_ratings=rubric_ratings)
            if result.get("already_finished"):
                # Durable recovery after a crash between local review and Outlook draft creation.
                with store.lock():
                    key = "outlook-" + series
                    call = f"{key}|{doc_id}|submission|" + ("asked" if kind == "control" else "first")
                    saved = store.find_call(call)
                    stored = store.load_findings(str(store.dir / "findings" / Path(saved["findings"]).name))
                    mail = (stored.get("result") or {}).get("email")
            else:
                mail = result.get("email")
        else:
            if kind != "attach_pdf":
                raise ValueError("Unknown Outlook intake type.")
            result = {"route": "submitter"}
            mail = {"body": "Could you reply to this message with a PDF attachment for copy review? Thank you."}
        if mail:
            delivery = self._draft(item_id, meta, mail["body"])
        else:
            delivery = {"status": "not_needed"}
        if delivery["status"] in {"drafted", "sent", "not_needed"}:
            if state == "pending":
                self.db.execute("UPDATE items SET state=? WHERE key=?",
                                ("waiting" if result["route"] != "review" and path and kind != "control" else "closed",
                                 item_id))
            if continued:
                self.db.execute("UPDATE items SET state='closed' WHERE key=?", (meta["prior"],))
        return {"status": "ok", "route": result["route"], "draft": delivery,
                "review_copy": result.get("review_copy"), "round": result.get("round")}

    def _verify_reply(self, draft, meta):
        if (draft.get("conversationId") != meta["thread"]
                or [address(x) for x in draft.get("toRecipients") or []] != [meta["origin"]]
                or draft.get("ccRecipients") or draft.get("bccRecipients")):
            raise ValueError("Outlook reply identity does not match its original sender and conversation.")
        return require_id(draft.get("id"))

    def _status(self, key, draft_id, meta):
        obj = self.msg(draft_id, missing=True)
        if not obj:
            return {"status": "unknown"}
        self._verify_reply(obj, meta)
        drafts = self.graph.call("GET", "me/mailFolders/drafts?$select=id")
        sent = self.graph.call("GET", "me/mailFolders/sentitems?$select=id")
        if obj.get("isDraft") is True and obj.get("parentFolderId") == drafts.get("id"):
            state = self.db.execute("SELECT state FROM delivery WHERE key=?", (key,)).fetchone()[0]
            return {"status": "unknown"} if state != "drafted" else {"status": "drafted", "draft_id": draft_id}
        if obj.get("isDraft") is False and obj.get("parentFolderId") == sent.get("id"):
            self.db.execute("UPDATE delivery SET state='sent' WHERE key=?", (key,))
            return {"status": "sent", "message_id": draft_id}
        return {"status": "unknown"}

    def _draft(self, key, meta, body):
        # Fail safely across ambiguous response/crash; Graph does not deduplicate createReply.
        inserted = self.db.execute("INSERT OR IGNORE INTO delivery VALUES(?,'creating',NULL)", (key,)).rowcount
        if not inserted:
            state, draft_id = self.db.execute("SELECT state,id FROM delivery WHERE key=?", (key,)).fetchone()
            if draft_id:
                return self._status(key, draft_id, meta)
            return {"status": "unknown"}
        result = self.graph.call("POST", "me/messages/" + quote(meta["message"], safe="") + "/createReply",
                                 {"message": {"body": {"contentType": "Text", "content": body},
                                              "toRecipients": [{"emailAddress": {"address": meta["origin"]}}],
                                              "ccRecipients": [], "bccRecipients": []}})
        if result.get("isDraft") is not True:
            raise ValueError("Outlook did not confirm an in-thread draft.")
        draft_id = self._verify_reply(result, meta)
        self.db.execute("UPDATE delivery SET state='drafted',id=? WHERE key=?", (draft_id, key))
        return {"status": "drafted", "draft_id": draft_id}

    def delivery(self, item_id):
        self.bind()
        _, _, _, _, meta = self._item(item_id)
        row = self.db.execute("SELECT state,id FROM delivery WHERE key=?", (item_id,)).fetchone()
        if not row:
            return {"status": "not_drafted"}
        state, draft_id = row
        if not draft_id:
            return {"status": "unknown"}
        return self._status(item_id, draft_id, meta)


def status(workspace):
    return run("connection_status", workspace)


def _token(local_helper=None):
    # Static short-lived token is useful in a controlled test; deploy a local rotating broker for scheduled runs.
    helper = local_helper or os.environ.get("COPY_REVIEW_OUTLOOK_TOKEN_HELPER")
    if helper:
        path = Path(helper)
        if (not path.is_absolute() or not path.is_file() or path.is_symlink()
                or (os.name == "nt" and path.suffix.lower() != ".exe")):
            raise ValueError("Configure a trusted local Outlook credential helper.")
        try:
            proc = subprocess.run([str(path)], capture_output=True, timeout=10, check=True, text=True)
            return proc.stdout.strip()
        except (subprocess.SubprocessError, OSError):
            raise ValueError("The Outlook credential helper could not provide a Microsoft Graph token.") from None
    return os.environ.get("COPY_REVIEW_OUTLOOK_ACCESS_TOKEN", "").strip()


def run(action, workspace, **kw):
    # Credentials are local deployment inputs, never tool arguments or House Style values.
    from .outlook_settings import load_connection

    root = local_data_dir()
    # A host test harness can supply a complete environment binding. Never mix the two identities.
    override = os.environ.get("COPY_REVIEW_OUTLOOK_WORKSPACE")
    local = {} if override else load_connection(root)
    configured = override or local.get("workspace")
    if not configured or not workspace or Path(configured).resolve() != Path(workspace).resolve():
        return {"status": "not_configured", "error": "This review folder has no configured Outlook connection."}
    token = _token(local.get("token_helper"))
    if not re.fullmatch(r"[A-Za-z0-9._~+/-]{10,16000}={0,2}", token):
        return {"status": "not_configured", "error": "Connect the dedicated Outlook mailbox on this host."}
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    ledger = root / "outlook-v1.sqlite"
    if ledger.is_symlink():
        raise ValueError("The Outlook receipt ledger may not be a symlink.")
    fd = os.open(ledger, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    db = sqlite3.connect(ledger, isolation_level=None, timeout=5)
    try:
        account = Outlook(Graph(token), db,
                          local.get("mailbox_id") or os.environ.get("COPY_REVIEW_OUTLOOK_MAILBOX_ID"),
                          local.get("mailbox_address") or os.environ.get("COPY_REVIEW_OUTLOOK_MAILBOX_ADDRESS"),
                          workspace, local.get("received_after") or os.environ.get("COPY_REVIEW_OUTLOOK_RECEIVED_AFTER"))
        if action == "connection_status":
            account.bind()
            return {"status": "ok", "mailbox": account.smtp}
        return getattr(account, action)(**kw)
    finally:
        db.close()
