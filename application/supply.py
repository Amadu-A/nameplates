"""Предложения состава поставки. Договор, РД и экземпляр не взаимозаменяемы."""

import re
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")]


class Record(BaseModel):
    """Общие ограничения локальных записей договора."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Position(Record):
    """Единица договорного состава с количеством и необязательными номерами."""

    position: Text
    name: Text
    designation: str = Field(default="", max_length=200)
    quantity: int = Field(ge=1, le=100)
    unit: Literal["шт", "компл", "блок"] = "шт"
    kind: Literal["vap", "filter", "atp", "other"] = "other"
    serials: list[Text] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def check_quantity(self):
        """Не позволяет привязать лишние номера к экземплярам."""
        if len(self.serials) > self.quantity:
            raise ValueError("Число серийных номеров превышает количество")
        return self


class Contract(Record):
    """Редакция договора со статусом действия."""

    number: Text
    revision: Text
    active: bool
    positions: list[Position] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique(self):
        """Отклоняет повторные ключи в пределах одной записи."""
        if len({q.position for q in self.positions}) != len(self.positions):
            raise ValueError("Повтор позиции")
        return self


class Order(Record):
    """Снимок заказа и документов по нему."""

    version: Literal["1"]
    order: Text
    contracts: list[Contract] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def unique(self):
        """Отклоняет повторные ключи в пределах одной записи."""
        if len({(c.number, c.revision) for c in self.contracts}) != len(self.contracts):
            raise ValueError("Повтор редакции")
        return self


class Orders(Protocol):
    """Порт будущего адаптера «Заказы клиентов → Документы»."""

    def read_order(self, number: str) -> Order | None:
        """Ищет заказ по точному номеру."""
        ...

    def contracts(self, order: str) -> list[Contract]:
        """Возвращает список редакций по заказу."""
        ...

    def positions(self, order: str, contract: str, revision: str) -> list[Position]:
        """Читает позиции одной версии договора."""
        ...


class Snapshot:
    """Порт заказов на проверенном локальном снимке без сети."""

    def __init__(self, body: bytes):
        """Проверяет размер и схему снимка до импорта."""
        if len(body) > 1024 * 1024:
            raise ValueError("Размер снимка")
        self.data = Order.model_validate_json(body)

    def read_order(self, number):
        """Ищет заказ по точному номеру."""
        return self.data if self.data.order == number else None

    def contracts(self, order):
        """Возвращает список редакций по заказу."""
        return self.data.contracts if self.read_order(order) else []

    def positions(self, order, contract, revision):
        """Читает позиции одной версии договора."""
        return next(
            (
                c.positions
                for c in self.contracts(order)
                if (c.number, c.revision) == (contract, revision)
            ),
            [],
        )

    def document(self):
        """Сохраняет номер исходной строки при преобразовании снимка."""
        candidates = []
        for c in self.data.contracts:
            for i, p in enumerate(c.positions, 1):
                candidates.append(
                    dict(
                        **p.model_dump(),
                        order=self.data.order,
                        contract=c.number,
                        revision=c.revision,
                        active=c.active,
                        source="снимок договора",
                        row=i,
                    )
                )
        return dict(role="Договор", format="JSON", positions=candidates)


def product_kind(name):
    """Предлагает вид по наименованию самой позиции."""
    for pattern, kind in [
        ("грязевик", "filter"),
        (r"\bВАП\b|водоаккумул", "vap"),
        (r"\bАТП\b|тепловой пункт", "atp"),
    ]:
        if re.search(pattern, name, re.I):
            return kind
    return "other"


HEADERS = {
    "position": r"^(?:поз\w*|номер|пп|n)$",
    "name": "наименован|описаниеизд",
    "designation": "обознач|^марка|^тип",
    "quantity": "колво|колич|^кол$",
    "unit": "едизм|единиц|^ед$",
}


def columns(row):
    """Ищет графы заголовка независимо от переноса и регистра."""
    norm = [re.sub("[^а-яa-z]", "", str(x or "").lower().replace("№", "n")) for x in row]
    return {
        k: i for k, pattern in HEADERS.items() for i, c in enumerate(norm) if re.search(pattern, c)
    }


def positions(rows, text, **origin):
    """Не интерпретирует право частичной отгрузки или перечень деталей как количество изделий."""
    result = []
    header = {}

    def ref(label):
        """Возвращает реквизит только при наличии буквенной подписи."""
        hit = re.search(rf"(?i)\b(?:{label})\s*(?:№|N|:)\s*([\w./-]+)", text)
        return hit[1][:120] if hit else ""

    contract = ref("договор(?:а|у)?")
    order = ref("заказ(?:а|у)?")
    for number, row in enumerate(rows, 1):
        possible = columns(row)
        if {"position", "name", "quantity", "unit"} <= possible.keys():
            header = possible
            continue
        if not header:
            continue
        fields = {
            k: " ".join(str(row[i] or "").split()) if i < len(row) else ""
            for k, i in header.items()
        }
        qty = fields["quantity"]
        unit = fields["unit"].lower().rstrip(".")
        if not re.fullmatch(r"[1-9]\d{0,2}(?:[.,]0+)?", qty) or unit not in ("шт", "компл", "блок"):
            continue
        if not fields["position"] or not fields["name"]:
            continue
        count = int(re.split("[.,]", qty)[0])
        if count > 100:
            continue
        result.append(
            dict(
                **(fields | {"unit": unit, "quantity": count}),
                kind=product_kind(fields["name"]),
                raw=" · ".join(str(t or "") for t in row)[:600],
                contract=contract,
                order=order,
                revision=ref("изменение|редакция|изм\\."),
                source="спецификация договора" if contract else "таблица, договор не установлен",
                row=number,
                active=None,
                **origin,
            )
        )
    return result[:100]


def flat_positions(body, text):
    """Word 97. Последовательность ячеек с явно выраженной головкой без подбора по цифрам."""
    for start in range(len(body)):
        if "position" not in columns([body[start][1]]):
            continue
        for width in range(4, 11):
            candidate = [v for _, v in body[start : start + width]]
            if not {"position", "name", "quantity", "unit"} <= columns(candidate).keys():
                continue
            chunk = [v for _, v in body[start : start + width * 101]]
            result = positions(
                [chunk[j : j + width] for j in range(0, len(chunk), width)],
                text,
                paragraph=body[start][0],
            )
            if result:
                return result
    return []


def composition(docs):
    """Собирает действующие и предположительные позиции с указанием источника."""
    result = []
    for doc in sorted(docs, key=lambda d: d["id"]):
        if doc.get("withheld"):
            continue
        for q in doc.get("positions", []):
            if q.get("active") is False:
                continue
            result.append(dict(q, document=doc["id"]))
        for q in doc.get("catalogue", []):
            if q["kind"] == "product":
                result.append(
                    dict(
                        position=q["position"],
                        name=q["description"],
                        designation=q["mark"],
                        kind=product_kind(q["description"]),
                        quantity=q["quantity"],
                        unit="шт",
                        docrole="ТКП",
                        source="предварительное ТКП",
                        raw=q["text"],
                        page=q["page"],
                        box=q["box"],
                        document=doc["id"],
                        active=None,
                    )
                )
    return sorted(result, key=lambda p: p.get("active") is not True)
