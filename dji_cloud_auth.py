from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

import requests


ACCOUNT_BASE = "https://account.dji.com/apis/apprest/v1"
API_HOSTS = ("home-api-vg.djigate.com", "home-api.djigate.com")
SIGN_MC_KEY = "43421d0a-c0bf-4467-9542-3159cc6000cb"
USER_AGENT = "DJIHome/1.5.16 (Android)"
TWO_FACTOR_CODES = {553, 556}
RATE_LIMIT_CODES = {508, 554}
CAPTCHA_CODES = {523, 524, 601, 605}


class DjiAuthError(Exception):
    """Safe-to-display error from the unofficial DJI account flow."""


class DjiCaptchaRejected(DjiAuthError):
    pass


class DjiRateLimited(DjiAuthError):
    pass


class DjiTwoFactorRequired(Exception):
    def __init__(self, captcha_ticket: str) -> None:
        super().__init__("DJI requested a verification code")
        self.captcha_ticket = captcha_ticket


@dataclass(frozen=True)
class DjiAuthResult:
    token: str
    api_host: str
    serial: str
    devices: tuple[tuple[str, str], ...]


def _as_code(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class DjiAccountClient:
    """Unofficial DJI account login and cloud-token validation."""

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout
        self.session = requests.Session()
        self.client_name = "android-1.5.16"
        self.device_id = f"dji-home-{uuid.uuid4().hex[:16]}"

    def close(self) -> None:
        self.session.close()

    def _signed_headers(self, *, form: bool = True) -> dict[str, str]:
        timestamp = str(int(time.time()))
        invoke_id = f"DeviceId-Mc{timestamp}{uuid.uuid4().hex[:6]}"
        material = (
            "AppId-Mc"
            "cr-app"
            "ClientName-Mc"
            + self.client_name
            + "DeviceId-Mc"
            + self.device_id
            + "InvokeId-Mc"
            + invoke_id
            + "Timestamp-Mc"
            + timestamp
        )
        signature = base64.b64encode(
            hmac.new(SIGN_MC_KEY.encode("utf-8"), material.encode("utf-8"), hashlib.sha1).digest()
        ).decode("ascii")
        headers = {
            "ClientName-Mc": self.client_name,
            "DeviceId-Mc": self.device_id,
            "AppId-Mc": "cr-app",
            "Timestamp-Mc": timestamp,
            "InvokeId-Mc": invoke_id,
            "Sign-Mc": signature,
            "X-Risk-Version": "1.0",
            "X-DJI-SDK-Version": "1.0.0",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        if form:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        return headers

    def _post(self, action: str, data: dict[str, str]) -> dict[str, Any]:
        try:
            response = self.session.post(
                f"{ACCOUNT_BASE}/{action}",
                headers=self._signed_headers(),
                data=data,
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise DjiAuthError("Не удалось связаться с сервером авторизации DJI.") from exc
        if not isinstance(payload, dict):
            raise DjiAuthError("DJI вернул неожиданный ответ авторизации.")
        return payload

    def get_captcha(self) -> tuple[str, bytes]:
        challenge = uuid.uuid4().hex
        headers = self._signed_headers(form=False)
        try:
            response = self.session.get(
                f"{ACCOUNT_BASE}/vcode",
                params={"srandom": challenge},
                headers=headers,
                timeout=self.timeout,
            )
            response.raise_for_status()
            image = response.content
        except requests.RequestException as exc:
            raise DjiAuthError("Не удалось загрузить капчу DJI.") from exc
        if not image or len(image) > 2_000_000:
            raise DjiAuthError("DJI вернул пустое или слишком большое изображение капчи.")
        return challenge, image

    def _exchange_captcha(self, challenge: str, code: str) -> str:
        payload = self._post(
            "validate_captcha",
            {
                "captchaType": "imageCaptcha",
                "captchaModule": "AppLogin",
                "verificationCode": code,
                "srandom": challenge,
            },
        )
        result_code = _as_code(payload.get("code"))
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        ticket = data.get("captchaTicket")
        if result_code != 0 or not isinstance(ticket, str) or not ticket:
            if result_code in CAPTCHA_CODES:
                raise DjiCaptchaRejected("Капча не принята. Загрузите новую и введите символы с учётом регистра.")
            raise DjiAuthError("DJI не подтвердил капчу. Попробуйте загрузить её ещё раз.")
        return ticket

    def _login(self, email: str, password: str, ticket: str, email_code: str = "") -> str:
        body = {
            "userName": email,
            "password": password,
            "captchaTicket": ticket,
        }
        if email_code:
            body["emailCode"] = email_code
            body["verificationCode"] = email_code
        payload = self._post("user_login", body)
        result_code = _as_code(payload.get("code"))
        if result_code in TWO_FACTOR_CODES:
            raise DjiTwoFactorRequired(ticket)
        if result_code in RATE_LIMIT_CODES:
            raise DjiRateLimited("DJI ограничил частые попытки входа. Подождите и попробуйте позже.")
        if result_code in CAPTCHA_CODES:
            raise DjiCaptchaRejected("DJI отклонил капчу. Загрузите новую и попробуйте снова.")
        if result_code != 0:
            raise DjiAuthError(f"DJI отклонил вход (код {result_code if result_code is not None else 'неизвестен'}). Проверьте email и пароль.")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise DjiAuthError("В ответе DJI нет токена аккаунта. Возможно, формат ответа изменился.")
        return token

    def login_with_captcha(
        self, email: str, password: str, challenge: str, captcha_code: str
    ) -> DjiAuthResult:
        ticket = self._exchange_captcha(challenge, captcha_code)
        token = self._login(email, password, ticket)
        return self._finish_login(token)

    def login_with_two_factor(
        self, email: str, password: str, ticket: str, verification_code: str
    ) -> DjiAuthResult:
        token = self._login(email, password, ticket, verification_code)
        return self._finish_login(token)

    def _finish_login(self, token: str) -> DjiAuthResult:
        api_host = self._validate_cloud_token(token)
        if not api_host:
            raise DjiAuthError(
                "DJI выполнил вход, но этот токен не прошёл проверку для Power Cloud. "
                "Проверьте регион аккаунта или попробуйте позже."
            )
        devices = self._list_devices(token, api_host)
        power_2000 = [
            (serial, name)
            for serial, name in devices
            if "power" in name.lower() and "2000" in name.lower()
        ]
        serial = power_2000[0][0] if len(power_2000) == 1 else (devices[0][0] if len(devices) == 1 else "")
        return DjiAuthResult(token, api_host, serial, tuple(devices))

    def _validate_cloud_token(self, token: str) -> str | None:
        headers = {
            "x-member-token": token,
            "X-DJI-locale": "en_US",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        for host in API_HOSTS:
            try:
                response = self.session.get(
                    f"https://{host}/app/api/v1/users/auth/token",
                    params={"reason": "mqtt"},
                    headers=headers,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                root = response.json()
            except (requests.RequestException, ValueError):
                continue
            if not isinstance(root, dict):
                continue
            result = root.get("result")
            result_code = result.get("code") if isinstance(result, dict) else result
            if result_code not in (None, 0, "0"):
                continue
            data = root.get("data") if isinstance(root.get("data"), dict) else root
            try:
                port = int(data.get("mqtt_port", 0))
            except (TypeError, ValueError):
                continue
            broker = str(data.get("mqtt_domain", "")).lower()
            if (
                broker.endswith(".djigate.com")
                and port == 8883
                and data.get("client_id")
                and data.get("user_uuid")
                and data.get("user_token")
            ):
                return host
        return None

    def _list_devices(self, token: str, host: str) -> list[tuple[str, str]]:
        headers = {
            "x-member-token": token,
            "X-DJI-locale": "en_US",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        records: dict[str, str] = {}
        for path in ("/app/api/v1/homes", "/app/api/v1/users/devices/list"):
            try:
                response = self.session.get(f"https://{host}{path}", headers=headers, timeout=self.timeout)
                response.raise_for_status()
                payload = response.json()
            except (requests.RequestException, ValueError):
                continue
            self._collect_devices(payload, records)
            if records:
                break
        return list(records.items())

    @classmethod
    def _collect_devices(cls, value: Any, records: dict[str, str]) -> None:
        if isinstance(value, dict):
            serial = ""
            for key in ("sn", "device_sn", "deviceSn", "serial_number", "serialNumber"):
                candidate = value.get(key)
                if isinstance(candidate, str) and re.fullmatch(r"[A-Za-z0-9_-]{6,32}", candidate.strip()):
                    serial = candidate.strip()
                    break
            if serial:
                name = ""
                for key in ("name", "device_name", "deviceName", "product_name", "productName", "model"):
                    candidate = value.get(key)
                    if isinstance(candidate, str) and candidate.strip():
                        name = candidate.strip()
                        break
                records.setdefault(serial, name or "DJI Power device")
            for child in value.values():
                cls._collect_devices(child, records)
        elif isinstance(value, list):
            for child in value:
                cls._collect_devices(child, records)

