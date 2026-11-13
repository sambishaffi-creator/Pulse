"""
Outbound email service.

Two providers are supported, selected via the EMAIL_PROVIDER config value:

  "brevo_api" (RECOMMENDED) - uses Brevo's (formerly Sendinblue) HTTPS
      transactional email API (https://api.brevo.com/v3/smtp/email). This
      is the fix for the "password reset email not sending" problem on
      most cloud hosts: many hosting providers (Render, Railway, Fly.io,
      university/shared hosting, etc.) block or heavily throttle outbound
      SMTP ports (25/587), which is what silently breaks plain smtplib
      email in production even when the code and credentials are correct.
      Brevo's API runs over ordinary HTTPS (port 443), which is virtually
      never blocked, and their free tier (300 emails/day) is enough for a
      pilot or a single-university deployment. Sign up at brevo.com, create
      an API key under SMTP & API > API Keys, and set BREVO_API_KEY.

  "smtp" (fallback/legacy) - the original plain smtplib path. Still useful
      if you'd rather point MAIL_SERVER at Brevo's own SMTP relay
      (smtp-relay.brevo.com:587, using your Brevo login email as
      MAIL_USERNAME and a generated SMTP key as MAIL_PASSWORD) or any other
      SMTP provider/university mail server.

If no provider is configured, sending fails closed. Password-reset secrets are
never returned by this service or logged.
"""
import smtplib
import ssl
import requests
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from flask import current_app


def _provider() -> str:
    return (current_app.config.get("EMAIL_PROVIDER") or "smtp").lower()


def is_configured() -> bool:
    if _provider() == "brevo_api":
        return bool(current_app.config.get("BREVO_API_KEY"))
    return bool(current_app.config.get("MAIL_USERNAME")) and bool(current_app.config.get("MAIL_PASSWORD"))


def send_email(to_address: str, subject: str, html_body: str, text_body: str = None) -> bool:
    if not is_configured():
        current_app.logger.info(
            "[mail_service] Email not configured (provider=%s) - skipping send to %s ('%s').",
            _provider(), to_address, subject,
        )
        return False

    if _provider() == "brevo_api":
        return _send_via_brevo_api(to_address, subject, html_body, text_body)
    return _send_via_smtp(to_address, subject, html_body, text_body)


def _send_via_brevo_api(to_address: str, subject: str, html_body: str, text_body: str) -> bool:
    payload = {
        "sender": {
            "name": current_app.config.get("BREVO_SENDER_NAME", "StudyPulse Study Planner"),
            "email": current_app.config["BREVO_SENDER_EMAIL"],
        },
        "to": [{"email": to_address}],
        "subject": subject,
        "htmlContent": html_body,
    }
    if text_body:
        payload["textContent"] = text_body

    try:
        resp = requests.post(
            "https://api.brevo.com/v3/smtp/email",
            json=payload,
            headers={
                "api-key": current_app.config["BREVO_API_KEY"],
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=10,
        )
        if resp.status_code in (200, 201):
            return True
        current_app.logger.warning(
            "[mail_service] Brevo API rejected the email to %s: %s %s",
            to_address, resp.status_code, resp.text[:300],
        )
        return False
    except Exception as exc:  # noqa: BLE001 - never let an email failure crash a request
        current_app.logger.warning("[mail_service] Brevo API request failed for %s: %s", to_address, exc)
        return False


def _send_via_smtp(to_address: str, subject: str, html_body: str, text_body: str) -> bool:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = current_app.config["MAIL_DEFAULT_SENDER"]
    msg["To"] = to_address

    if text_body:
        msg.attach(MIMEText(text_body, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP(current_app.config["MAIL_SERVER"], current_app.config["MAIL_PORT"], timeout=10) as server:
            if current_app.config.get("MAIL_USE_TLS", True):
                server.starttls(context=context)
            server.login(current_app.config["MAIL_USERNAME"], current_app.config["MAIL_PASSWORD"])
            server.sendmail(current_app.config["MAIL_USERNAME"], [to_address], msg.as_string())
        return True
    except Exception as exc:  # noqa: BLE001
        current_app.logger.warning(
            "[mail_service] SMTP send failed for %s (this is the usual symptom of a cloud host "
            "blocking outbound SMTP ports - consider switching EMAIL_PROVIDER to brevo_api): %s",
            to_address, exc,
        )
        return False


def send_password_reset_email(to_address: str, name: str, reset_token: str) -> bool:
    reset_link = f"{current_app.config['FRONTEND_URL']}/reset-password?token={reset_token}"
    html = f"""
    <div style="font-family: Arial, sans-serif; color:#1A2947;">
      <h2 style="color:#1A2947;">StudyPulse Adaptive Study Planner</h2>
      <p>Hi {name},</p>
      <p>We received a request to reset your password. Click the button below to
      choose a new one. This link expires in 30 minutes.</p>
      <p style="margin: 24px 0;">
        <a href="{reset_link}" style="background:#F5A623;color:#1A2947;padding:12px 20px;
        text-decoration:none;border-radius:6px;font-weight:bold;">Reset Password</a>
      </p>
      <p>If you did not request this, you can safely ignore this email.</p>
      <p style="color:#64748B;font-size:12px;">StudyPulse Adaptive Study Planner and Revision Assessment System</p>
    </div>
    """
    text = f"Reset your password using this link (expires in 30 minutes): {reset_link}"
    return send_email(to_address, "Reset your Study Planner password", html, text)


def send_admin_appointment_email(to_address: str, name: str) -> bool:
    html = f"""
    <div style="font-family: Arial, sans-serif; color:#1A2947;">
      <h2 style="color:#1A2947;">StudyPulse Adaptive Study Planner</h2>
      <p>Hi {name},</p>
      <p>You have been appointed as an <strong>Administrator</strong> of the StudyPulse
      Adaptive Study Planner and Revision Assessment System by the Super
      Administrator. You can now sign in to access the Administration
      Dashboard.</p>
    </div>
    """
    return send_email(to_address, "You have been appointed as an Administrator", html)
