"""Test worker sends synthetic E4 messages to a separate private SMTP receiver."""
import os
import smtplib
import time
from email.message import EmailMessage

from api.e4_alert_worker import probe_once
from ptbe.e4_admin_alert import AlertService


class SinkTransport:
    def send_alert(self, sender, recipient, phase, service, event_id):
        message = EmailMessage()
        message["From"] = sender
        message["To"] = recipient
        message["Subject"] = "Synthetic E4 alert"
        message["X-Event-Id"] = event_id
        message["X-Alert-Phase"] = phase
        message.set_content(f"{phase}: {service}")
        with smtplib.SMTP("sink", 2525, timeout=3) as smtp:
            smtp.send_message(message)


def main():
    if (os.environ.get("APP_ENV") != "test" or
            os.environ.get("PTBE_E4_SINK_HOST") != "sink" or
            not os.environ.get("PT2_PROJECT_NAME", "").startswith("pt2_r29_i1_alerteng_")):
        raise SystemExit("isolated sink worker only")
    alerts = AlertService(os.environ["PTBE_E4_ALERT_LEDGER"], authority=lambda actor: False,
                          transport=SinkTransport(),
                          smtp_snapshot=lambda: "synthetic-sender@example.invalid")
    alerts.reconcile_inflight()
    while True:
        probe_once(alerts, "http://api:8000/api/v1/readiness", "api")
        time.sleep(5)


if __name__ == "__main__":
    main()
