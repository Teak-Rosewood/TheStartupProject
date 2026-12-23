"""GST e-invoicing: report B2B and export invoices to an Invoice Registration Portal (IRP) and
store the IRN, acknowledgement and signed QR it returns.

The request follows the NIC e-invoice schema (version 1.1) that GST Suvidha Providers (GSPs) pass
on to the IRP. It is tested against ``FakeEInvoiceProvider`` only: ``HttpGspProvider`` has never
been run against a real GSP, and each GSP differs in addresses, sign-in headers and envelope, so
check it against your provider's sandbox before you rely on it. Whether e-invoicing applies to you
(a turnover threshold, with exempt sectors) is for your chartered accountant.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

import httpx

from .gst import EXPORT, IST, financial_year, state_of_gstin

CANCEL_WINDOW = timedelta(hours=24)
# The IRP's cancel reason codes.
DUPLICATE, DATA_ENTRY_MISTAKE, ORDER_CANCELLED, OTHER = "1", "2", "3", "4"


class EInvoiceError(Exception):
    """Base class. The message is safe to show to staff."""


class EInvoiceRejected(EInvoiceError):
    """The portal refused the document. Sending it again unchanged will not help."""


class EInvoiceUnavailable(EInvoiceError):
    """The provider could not be reached or signed in to. Worth trying again."""


class EInvoiceIncomplete(EInvoiceError):
    """Something the portal requires is missing here, so nothing was sent."""


@dataclass(frozen=True)
class Registration:
    irn: str
    ack_no: str
    ack_at: datetime
    signed_qr: str


class EInvoiceProvider(Protocol):
    async def register(self, payload: Mapping[str, Any]) -> Registration:
        """Register a document. Registering the same document again returns the same result."""
        ...

    async def cancel(self, irn: str, reason_code: str, remark: str) -> None: ...


def _rupees(paise: int) -> float:
    # The schema wants JSON numbers in rupees. This is the only place money becomes a float, on the
    # way out; two-decimal values of this size survive it exactly.
    return float(Decimal(paise) / 100)


def _date(issued_at: datetime) -> str:
    return issued_at.astimezone(IST).strftime("%d/%m/%Y")


def _address(party: Mapping[str, Any], who: str) -> dict[str, Any]:
    lines = [x.strip() for x in str(party.get("address") or "").splitlines() if x.strip()]
    if not lines:
        raise EInvoiceIncomplete(f"the {who}'s address is missing")
    out = {"Addr1": lines[0][:100]}
    rest = ", ".join(lines[1:])[:100]
    if len(rest) >= 3:
        out["Addr2"] = rest
    return out


def _indian_party(party: Mapping[str, Any], who: str) -> dict[str, Any]:
    city, pin, gstin = party.get("city"), party.get("pincode"), party.get("gstin")
    if not city:
        raise EInvoiceIncomplete(f"the {who}'s city is missing")
    if not (pin and str(pin).isdigit() and len(str(pin)) == 6):
        raise EInvoiceIncomplete(f"the {who}'s six-digit PIN code is missing")
    if not gstin:
        raise EInvoiceIncomplete(f"the {who}'s GSTIN is missing")
    return {
        "Gstin": gstin,
        "LglNm": str(party.get("name") or "")[:100],
        **_address(party, who),
        "Loc": str(city)[:50],
        "Pin": int(pin),
        "Stcd": state_of_gstin(str(gstin)),
    }


def build_payload(
    invoice: Mapping[str, Any],
    *,
    gst_rate: Decimal,
    original: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The IRP request for one invoice or credit note. ``invoice`` and ``original`` hold the
    columns of ``Invoice`` (``issued_at`` as a ``datetime``)."""
    export = invoice["supply_type"] == EXPORT
    if invoice["currency"] != "INR":
        raise EInvoiceIncomplete("e-invoices in a foreign currency are not supported")
    seller = _indian_party(invoice["seller"], "seller")
    if export:
        b = invoice["buyer"]
        supply = "EXPWP" if invoice["igst"] else "EXPWOP"
        # The portal's fixed values for a buyer outside India.
        buyer: dict[str, Any] = {
            "Gstin": "URP",
            "LglNm": str(b.get("name") or "")[:100],
            "Pos": "96",
            **_address(b, "buyer"),
            "Loc": str(b.get("city") or b.get("country") or "")[:50],
            "Pin": 999999,
            "Stcd": "96",
        }
    else:
        supply = "B2B"
        buyer = _indian_party(invoice["buyer"], "buyer")
        buyer["Pos"] = invoice["place_of_supply"]
    credit = invoice["kind"] == "credit_note"
    payload: dict[str, Any] = {
        "Version": "1.1",
        "TranDtls": {"TaxSch": "GST", "SupTyp": supply, "RegRev": "N", "IgstOnIntra": "N"},
        "DocDtls": {
            "Typ": "CRN" if credit else "INV",
            "No": invoice["number"],
            "Dt": _date(invoice["issued_at"]),
        },
        "SellerDtls": seller,
        "BuyerDtls": buyer,
        "ItemList": [
            {
                "SlNo": "1",
                "PrdDesc": str(invoice["description"])[:300],
                "IsServc": "Y",
                "HsnCd": invoice["sac"],
                "UnitPrice": _rupees(invoice["taxable"]),
                "TotAmt": _rupees(invoice["taxable"]),
                "AssAmt": _rupees(invoice["taxable"]),
                "GstRt": float(gst_rate),
                "CgstAmt": _rupees(invoice["cgst"]),
                "SgstAmt": _rupees(invoice["sgst"]),
                "IgstAmt": _rupees(invoice["igst"]),
                "TotItemVal": _rupees(invoice["total"]),
            }
        ],
        "ValDtls": {
            "AssVal": _rupees(invoice["taxable"]),
            "CgstVal": _rupees(invoice["cgst"]),
            "SgstVal": _rupees(invoice["sgst"]),
            "IgstVal": _rupees(invoice["igst"]),
            "TotInvVal": _rupees(invoice["total"]),
        },
    }
    if credit and original is not None:
        payload["RefDtls"] = {
            "PrecDocDtls": [
                {"InvNo": original["number"], "InvDt": _date(original["issued_at"])},
            ]
        }
    return payload


