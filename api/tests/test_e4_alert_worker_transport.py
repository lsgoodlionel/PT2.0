"""The normal worker SMTP mode selects current E3 refs, with fake SMTP only."""
import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ptbe.db import Database
from ptbe.e4_admin_alert import AlertService
from ptbe.smtp_settings_candidate import install_candidate_schema, Smtp163Transport
from api.e4_alert_worker import build_service

class FakeSmtp:
    def __init__(self): self.sent=[]
    def send_message(self,message,*,from_addr,to_addrs):
        self.sent.append((message['Subject'],from_addr,tuple(to_addrs)))
        return {}

class WorkerTransportTest(unittest.TestCase):
    def test_explicit_smtp_mode_uses_current_settings_and_allowlist_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            db=Database(str(root/'business.db'))
            install_candidate_schema(db)
            for name,content in [('credential','synthetic-only'),('allowlist','["admin@example.invalid"]'),('authorization','synthetic-only')]:
                path=root/name
                path.write_text(content)
                path.chmod(0o600)
            with db.transaction() as c:
                c.execute("UPDATE r29_smtp_settings SET revision=1,enabled=1,profile='163',"
                          "sender='synthetic@163.com',credential_ref_id='credential',"
                          "allowlist_ref_id='allowlist',authorization_ref_id='authorization',"
                          "verified_revision=1,verification_state='verified' WHERE id=1")
            catalog=root/'catalog.json'
            catalog.write_text(json.dumps({kind:{alias:str(root/alias)} for alias,kind in
                [('credential','credentials'),('allowlist','allowlists'),('authorization','authorizations')]}))
            catalog.chmod(0o600)
            AlertService.install(root/'alerts.db')
            args=argparse.Namespace(transport='smtp',capture=None,database=str(root/'business.db'),
                                    catalog=str(catalog),store=str(root/'alerts.db'))
            smtp=FakeSmtp()
            with patch.dict(os.environ,{'PTBE_E4_SMTP_ENABLE':'1'}), \
                 patch.object(Smtp163Transport,'_open',return_value=smtp), \
                 patch.object(Smtp163Transport,'_close',return_value=None):
                alerts=build_service(args)
                # The worker cannot grant admin rights; an API-scoped authority sets recipient.
                manager=AlertService(root/'alerts.db',authority=lambda actor:actor=='admin',
                                     transport=alerts.transport,smtp_snapshot=alerts.smtp_snapshot)
                manager.save('admin',0,'admin@example.invalid',True,'save')
                alerts.observe('api',False)
                self.assertEqual(alerts.dispatch()['delivery'],'accepted')
                alerts.observe('api',True)
                self.assertEqual(alerts.dispatch()['phase'],'recovery')
                self.assertEqual(len(smtp.sent),2)
                self.assertEqual(smtp.sent[0][2],('admin@example.invalid',))
                # Current E3 revision invalidation refuses a later event before SMTP.
                with db.transaction() as c:
                    c.execute('UPDATE r29_smtp_settings SET revision=2 WHERE id=1')
                alerts.observe('api',False)
                self.assertEqual(alerts.dispatch()['delivery'],'rejected')
                self.assertEqual(len(smtp.sent),2)
            with patch.dict(os.environ,{'PTBE_E4_SMTP_ENABLE':'0'}):
                with self.assertRaises(SystemExit):build_service(args)

if __name__=='__main__':unittest.main()
