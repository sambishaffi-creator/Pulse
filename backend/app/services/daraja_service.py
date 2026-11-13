"""
Safaricom Daraja API client - Lipa na M-Pesa Online ("STK Push").

Flow implemented here:
    1. get_access_token()      - OAuth2 client-credentials grant.
    2. initiate_stk_push(...)  - triggers the M-Pesa prompt on the
                                  student's phone.
    3. query_transaction_status(...) - a fallback check for a payment left
                                  "pending" for too long (in case a
                                  callback was ever lost in transit).

The actual result of an STK push arrives ASYNCHRONOUSLY via Safaricom
calling DARAJA_CALLBACK_URL (see app/routes/payments.py's /callback
route) - initiate_stk_push() returning success only means the prompt was
successfully sent to the phone, NOT that the student has paid yet.

Getting a real Paybill/Till number and completing Safaricom's "Go-Live"
process is a separate, manual business step - see the accompanying report
for the concrete steps and links. This client works against the sandbox
environment out of the box for development/testing (Safaricom publishes a
shared sandbox shortcode + test credentials on the Daraja portal).
"""
import base64
import logging
from datetime import datetime
import requests
from flask import current_app

logger = logging.getLogger(__name__)


def _base_url() -> str:
    if current_app.config.get("DARAJA_ENV") == "production":
        return "https://api.safaricom.co.ke"
    return "https://sandbox.safaricom.co.ke"


class DarajaError(Exception):
    pass


def get_access_token() -> str:
    consumer_key = current_app.config["DARAJA_CONSUMER_KEY"]
    consumer_secret = current_app.config["DARAJA_CONSUMER_SECRET"]
    if not consumer_key or not consumer_secret:
        raise DarajaError("Daraja is not configured (DARAJA_CONSUMER_KEY/DARAJA_CONSUMER_SECRET missing).")

    credentials = base64.b64encode(f"{consumer_key}:{consumer_secret}".encode()).decode()
    resp = requests.get(
        f"{_base_url()}/oauth/v1/generate?grant_type=client_credentials",
        headers={"Authorization": f"Basic {credentials}"},
        timeout=15,
    )
    if resp.status_code != 200:
        raise DarajaError(f"Daraja OAuth failed: {resp.status_code} {resp.text[:200]}")
    return resp.json()["access_token"]


def callback_url():
    """The address Safaricom will call with the payment result.

    The route is /api/payments/callback/<secret>, so the URL given to Safaricom must end in the
    secret. DARAJA_CALLBACK_URL may be given with or without it; it is added when missing, so a
    forgotten secret cannot silently make every payment callback miss its route.
    """
    base = str(current_app.config["DARAJA_CALLBACK_URL"]).rstrip("/")
    secret = str(current_app.config.get("DARAJA_CALLBACK_SECRET") or "")
    if not secret or base.endswith("/" + secret):
        return base
    return f"{base}/{secret}"


def _password_and_timestamp():
    from app.utils.time_utils import local_now
    timestamp = local_now().strftime("%Y%m%d%H%M%S")
    shortcode = current_app.config["DARAJA_SHORTCODE"]
    passkey = current_app.config["DARAJA_PASSKEY"]
    raw = f"{shortcode}{passkey}{timestamp}"
    password = base64.b64encode(raw.encode()).decode()
    return password, timestamp


def _normalize_phone(phone: str) -> str:
    """Daraja expects 2547XXXXXXXX / 2541XXXXXXXX format (no leading 0 or +)."""
    phone = phone.strip().replace(" ", "").replace("+", "")
    if phone.startswith("0"):
        phone = "254" + phone[1:]
    elif phone.startswith("7") or phone.startswith("1"):
        phone = "254" + phone
    return phone


def initiate_stk_push(phone_number: str, amount: int, account_reference: str, transaction_desc: str) -> dict:
    """Returns the raw Daraja response (contains MerchantRequestID and
    CheckoutRequestID, both of which the caller should store against the
    Payment row to match up the later asynchronous callback)."""
    token = get_access_token()
    password, timestamp = _password_and_timestamp()
    shortcode = current_app.config["DARAJA_SHORTCODE"]
    normalized_phone = _normalize_phone(phone_number)

    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": int(amount),
        "PartyA": normalized_phone,
        "PartyB": shortcode,
        "PhoneNumber": normalized_phone,
        "CallBackURL": callback_url(),
        "AccountReference": account_reference[:20],
        "TransactionDesc": transaction_desc[:20],
    }

    resp = requests.post(
        f"{_base_url()}/mpesa/stkpush/v1/processrequest",
        json=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout=15,
    )
    data = resp.json()
    if resp.status_code != 200 or data.get("ResponseCode") not in ("0", 0):
        raise DarajaError(data.get("errorMessage") or data.get("ResponseDescription") or "STK push failed.")
    return data


def query_transaction_status(checkout_request_id: str, timeout: int = 15) -> dict:
    """Fallback reconciliation: ask Safaricom directly for the status of a
    push that's been left 'pending' for a while, in case the async
    callback was ever lost (network blip, server restart mid-request,
    etc). Should be called by a periodic job for any Payment still
    'pending' after a few minutes."""
    token = get_access_token()
    password, timestamp = _password_and_timestamp()
    shortcode = current_app.config["DARAJA_SHORTCODE"]

    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": timestamp,
        "CheckoutRequestID": checkout_request_id,
    }
    resp = requests.post(
        f"{_base_url()}/mpesa/stkpushquery/v1/query",
        json=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout=timeout,
    )
    return resp.json()
