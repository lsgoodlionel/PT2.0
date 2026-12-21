"""Out-of-process probe; test transport captures simulated mail without network send."""
import argparse
import json
import os
import time
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlsplit
from stat import S_IMODE

from ptbe.e4_admin_alert import AlertService, CurrentSmtpSnapshot, SmtpAlertTransport
from ptbe.smtp_settings_candidate import ReferenceCatalog
from ptbe.db import Database


class CaptureTransport:
    def __init__(self,path): self.path=Path(path)
    def send_alert(self,sender,recipient,phase,service,event_id):
        payload=json.dumps({'sender':sender,'recipient':recipient,'phase':phase,
                            'service':service,'event_id':event_id},ensure_ascii=False)+'\n'
        fd=os.open(self.path,os.O_CREAT|os.O_APPEND|os.O_WRONLY,0o600)
        try:
            os.write(fd,payload.encode())
            os.fsync(fd)
        finally: os.close(fd)


def probe_once(alerts,url,service):
    try:
        with urlopen(url,timeout=2) as response:
            healthy=response.status==200
    except Exception:
        healthy=False
    alerts.observe(service,healthy)
    return alerts.dispatch()


def build_service(args):
    if args.transport == 'capture':
        if not args.capture or args.database or args.catalog:
            raise SystemExit('capture requires only a private capture path')
        transport=CaptureTransport(args.capture)
        snapshot=lambda:'synthetic-sender@example.invalid'
    else:
        if (args.capture or not args.database or not args.catalog or
                os.environ.get('PTBE_E4_SMTP_ENABLE') != '1'):
            raise SystemExit('SMTP worker requires explicit controlled configuration')
        catalog_path=Path(args.catalog)
        if (not catalog_path.is_file() or S_IMODE(catalog_path.stat().st_mode)&0o077):
            raise SystemExit('private SMTP reference catalog unavailable')
        catalog=json.loads(catalog_path.read_text())
        if set(catalog) != {'credentials','allowlists','authorizations'}:
            raise SystemExit('SMTP reference catalog invalid')
        references=ReferenceCatalog(**catalog)
        database=Database(args.database,mode='runtime')
        snapshot=CurrentSmtpSnapshot(database,references)
        transport=SmtpAlertTransport()
    return AlertService(args.store,authority=lambda actor:False,
                        transport=transport,smtp_snapshot=snapshot)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--store',required=True)
    p.add_argument('--url',required=True)
    p.add_argument('--service',required=True)
    p.add_argument('--transport',choices=('capture','smtp'),required=True)
    p.add_argument('--capture')
    p.add_argument('--database')
    p.add_argument('--catalog')
    p.add_argument('--once',action='store_true')
    args=p.parse_args()
    if os.environ.get('APP_ENV') not in ('test','development'):
        raise SystemExit('isolated worker only')
    parsed=urlsplit(args.url)
    allowed=os.environ.get('PTBE_E4_PROBE_HOST','127.0.0.1')
    if parsed.scheme!='http' or parsed.hostname!=allowed or not parsed.port or parsed.username or parsed.password:
        raise SystemExit('probe URL must match isolated configured host')
    alerts=build_service(args)
    alerts.reconcile_inflight()
    while True:
        probe_once(alerts,args.url,args.service)
        if args.once: return
        time.sleep(5)


if __name__=='__main__': main()
