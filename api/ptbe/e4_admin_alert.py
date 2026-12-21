"""Independent, test-gated alert ledger used by API and out-of-process probe."""
import hashlib
import json
import os
import sqlite3
import smtplib
from email.message import EmailMessage
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from .smtp_settings_candidate import (_address, SettingsRejected, AcceptanceUnknown,
                                      Smtp163Transport, SmtpSettingsService)


def stamp():
    return datetime.now(timezone.utc).isoformat()


class AlertRejected(ValueError):
    pass


class SmtpAlertTransport:
    """Explicit adapter reusing E3 TLS/auth and refusal classification; never default."""
    def send_alert(self, smtp_identity, recipient, phase, service, event_id):
        sender, credential_file, allowlist_file = smtp_identity
        SmtpSettingsService._recipient(None, recipient, allowlist_file)
        message = EmailMessage()
        message['From'], message['To'] = sender, recipient
        message['Subject'] = 'PT2.0 系统故障告警' if phase == 'failure' else 'PT2.0 系统恢复通知'
        message.set_content(f'服务：{service}\n事件：{event_id}\n状态：{phase}\n')
        smtp = Smtp163Transport._open(sender, credential_file)
        try:
            try:
                refused = smtp.send_message(message, from_addr=sender, to_addrs=[recipient])
            except smtplib.SMTPRecipientsRefused:
                raise AlertRejected('smtp_rejected') from None
            except smtplib.SMTPDataError as exc:
                if 500 <= exc.smtp_code < 600:
                    raise AlertRejected('smtp_rejected') from None
                raise AcceptanceUnknown('smtp_unconfirmed') from None
            except (OSError, smtplib.SMTPException):
                raise AcceptanceUnknown('smtp_unconfirmed') from None
            if refused: raise AlertRejected('smtp_rejected')
        finally:
            Smtp163Transport._close(smtp)


class CurrentSmtpSnapshot:
    """Read the current E3 setting at dispatch; reference paths stay server-side."""
    def __init__(self, database, references):
        self.database, self.references = database, references

    def __call__(self):
        with self.database.connection() as conn:
            row = conn.execute("SELECT revision,enabled,profile,sender,credential_ref_id,"
                               "allowlist_ref_id,authorization_ref_id,verified_revision "
                               "FROM r29_smtp_settings WHERE id=1").fetchone()
        if (not row or not row['enabled'] or row['profile'] != '163' or
                row['verified_revision'] != row['revision']):
            return None
        return SmtpSettingsService(self.database, references=self.references)._configured(row)