def _portal_time(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)


class HttpGspProvider:
    """A GSP that passes the NIC request and response shapes through over HTTPS.

    ``headers`` carries the provider's sign-in (for example ``client_id``, ``client_secret`` and
    ``gstin``). Paths are relative to ``base_url``.
    """

    def __init__(
        self,
        base_url: str,
        headers: Mapping[str, str],
        *,
        client: httpx.AsyncClient | None = None,
    ):
        url = httpx.URL(base_url)
        local = url.host in ("localhost", "127.0.0.1", "::1")
        if url.scheme != "https" and not (url.scheme == "http" and local):
            raise ValueError("the e-invoice provider must be https, or http on localhost")
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers)
        self.client = client

    async def _call(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        try:
            if self.client is not None:
                r = await self.client.request(
                    method, self.base_url + path, json=body, headers=self.headers, timeout=30
                )
            else:
                async with httpx.AsyncClient() as c:
                    r = await c.request(
                        method, self.base_url + path, json=body, headers=self.headers, timeout=30
                    )
        except httpx.HTTPError as e:
            raise EInvoiceUnavailable(f"the e-invoice provider did not answer: {e}") from e
        if r.status_code in (401, 403, 408, 429) or r.status_code >= 500:
            raise EInvoiceUnavailable(f"the e-invoice provider answered HTTP {r.status_code}")
        try:
            doc = r.json()
        except ValueError as e:
            raise EInvoiceUnavailable("the e-invoice provider did not answer with JSON") from e
        if not isinstance(doc, dict):
            raise EInvoiceUnavailable("the e-invoice provider answered with an unexpected shape")
        return doc

    @staticmethod
    def _data(doc: dict[str, Any]) -> dict[str, Any]:
        data = doc.get("Data")
        return data if isinstance(data, dict) else doc

    @staticmethod
    def _errors(doc: dict[str, Any]) -> str:
        found = doc.get("ErrorDetails") or []
        texts = [
            str(x.get("ErrorMessage") or x.get("error_message") or x)
            for x in found
            if isinstance(x, dict)
        ]
        return "; ".join(texts)[:500] or "the portal refused the document"

    def _registration(self, data: dict[str, Any]) -> Registration | None:
        if not (data.get("Irn") and data.get("SignedQRCode")):
            return None
        try:
            return Registration(
                irn=str(data["Irn"]),
                ack_no=str(data["AckNo"]),
                ack_at=_portal_time(str(data["AckDt"])),
                signed_qr=str(data["SignedQRCode"]),
            )
        except (KeyError, ValueError) as e:
            raise EInvoiceUnavailable("the e-invoice provider's answer is incomplete") from e

    async def register(self, payload: Mapping[str, Any]) -> Registration:
        doc = await self._call("POST", "/Invoice", dict(payload))
        found = self._registration(self._data(doc))
        if found:
            return found
        irn = self._duplicate_irn(doc)
        if irn:  # already registered: the portal names the IRN, so fetch the rest
            found = self._registration(self._data(await self._call("GET", f"/Invoice/irn/{irn}")))
            if found:
                return found
            raise EInvoiceUnavailable(f"the document is registered as {irn} but could not be read")
        raise EInvoiceRejected(self._errors(doc))

    @staticmethod
    def _duplicate_irn(doc: dict[str, Any]) -> str | None:
        for info in doc.get("InfoDtls") or []:
            if isinstance(info, dict) and str(info.get("InfCd", "")).startswith("DUPIRN"):
                desc = info.get("Desc")
                irn = str(desc.get("Irn", "")) if isinstance(desc, dict) else ""
                if len(irn) == 64 and all(c in "0123456789abcdef" for c in irn.lower()):
                    return irn
        return None

    async def cancel(self, irn: str, reason_code: str, remark: str) -> None:
        body = {"Irn": irn, "CnlRsn": reason_code, "CnlRem": remark[:100]}
        doc = await self._call("POST", "/Invoice/Cancel", body)
        if not self._data(doc).get("CancelDate"):
            raise EInvoiceRejected(self._errors(doc))


class FakeEInvoiceProvider:
    """An in-memory stand-in for tests and local development. Its IRNs and QR codes mean nothing."""

    def __init__(self, clock: Any = None):
        self.clock = clock or (lambda: datetime.now(IST))
        self.registered: dict[str, Registration] = {}
        self.payloads: dict[str, dict[str, Any]] = {}
        self.cancelled: dict[str, tuple[str, str]] = {}
        self.fail_with: EInvoiceError | None = None

    async def register(self, payload: Mapping[str, Any]) -> Registration:
        if self.fail_with is not None:
            raise self.fail_with
        doc, seller = payload["DocDtls"], payload["SellerDtls"]["Gstin"]
        day = datetime.strptime(doc["Dt"], "%d/%m/%Y").replace(tzinfo=IST)
        # The real IRN is also a hash of the supplier, financial year, document type and number.
        key = f"{seller}|{financial_year(day)[0]}|{doc['Typ']}|{doc['No']}"
        irn = hashlib.sha256(key.encode()).hexdigest()
        if irn in self.cancelled:
            raise EInvoiceRejected("that document number was cancelled and cannot be used again")
        if irn not in self.registered:
            self.registered[irn] = Registration(
                irn=irn,
                ack_no=str(100000000000000 + len(self.registered) + 1),
                ack_at=self.clock().replace(microsecond=0),
                signed_qr=f"FAKE-SIGNED-QR.{irn}",
            )
            self.payloads[irn] = dict(payload)
        return self.registered[irn]

    async def cancel(self, irn: str, reason_code: str, remark: str) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        found = self.registered.get(irn)
        if found is None:
            raise EInvoiceRejected("no such IRN")
        if self.clock() - found.ack_at > CANCEL_WINDOW:
            raise EInvoiceRejected("an IRN can only be cancelled within 24 hours")
        self.cancelled[irn] = (reason_code, remark)
