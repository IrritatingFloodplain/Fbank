"""Формы Flask-WTF. Все сообщения об ошибках — на русском языке."""
import datetime as dt
from decimal import Decimal, InvalidOperation

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from sqlalchemy import func, select
from wtforms import (
    BooleanField,
    DateField,
    PasswordField,
    RadioField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Email, EqualTo, Length, Optional, Regexp, ValidationError

from .extensions import db
from .models import EXPENSE, INCOME, KINDS, User
from .money import AmountError, currency_choices, currency_symbol, parse_amount, parse_amount_or_zero
from .services import category_name_taken, list_categories, parse_month_string
from .support import DEFAULT_TOPIC as SUPPORT_DEFAULT_TOPIC
from .support import RATING_CHOICES as SUPPORT_RATING_CHOICES
from .support import TOPIC_CHOICES as SUPPORT_TOPIC_CHOICES
from .accounts import DEFAULT_KIND as ACCOUNT_DEFAULT_KIND
from .accounts import KIND_CHOICES as ACCOUNT_KIND_CHOICES
from .accounts import KINDS as ACCOUNT_KINDS
from .card import (
    BRAND_MAX,
    CAPTION_MAX,
    CARD_TYPE_CHOICES,
    HOLDER_MAX,
    NUMBER_CHOICES,
    NUMBER_CUSTOM,
    PATTERN_CHOICES,
    STYLE_CHOICES,
    TYPE_DEBIT,
    clean_text,
)
from .themes import THEMES


def _strip(value):
    return value.strip() if isinstance(value, str) else value


def _strip_lower(value):
    return value.strip().lower() if isinstance(value, str) else value


# --- Русскоязычные варианты стандартных полей -----------------------------
class RuDateField(DateField):
    def process_formdata(self, valuelist):
        try:
            super().process_formdata(valuelist)
        except ValueError:
            raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.") from None


class RuSelectField(SelectField):
    invalid_message = "Выберите значение из списка."

    def process_formdata(self, valuelist):
        try:
            super().process_formdata(valuelist)
        except ValueError:
            raise ValueError(self.invalid_message) from None

    def pre_validate(self, form):
        try:
            super().pre_validate(form)
        except ValidationError:
            raise ValidationError(self.invalid_message) from None


# --- Общие проверки --------------------------------------------------------
def _label_with_currency(field, text: str) -> None:
    """Подпись поля суммы со знаком валюты текущего пользователя: «Сумма, ₽»."""
    from flask_login import current_user

    code = current_user.currency if current_user.is_authenticated else "EUR"
    field.label.text = f"{text}, {currency_symbol(code)}"


def validate_password_strength(form, field):
    password = field.data or ""
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        raise ValidationError("Пароль должен содержать хотя бы одну букву и одну цифру.")


def validate_amount_field(form, field):
    """Разбирает сумму и сохраняет результат в form.amount_cents."""
    try:
        form.amount_cents = parse_amount(field.data)
    except AmountError as exc:
        raise ValidationError(str(exc)) from None


def validate_optional_amount_field(form, field):
    """Сумма остатка: пустая строка и ноль допустимы."""
    try:
        form.amount_cents = parse_amount_or_zero(field.data)
    except AmountError as exc:
        raise ValidationError(str(exc)) from None


def validate_limit_field(form, field):
    """Необязательный лимит или сумма кредита; ноль означает «не указано»."""
    try:
        value = parse_amount_or_zero(field.data)
    except AmountError as exc:
        raise ValidationError(str(exc)) from None
    form.limit_cents = value or None


def validate_rate_field(form, field):
    """Необязательная ставка в процентах: 0–100, можно с запятой."""
    raw = (field.data or "").strip().replace(",", ".")
    if not raw:
        form.rate_value = None
        return
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValidationError("Введите ставку числом, например 12,5.") from None
    if not value.is_finite() or value < 0 or value > 100:
        raise ValidationError("Ставка должна быть от 0 до 100 %.")
    form.rate_value = float(value.quantize(Decimal("0.01")))


def _username_taken(username: str, exclude_id=None) -> bool:
    stmt = select(User.id).where(func.lower(User.username) == username.lower())
    if exclude_id:
        stmt = stmt.where(User.id != exclude_id)
    return db.session.scalar(stmt) is not None


def _email_taken(email: str, exclude_id=None) -> bool:
    stmt = select(User.id).where(func.lower(User.email) == email.lower())
    if exclude_id:
        stmt = stmt.where(User.id != exclude_id)
    return db.session.scalar(stmt) is not None


USERNAME_VALIDATORS = [
    DataRequired(message="Введите имя пользователя."),
    Length(min=3, max=32, message="Имя пользователя: от 3 до 32 символов."),
    Regexp(
        r"^[A-Za-z0-9_.\-]+$",
        message="Допустимы латинские буквы, цифры и символы «_», «.», «-».",
    ),
]
EMAIL_VALIDATORS = [
    DataRequired(message="Введите адрес электронной почты."),
    Length(max=254, message="Слишком длинный адрес электронной почты."),
    Email(message="Введите корректный адрес электронной почты."),
]
NEW_PASSWORD_VALIDATORS = [
    DataRequired(message="Введите пароль."),
    Length(min=8, max=128, message="Пароль: от 8 до 128 символов."),
    validate_password_strength,
]


# --- Аутентификация ---------------------------------------------------------
class RegistrationForm(FlaskForm):
    username = StringField("Имя пользователя", validators=USERNAME_VALIDATORS, filters=[_strip])
    email = StringField("Электронная почта", validators=EMAIL_VALIDATORS, filters=[_strip_lower])
    password = PasswordField("Пароль", validators=NEW_PASSWORD_VALIDATORS)
    confirm = PasswordField(
        "Повторите пароль",
        validators=[
            DataRequired(message="Повторите пароль."),
            EqualTo("password", message="Пароли не совпадают."),
        ],
    )
    currency = RuSelectField("Валюта", choices=currency_choices(), default="EUR", validators=[])
    submit = SubmitField("Создать аккаунт")

    def validate_username(self, field):
        if _username_taken(field.data):
            raise ValidationError("Это имя пользователя уже занято.")

    def validate_email(self, field):
        if _email_taken(field.data):
            raise ValidationError("Пользователь с таким e-mail уже зарегистрирован.")


class LoginForm(FlaskForm):
    login = StringField(
        "Имя пользователя или e-mail",
        validators=[DataRequired(message="Введите имя пользователя или e-mail.")],
        filters=[_strip],
    )
    password = PasswordField("Пароль", validators=[DataRequired(message="Введите пароль.")])
    remember = BooleanField("Запомнить меня")
    submit = SubmitField("Войти")


# --- Операции ----------------------------------------------------------------
class TransactionForm(FlaskForm):
    kind = RuSelectField(
        "Тип операции",
        choices=[(EXPENSE, "Расход"), (INCOME, "Доход")],
        default=EXPENSE,
        validators=[DataRequired(message="Выберите тип операции.")],
    )
    amount = StringField(
        "Сумма", validators=[DataRequired(message="Введите сумму."), validate_amount_field]
    )
    category_id = RuSelectField(
        "Категория",
        coerce=int,
        choices=[],
        validators=[DataRequired(message="Выберите категорию.")],
    )
    date = RuDateField(
        "Дата",
        format="%Y-%m-%d",
        default=dt.date.today,
        validators=[DataRequired(message="Укажите дату в формате ГГГГ-ММ-ДД.")],
    )
    comment = TextAreaField(
        "Комментарий",
        validators=[Length(max=255, message="Комментарий: не более 255 символов.")],
        filters=[_strip],
    )
    submit = SubmitField("Сохранить")

    def __init__(self, *args, user_id: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.user_id = user_id
        self.amount_cents = None
        _label_with_currency(self.amount, "Сумма")
        self.categories = list_categories(user_id)
        self.category_id.choices = [(c.id, c.name) for c in self.categories]

    def validate_date(self, field):
        if field.data and not (dt.date(2000, 1, 1) <= field.data <= dt.date(2100, 12, 31)):
            raise ValidationError("Дата должна быть между 2000 и 2100 годами.")

    def validate_category_id(self, field):
        if self.kind.data not in KINDS:
            return
        category = next((c for c in self.categories if c.id == field.data), None)
        if category is None:
            raise ValidationError("Категория не найдена.")
        if category.kind != self.kind.data:
            raise ValidationError("Тип категории не совпадает с типом операции.")


# --- Импорт выписки ------------------------------------------------------------
class ImportUploadForm(FlaskForm):
    file = FileField(
        "Файл выписки",
        validators=[
            FileRequired(message="Выберите файл выписки (CSV)."),
            FileAllowed(["csv", "txt", "tsv"], message="Нужен файл CSV (допустимы .csv, .tsv, .txt)."),
        ],
    )
    submit = SubmitField("Загрузить и проверить")


# --- Категории -----------------------------------------------------------------
CATEGORY_NAME_VALIDATORS = [
    DataRequired(message="Введите название категории."),
    Length(min=1, max=40, message="Название категории: не более 40 символов."),
]


class CategoryForm(FlaskForm):
    name = StringField("Название", validators=CATEGORY_NAME_VALIDATORS, filters=[_strip])
    kind = RuSelectField(
        "Тип",
        choices=[(EXPENSE, "Расход"), (INCOME, "Доход")],
        default=EXPENSE,
        validators=[DataRequired(message="Выберите тип категории.")],
    )
    submit = SubmitField("Добавить категорию")

    def __init__(self, *args, user_id: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.user_id = user_id

    def validate_name(self, field):
        if self.kind.data in KINDS and category_name_taken(self.user_id, self.kind.data, field.data):
            raise ValidationError("Категория с таким названием уже существует.")


class CategoryRenameForm(FlaskForm):
    name = StringField("Название", validators=CATEGORY_NAME_VALIDATORS, filters=[_strip])
    submit = SubmitField("Сохранить")

    def __init__(self, *args, category, **kwargs):
        super().__init__(*args, **kwargs)
        self.category = category

    def validate_name(self, field):
        if category_name_taken(
            self.category.user_id, self.category.kind, field.data, exclude_id=self.category.id
        ):
            raise ValidationError("Категория с таким названием уже существует.")


# --- Бюджеты -------------------------------------------------------------------
class BudgetForm(FlaskForm):
    category_id = RuSelectField(
        "Для чего бюджет", coerce=int, choices=[], validators=[]
    )
    month = StringField(
        "Месяц",
        validators=[DataRequired(message="Укажите месяц.")],
        filters=[_strip],
    )
    amount = StringField(
        "Сумма бюджета", validators=[DataRequired(message="Введите сумму."), validate_amount_field]
    )
    submit = SubmitField("Сохранить бюджет")

    def __init__(self, *args, user_id: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.user_id = user_id
        self.amount_cents = None
        _label_with_currency(self.amount, "Сумма бюджета")
        self.period = None
        self.expense_categories = list_categories(user_id, EXPENSE)
        self.category_id.choices = [(0, "Общий бюджет на месяц")] + [
            (c.id, c.name) for c in self.expense_categories
        ]

    def validate_month(self, field):
        period = parse_month_string(field.data)
        if period is None:
            raise ValidationError("Укажите месяц в формате ГГГГ-ММ, например 2026-10.")
        self.period = period


class BudgetAmountForm(FlaskForm):
    amount = StringField(
        "Сумма бюджета", validators=[DataRequired(message="Введите сумму."), validate_amount_field]
    )
    submit = SubmitField("Сохранить")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.amount_cents = None
        _label_with_currency(self.amount, "Сумма бюджета")


# --- Настройки -------------------------------------------------------------------
class ProfileForm(FlaskForm):
    username = StringField("Имя пользователя", validators=USERNAME_VALIDATORS, filters=[_strip])
    email = StringField("Электронная почта", validators=EMAIL_VALIDATORS, filters=[_strip_lower])
    submit = SubmitField("Сохранить изменения")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def validate_username(self, field):
        if _username_taken(field.data, exclude_id=self.user.id):
            raise ValidationError("Это имя пользователя уже занято.")

    def validate_email(self, field):
        if _email_taken(field.data, exclude_id=self.user.id):
            raise ValidationError("Этот e-mail уже используется другим пользователем.")


class CurrencyForm(FlaskForm):
    currency = RuSelectField(
        "Валюта", choices=currency_choices(), validators=[DataRequired(message="Выберите валюту.")]
    )
    submit = SubmitField("Сохранить валюту")


def _color_field(label: str) -> StringField:
    return StringField(
        label,
        validators=[Optional(), Regexp(r"^#[0-9A-Fa-f]{6}$", message="Цвет должен быть в формате #RRGGBB.")],
        filters=[_strip],
    )


class ThemeForm(FlaskForm):
    """Выбор темы и своих цветов. Пустое значение цвета = стандартный цвет выбранной темы."""

    theme = RuSelectField(
        "Тема",
        choices=[(key, theme["label"]) for key, theme in THEMES.items()],
        validators=[DataRequired(message="Выберите тему.")],
    )
    color_primary = _color_field("Акцент (кнопки, ссылки, меню)")
    color_bg = _color_field("Фон страницы")
    color_surface = _color_field("Карточки и боковое меню")
    color_text = _color_field("Основной текст")
    color_muted = _color_field("Второстепенный текст")
    color_border = _color_field("Границы")
    color_income = _color_field("Доходы")
    color_expense = _color_field("Расходы")
    submit = SubmitField("Сохранить оформление")
    reset = SubmitField("Сбросить цвета этой темы")


def _card_text(label: str, limit: int, required: bool = False) -> StringField:
    validators = [Length(max=limit, message=f"Не более {limit} символов.")]
    validators.insert(0, DataRequired(message="Заполните поле.") if required else Optional())
    return StringField(label, validators=validators, filters=[lambda value: clean_text(value, 10_000) if isinstance(value, str) else value])


class CardForm(FlaskForm):
    """Оформление банковской карты: тип, стиль, цвета, узор, подписи и что показывать."""

    card_type = RuSelectField(
        "Тип карты",
        choices=CARD_TYPE_CHOICES,
        default=TYPE_DEBIT,
        validators=[Optional()],
    )
    style = RuSelectField("Стиль", choices=STYLE_CHOICES, validators=[DataRequired(message="Выберите стиль.")])
    color1 = _color_field("Первый цвет")
    color2 = _color_field("Второй цвет")
    pattern = RuSelectField("Узор", choices=PATTERN_CHOICES, validators=[DataRequired(message="Выберите узор.")])
    brand = _card_text("Название на карте", BRAND_MAX, required=True)
    caption = _card_text("Подпись над суммой", CAPTION_MAX, required=True)
    holder = _card_text("Имя владельца", HOLDER_MAX)
    number_mode = RuSelectField("Номер карты", choices=NUMBER_CHOICES, validators=[DataRequired(message="Выберите вариант.")])
    number_digits = StringField(
        "Четыре цифры", validators=[Optional(), Regexp(r"^\d{4}$", message="Введите ровно четыре цифры.")], filters=[_strip]
    )
    show_chip = BooleanField("Показывать чип")
    hide_balance = BooleanField("Скрывать сумму на карте")
    submit = SubmitField("Сохранить карту")

    def validate(self, extra_validators=None):
        # Проверка «цифры нужны только для своего номера» — на уровне формы: Optional() у поля
        # останавливает цепочку проверок самого поля, когда оно пустое.
        valid = super().validate(extra_validators)
        if valid and self.number_mode.data == NUMBER_CUSTOM and not self.number_digits.data:
            self.number_digits.errors = [*self.number_digits.errors, "Введите четыре цифры или выберите другой вариант номера."]
            return False
        return valid

    def to_settings(self) -> dict:
        """Словарь настроек для card.dump_settings (пустые цвета заменяются стандартными при очистке)."""
        return {
            "card_type": self.card_type.data,
            "style": self.style.data,
            "color1": self.color1.data,
            "color2": self.color2.data,
            "pattern": self.pattern.data,
            "brand": self.brand.data,
            "caption": self.caption.data,
            "holder": self.holder.data or "",
            "number_mode": self.number_mode.data,
            "number_digits": self.number_digits.data or "",
            "show_chip": bool(self.show_chip.data),
            "hide_balance": bool(self.hide_balance.data),
        }


class AccountForm(FlaskForm):
    """Счёт, карта, вклад, кредит или ипотека: тип, название, остаток и ставка."""

    kind = RuSelectField(
        "Тип продукта",
        choices=ACCOUNT_KIND_CHOICES,
        default=ACCOUNT_DEFAULT_KIND,
        validators=[DataRequired(message="Выберите тип продукта.")],
    )
    title = StringField(
        "Название",
        validators=[Optional(), Length(max=60, message="Название: не более 60 символов.")],
        filters=[_strip],
    )
    institution = StringField(
        "Банк",
        validators=[Optional(), Length(max=60, message="Название банка: не более 60 символов.")],
        filters=[_strip],
    )
    amount = StringField("Сумма", validators=[validate_optional_amount_field])
    limit = StringField("Лимит", validators=[validate_limit_field])
    rate = StringField("Ставка, %", validators=[validate_rate_field])
    submit = SubmitField("Сохранить")

    def __init__(self, *args, account_kind=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.amount_cents = 0
        self.limit_cents = None
        self.rate_value = None
        if account_kind in ACCOUNT_KINDS:
            self.kind.data = account_kind
        self.sync_labels()

    def sync_labels(self) -> None:
        """Подписи суммы зависят от типа: у кредитов это остаток долга, а не баланс."""
        meta = ACCOUNT_KINDS.get(self.kind.data, ACCOUNT_KINDS[ACCOUNT_DEFAULT_KIND])
        _label_with_currency(self.amount, meta["balance_label"])
        _label_with_currency(self.limit, meta["limit_label"])


class SupportTicketForm(FlaskForm):
    """Новое обращение в горячую линию: тема и первое сообщение."""

    topic = RadioField(
        "Тема обращения",
        choices=SUPPORT_TOPIC_CHOICES,
        default=SUPPORT_DEFAULT_TOPIC,
        validators=[DataRequired(message="Выберите тему обращения.")],
    )
    message = TextAreaField(
        "Сообщение",
        validators=[
            DataRequired(message="Опишите вопрос."),
            Length(min=10, max=2000, message="Сообщение: от 10 до 2000 символов."),
        ],
        filters=[_strip],
    )
    urgent = BooleanField("Срочный вопрос")
    submit = SubmitField("Отправить обращение")


class SupportReplyForm(FlaskForm):
    """Ответ в переписке горячей линии."""

    message = TextAreaField(
        "Сообщение",
        validators=[
            DataRequired(message="Напишите сообщение."),
            Length(max=2000, message="Сообщение: не более 2000 символов."),
        ],
        filters=[_strip],
    )
    internal = BooleanField("Внутренняя заметка")
    submit = SubmitField("Отправить")


class SupportRatingForm(FlaskForm):
    """Оценка помощи после закрытия обращения."""

    rating = RadioField(
        "Насколько помогли?",
        choices=SUPPORT_RATING_CHOICES,
        validators=[DataRequired(message="Поставьте оценку.")],
    )
    comment = TextAreaField(
        "Комментарий",
        validators=[
            Optional(),
            Length(max=280, message="Комментарий: не более 280 символов."),
        ],
        filters=[_strip],
    )
    submit = SubmitField("Отправить оценку")


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField(
        "Текущий пароль", validators=[DataRequired(message="Введите текущий пароль.")]
    )
    new_password = PasswordField("Новый пароль", validators=NEW_PASSWORD_VALIDATORS)
    confirm = PasswordField(
        "Повторите новый пароль",
        validators=[
            DataRequired(message="Повторите новый пароль."),
            EqualTo("new_password", message="Пароли не совпадают."),
        ],
    )
    submit = SubmitField("Изменить пароль")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def validate_current_password(self, field):
        if not self.user.check_password(field.data):
            raise ValidationError("Текущий пароль указан неверно.")

    def validate_new_password(self, field):
        if field.data and self.user.check_password(field.data):
            raise ValidationError("Новый пароль должен отличаться от текущего.")


# --- Админка -------------------------------------------------------------------
def _admin_text(label: str, limit: int, required: bool = False) -> StringField:
    validators = [Length(max=limit, message=f"Не более {limit} символов.")]
    validators.insert(0, DataRequired(message="Заполните поле.") if required else Optional())
    return StringField(label, validators=validators, filters=[_strip])


class SloganForm(FlaskForm):
    """Лозунг дня на главной странице."""

    text = TextAreaField(
        "Лозунг",
        validators=[
            DataRequired(message="Введите текст лозунга."),
            Length(max=200, message="Лозунг: не более 200 символов."),
        ],
        filters=[_strip],
    )
    author = StringField(
        "Подпись",
        validators=[Optional(), Length(max=80, message="Подпись: не более 80 символов.")],
        filters=[_strip],
    )
    submit = SubmitField("Сохранить лозунг")


class SiteContentForm(FlaskForm):
    """Тексты левой панели на экранах входа и регистрации."""

    login_title = _admin_text("Заголовок на входе", 120, required=True)
    login_accent = _admin_text("Выделенное слово на входе", 40)
    register_title = _admin_text("Заголовок на регистрации", 120, required=True)
    register_accent = _admin_text("Выделенное слово на регистрации", 40)
    point_1 = _admin_text("Первый пункт", 160)
    point_2 = _admin_text("Второй пункт", 160)
    point_3 = _admin_text("Третий пункт", 160)
    submit = SubmitField("Сохранить тексты")
