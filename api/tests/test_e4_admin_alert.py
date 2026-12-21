"""Independent alert worker + guarded API against disposable SQLite and capture sink."""
import os
import tempfile
import threading
import unittest
from datetime import datetime,timedelta,timezone
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from ptbe.app import create_app
from ptbe.db import Database
from ptbe.e4_admin_alert import AlertService
from api.e4_alert_worker import CaptureTransport,probe_once

class Healthy(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200);self.end_headers()
    def log_message(self,*args): pass

class AlertTest(unittest.TestCase):
    def test_missing_configuration_and_unknown_delivery_are_not_auto_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'alerts.db'
            AlertService.install(path)
            class UnknownTransport:
                def __init__(self): self.calls=0
                def send_alert(self,*args): self.calls+=1;raise TimeoutError('synthetic timeout')
            transport=UnknownTransport()
            service=AlertService(path,authority=lambda actor:actor=='admin',transport=transport,
                                 smtp_snapshot=lambda:'synthetic-sender@example.invalid')
            service.observe('api',False)
            self.assertEqual(service.dispatch()['delivery'],'rejected')
            self.assertIsNone(service.dispatch())
            service.observe('api',True)
            service.dispatch()
            service.save('admin',0,'admin@example.invalid',True,'save')
            service.observe('api',False)
            self.assertEqual(service.dispatch()['delivery'],'unknown')
            self.assertIsNone(service.dispatch())
            self.assertEqual(transport.calls,1)

    def test_settings_outage_recovery_and_ack(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);db=Database(str(root/'business.db'))
            expiry=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
            for actor in ('admin','other'):
                db.add_actor(actor,'synthetic-'+actor)
                with db.transaction() as c:
                    c.execute('INSERT INTO accounts(actor_id,email,password_hash,created_at,email_verified_at) VALUES(?,?,?,?,?)',(actor,actor+'@example.invalid','unused',expiry,expiry))
                db.add_session(actor,'cookie-'+actor,'csrf-'+actor,expiry)
            AlertService.install(root/'alerts.db')
            capture=root/'captured.ndjson'
            service=AlertService(root/'alerts.db',authority=lambda actor:actor=='admin',
                                 transport=CaptureTransport(capture),smtp_snapshot=lambda:'synthetic-sender@example.invalid')
            with patch.dict(os.environ,{'APP_ENV':'test','PTBE_E4_ADMIN_ALERT':'1','PTBE_DATABASE':str(root/'business.db')}):
                app=create_app(str(root/'business.db'),alert_factory=lambda database:service)
                with TestClient(app,base_url='https://testserver') as client:
                    def call(actor,method,path,payload=None,csrf=True):
                        headers={'Origin':'https://testserver','Sec-Fetch-Site':'same-origin'}
                        if csrf:headers['X-CSRF-Token']='csrf-'+actor
                        if method=='PUT':headers['Idempotency-Key']='save-1'
                        return client.request(method,path,headers=headers,cookies={'pt_session':'cookie-'+actor,'pt_csrf':'csrf-'+actor},json=payload)
                    base='/api/v1/ops/admin-alerts'
                    self.assertEqual(call('other','GET',base+'/settings').status_code,403)
                    self.assertEqual(call('admin','PUT',base+'/settings',{'expected_revision':0,'recipient':'admin@example.invalid','enabled':True},False).status_code,403)
                    result=call('admin','PUT',base+'/settings',{'expected_revision':0,'recipient':'admin@example.invalid','enabled':True})
                    self.assertEqual(result.status_code,200)
                    self.assertEqual(call('admin','PUT',base+'/settings',{'expected_revision':0,'recipient':'admin@example.invalid','enabled':True}).json(),result.json())
                    self.assertEqual(probe_once(service,'http://127.0.0.1:1/api/v1/readiness','api')['delivery'],'accepted')
                    self.assertIsNone(probe_once(service,'http://127.0.0.1:1/api/v1/readiness','api'))
                    server=HTTPServer(('127.0.0.1',0),Healthy)
                    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                    try:
                        self.assertEqual(probe_once(service,f'http://127.0.0.1:{server.server_port}/ready','api')['phase'],'recovery')
                    finally:server.shutdown();server.server_close();thread.join()
                    rows=call('admin','GET',base+'/events').json()['items']
                    self.assertEqual(len(rows),1)
                    self.assertIsNotNone(rows[0]['recovered_at'])
                    self.assertEqual(rows[0]['failure_delivery'],rows[0]['recovery_delivery'])
                    self.assertEqual(rows[0]['failure_delivery'],'accepted')
                    ack=call('admin','POST',base+'/events/'+rows[0]['id']+'/ack')
                    self.assertEqual(ack.status_code,200)
                    self.assertIsNotNone(ack.json()['ack_at'])
                    self.assertEqual(call('other','GET',base+'/events').status_code,403)
                    self.assertEqual(len(capture.read_text().splitlines()),2)
                    with service._db() as c:
                        self.assertEqual(c.execute("SELECT count(*) FROM audit WHERE action='incident.ack'").fetchone()[0],1)

if __name__=='__main__':unittest.main()