class AlertService:
    def __init__(self, path, *, authority, transport, smtp_snapshot):
        self.path = Path(path)
        self.authority = authority
        self.transport = transport
        self.smtp_snapshot = smtp_snapshot
        if not self.path.is_file():
            raise AlertRejected('ledger_missing')

    @classmethod
    def install(cls, path):
        path = Path(path)
        if path.exists():
            raise AlertRejected('ledger_exists')
        path.parent.mkdir(parents=True, exist_ok=True)
        old_umask=os.umask(0o077)
        try: conn=sqlite3.connect(path)
        finally: os.umask(old_umask)
        with conn as c:
            c.executescript('''CREATE TABLE settings(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,enabled INTEGER NOT NULL,recipient TEXT NOT NULL);
CREATE TABLE events(id TEXT PRIMARY KEY,service TEXT NOT NULL,opened_at TEXT NOT NULL,last_seen_at TEXT NOT NULL,recovered_at TEXT,ack_by TEXT,ack_at TEXT,failure_delivery TEXT NOT NULL,recovery_delivery TEXT NOT NULL);
CREATE UNIQUE INDEX one_open_event ON events(service) WHERE recovered_at IS NULL;
CREATE TABLE actions(actor TEXT NOT NULL,key TEXT NOT NULL,digest TEXT NOT NULL,response TEXT NOT NULL,PRIMARY KEY(actor,key));
CREATE TABLE audit(id TEXT PRIMARY KEY,actor TEXT NOT NULL,action TEXT NOT NULL,target TEXT NOT NULL,at TEXT NOT NULL);
INSERT INTO settings VALUES(1,0,0,'');''')
        path.chmod(0o600)

    def _db(self):
        if not self.path.is_file():
            raise AlertRejected('ledger_missing')
        if self.path.stat().st_mode & 0o077:
            raise AlertRejected('ledger_unsafe')
        c = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        c.row_factory = sqlite3.Row
        return c

    def _admin(self, actor):
        if not self.authority(actor):
            raise AlertRejected('forbidden')

    def settings(self, actor):
        self._admin(actor)
        with self._db() as c:
            return dict(c.execute('SELECT revision,enabled,recipient FROM settings WHERE id=1').fetchone())

    def save(self, actor, revision, recipient, enabled, key):
        self._admin(actor)
        if not key or len(key)>200 or len(recipient)>254:
            raise AlertRejected('invalid')
        try: recipient=_address(recipient)
        except SettingsRejected as exc: raise AlertRejected('invalid') from exc
        digest=hashlib.sha256(json.dumps([revision,recipient,enabled]).encode()).hexdigest()
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            prior=c.execute('SELECT digest,response FROM actions WHERE actor=? AND key=?',(actor,key)).fetchone()
            if prior:
                if prior['digest']!=digest: raise AlertRejected('conflict')
                return json.loads(prior['response'])
            row=c.execute('SELECT revision FROM settings WHERE id=1').fetchone()
            if row['revision']!=revision: raise AlertRejected('conflict')
            result={'revision':revision+1,'enabled':bool(enabled),'recipient':recipient}
            c.execute('UPDATE settings SET revision=?,enabled=?,recipient=? WHERE id=1',(revision+1,int(enabled),recipient))
            c.execute('INSERT INTO actions VALUES(?,?,?,?)',(actor,key,digest,json.dumps(result)))
            c.execute('INSERT INTO audit VALUES(?,?,?,?,?)',(str(uuid4()),actor,'settings.save','settings',stamp()))
            c.commit()
            return result

    def observe(self, service, healthy):
        if not service or len(service)>80: raise AlertRejected('invalid')
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT id FROM events WHERE service=? AND recovered_at IS NULL',(service,)).fetchone()
            now=stamp()
            if healthy:
                if row:
                    c.execute("UPDATE events SET recovered_at=?,recovery_delivery='pending' WHERE id=?",(now,row['id']))
                    c.execute('INSERT INTO audit VALUES(?,?,?,?,?)',(str(uuid4()),'probe','incident.recovered',row['id'],now))
            elif row:
                c.execute('UPDATE events SET last_seen_at=? WHERE id=?',(now,row['id']))
            else:
                event=str(uuid4())
                c.execute("INSERT INTO events VALUES(?,?,?, ?,NULL,NULL,NULL,'pending','not_due')",(event,service,now,now))
                c.execute('INSERT INTO audit VALUES(?,?,?,?,?)',(str(uuid4()),'probe','incident.opened',event,now))
            c.commit()

    def dispatch(self):
        """Claim before transport; an interrupted claim is unknown, never auto-retried."""
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute("SELECT e.id,e.service,e.opened_at,e.recovered_at,s.enabled,s.recipient FROM events e CROSS JOIN settings s WHERE s.id=1 AND (e.failure_delivery='pending' OR e.recovery_delivery='pending') ORDER BY e.opened_at LIMIT 1").fetchone()
            if not row: return None
            phase='failure' if c.execute("SELECT failure_delivery FROM events WHERE id=?",(row['id'],)).fetchone()[0]=='pending' else 'recovery'
            column=phase+'_delivery'
            c.execute('UPDATE events SET '+column+"='sending' WHERE id=?",(row['id'],))
            c.commit()
        status='rejected'
        if row['enabled'] and row['recipient']:
            try:
                sender=self.smtp_snapshot()
                if sender is None: raise AlertRejected('sender_unavailable')
                self.transport.send_alert(sender,row['recipient'],phase,row['service'],row['id'])
                status='accepted'
            except (AlertRejected, SettingsRejected):
                status='rejected'
            except Exception:
                status='unknown'
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('UPDATE events SET '+column+'=? WHERE id=? AND '+column+"='sending'",(status,row['id']))
            c.execute('INSERT INTO audit VALUES(?,?,?,?,?)',(str(uuid4()),'worker','delivery.'+status,row['id'],stamp()))
            c.commit()
        return {'event_id':row['id'],'phase':phase,'delivery':status}

    def reconcile_inflight(self):
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            for column in ('failure_delivery','recovery_delivery'):
                c.execute("UPDATE events SET "+column+"='unknown' WHERE "+column+"='sending'")
            c.commit()

    def acknowledge(self, actor, event_id):
        self._admin(actor)
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT ack_at FROM events WHERE id=?',(event_id,)).fetchone()
            if not row: raise AlertRejected('hidden')
            if not row['ack_at']:
                c.execute('UPDATE events SET ack_by=?,ack_at=? WHERE id=?',(actor,stamp(),event_id))
                c.execute('INSERT INTO audit VALUES(?,?,?,?,?)',(str(uuid4()),actor,'incident.ack',event_id,stamp()))
            c.commit()
            return self.detail(actor,event_id)

    def detail(self,actor,event_id):
        self._admin(actor)
        with self._db() as c:
            row=c.execute('SELECT * FROM events WHERE id=?',(event_id,)).fetchone()
            if not row: raise AlertRejected('hidden')
            return dict(row)

    def list_events(self,actor):
        self._admin(actor)
        with self._db() as c:
            return [dict(r) for r in c.execute('SELECT * FROM events ORDER BY opened_at DESC LIMIT 100')]
