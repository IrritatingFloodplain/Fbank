"""Актуальные курсы валют для пересчёта сумм при смене валюты.

Источник: открытый API open.er-api.com (ExchangeRate-API) — без ключа, курсы обновляются
раз в сутки, требуется указание источника (ссылка есть на странице настроек).
Модуль не зависит от Flask и базы данных. Ответ кэшируется на час (так просит сервис,
иначе при частых запросах он временно блокирует IP).
"""
from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

RATES_URL = "https://open.er-api.com/v6/latest/{base}"
CACHE_TTL_SECONDS = 3600
REQUEST_TIMEOUT_SECONDS = 8
MAX_RESPONSE_BYTES = 512 * 1024


class RateError(Exception):
    """Не удалось получить курс (сообщение пригодно для показа пользователю)."""


@dataclass(frozen=True)
class Rate:
    base: str
    target: str
    value: Decimal  # сколько единиц target в одной единице base
    updated: dt.date | None  # дата обновления курса у источника

    @property
    def value_text(self) -> str:
        return f"{self.value:.6f}".rstrip("0").rstrip(".")


_cache: dict[str, tuple[float, dict]] = {}


def _download(base: str) -> dict:
    """Скачивает курсы относительно base. Вынесено отдельно, чтобы подменять в тестах."""
    request = urllib.request.Request(
        RATES_URL.format(base=base), headers={"User-Agent": "FinanceTracker/1.0", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise RateError("Сервис курсов временно ограничил запросы. Повторите через несколько минут.") from None
        raise RateError(f"Сервис курсов вернул ошибку {exc.code}. Попробуйте позже.") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RateError("Не удалось получить курс валют: нет связи с сервисом. Проверьте интернет и повторите.") from None
    if len(body) > MAX_RESPONSE_BYTES:
        raise RateError("Сервис курсов вернул слишком большой ответ.")
    try:
        return json.loads(body)
    except ValueError:
        raise RateError("Сервис курсов вернул непонятный ответ. Попробуйте позже.") from None


def _rates_for(base: str, now: float) -> dict:
    cached = _cache.get(base)
    if cached and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]
    data = _download(base)
    if not isinstance(data, dict) or data.get("result") != "success" or not isinstance(data.get("rates"), dict):
        raise RateError("Сервис курсов не вернул данные. Попробуйте позже.")
    _cache[base] = (now, data)
    return data


def get_rate(base: str, target: str, now: float | None = None) -> Rate:
    """Курс 1 base = X target."""
    base, target = base.upper(), target.upper()
    if base == target:
        return Rate(base, target, Decimal(1), None)
    data = _rates_for(base, time.time() if now is None else now)
    raw = data["rates"].get(target)
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise RateError(f"Для пары {base}→{target} курс не найден.") from None
    if not value.is_finite() or value <= 0 or isinstance(raw, bool):
        raise RateError(f"Для пары {base}→{target} курс не найден.")
    updated = None
    stamp = data.get("time_last_update_unix")
    if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
        try:
            updated = dt.datetime.fromtimestamp(stamp, dt.timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            updated = None
    return Rate(base, target, value, updated)


def convert_cents(cents: int, rate: Decimal) -> int:
    """Пересчёт суммы в центах с округлением до цента; результат не меньше 1 цента
    (в базе сумма обязана быть больше нуля)."""
    converted = (Decimal(int(cents)) * rate).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return max(1, int(converted))
