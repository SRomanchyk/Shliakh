"""Сума словами українською для рахунків: 12 500,50 → «Дванадцять тисяч п'ятсот гривень 50 копійок»."""

from decimal import ROUND_HALF_UP, Decimal

_UNITS_M = ["", "один", "два", "три", "чотири", "п'ять", "шість", "сім", "вісім", "дев'ять"]
_UNITS_F = ["", "одна", "дві", "три", "чотири", "п'ять", "шість", "сім", "вісім", "дев'ять"]
_TEENS = ["десять", "одинадцять", "дванадцять", "тринадцять", "чотирнадцять", "п'ятнадцять",
          "шістнадцять", "сімнадцять", "вісімнадцять", "дев'ятнадцять"]
_TENS = ["", "", "двадцять", "тридцять", "сорок", "п'ятдесят", "шістдесят", "сімдесят", "вісімдесят",
         "дев'яносто"]
_HUNDREDS = ["", "сто", "двісті", "триста", "чотириста", "п'ятсот", "шістсот", "сімсот", "вісімсот",
             "дев'ятсот"]

# (форма для 1, для 2–4, для 5–20 і 0; рід: True — жіночий)
_GROUPS = [
    (("гривня", "гривні", "гривень"), True),
    (("тисяча", "тисячі", "тисяч"), True),
    (("мільйон", "мільйони", "мільйонів"), False),
    (("мільярд", "мільярди", "мільярдів"), False),
]


def plural(n: int, forms: tuple[str, str, str]) -> str:
    """Форма слова після числа: 1 гривня, 2 гривні, 5 гривень, 11 гривень, 21 гривня."""
    n = abs(n) % 100
    if 11 <= n <= 19:
        return forms[2]
    n %= 10
    if n == 1:
        return forms[0]
    if 2 <= n <= 4:
        return forms[1]
    return forms[2]


def _triad(n: int, feminine: bool) -> list[str]:
    words = []
    h, rest = divmod(n, 100)
    if h:
        words.append(_HUNDREDS[h])
    if 10 <= rest <= 19:
        words.append(_TEENS[rest - 10])
    else:
        t, u = divmod(rest, 10)
        if t:
            words.append(_TENS[t])
        if u:
            words.append((_UNITS_F if feminine else _UNITS_M)[u])
    return words


def number_in_words(n: int, feminine: bool = False) -> str:
    """Ціле число словами: 0 → «нуль», 2001 → «дві тисячі один» (рід — для одиниць)."""
    if n < 0:
        return "мінус " + number_in_words(-n, feminine)
    if n == 0:
        return "нуль"
    parts, group = [], 0
    while n:
        n, triad = divmod(n, 1000)
        if triad:
            if group == 0:
                parts.insert(0, " ".join(_triad(triad, feminine)))
            else:
                forms, fem = _GROUPS[group]
                parts.insert(0, " ".join(_triad(triad, fem) + [plural(triad, forms)]))
        group += 1
        if group >= len(_GROUPS) and n:
            raise ValueError("Занадто велике число для суми словами.")
    return " ".join(parts)


def amount_in_words(amount) -> str:
    """Сума в гривнях словами з копійками цифрами, як у рахунках: «Сто гривень 05 копійок»."""
    value = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "мінус " if value < 0 else ""
    value = abs(value)
    uah = int(value)
    kop = int((value - uah) * 100)
    text = f"{sign}{number_in_words(uah, feminine=True)} {plural(uah, _GROUPS[0][0])} " \
           f"{kop:02d} {plural(kop, ('копійка', 'копійки', 'копійок'))}"
    return text[0].upper() + text[1:]
