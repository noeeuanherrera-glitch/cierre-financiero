import datetime as dt
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import List, Optional

import strawberry
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from strawberry.types import Info

from app.database import SessionLocal
from app.models import Account, Permission, Transaction, User, role_permissions
from app.security import create_token, decode_token, verify_password

CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("9999999999.99")
MAX_RANGE_DAYS = 366

ERR_UNAUTH = "No autorizado"
ERR_PERM = "Permiso insuficiente"
ERR_ACCOUNT = "Cuenta no disponible"


def money(value: Decimal) -> str:
    return format(Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP), "f")


# ---------------------------------------------------------------- tipos
@strawberry.type
class CompanyType:
    id: strawberry.ID
    name: str


@strawberry.type
class Viewer:
    id: strawberry.ID
    email: str
    name: str
    company: CompanyType
    role: str
    permissions: List[str]


@strawberry.type
class AccountType:
    id: strawberry.ID
    name: str


@strawberry.type
class DayPoint:
    date: dt.date
    income: str
    expense: str
    net: str
    balance: str


@strawberry.type
class FinancialSeries:
    account_id: strawberry.ID
    account_name: str
    opening_balance: str
    closing_balance: str
    total_income: str
    total_expense: str
    days: List[DayPoint]


@strawberry.type
class TransactionType:
    id: strawberry.ID
    account_id: strawberry.ID
    date: dt.date
    type: str
    amount: str


@strawberry.type
class LoginResult:
    token: str


# -------------------------------------------------------------- helpers
def _bearer_token(info: Info) -> Optional[str]:
    request = info.context["request"]
    header = request.headers.get("authorization", "")
    parts = header.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return None


def authenticate(info: Info, db) -> User:
    token = _bearer_token(info)
    if not token:
        raise Exception(ERR_UNAUTH)
    user_id = decode_token(token)
    if user_id is None:
        raise Exception(ERR_UNAUTH)
    user = db.get(User, user_id)
    if user is None:
        raise Exception(ERR_UNAUTH)
    return user


def load_permissions(db, user: User) -> set:
    """Los permisos se consultan en MySQL en cada petición (nunca del JWT)."""
    rows = db.execute(
        select(Permission.code)
        .join(role_permissions, role_permissions.c.permission_id == Permission.id)
        .where(role_permissions.c.role_id == user.role_id)
    ).all()
    return {r[0] for r in rows}


def require(db, user: User, *needed: str) -> None:
    granted = load_permissions(db, user)
    if not all(p in granted for p in needed):
        raise Exception(ERR_PERM)


def get_available_account(db, user: User, account_id) -> Account:
    try:
        aid = int(account_id)
    except (TypeError, ValueError):
        raise Exception(ERR_ACCOUNT)
    account = db.get(Account, aid)
    if account is None or account.company_id != user.company_id or not account.is_active:
        raise Exception(ERR_ACCOUNT)
    return account


def signed(kind: str, amount: Decimal) -> Decimal:
    return amount if kind == "INCOME" else -amount


def build_series(db, account: Account, from_date: dt.date, to_date: dt.date) -> FinancialSeries:
    if from_date > to_date:
        raise Exception("El rango de fechas es inválido")
    if (to_date - from_date).days + 1 > MAX_RANGE_DAYS:
        raise Exception(f"El rango máximo es de {MAX_RANGE_DAYS} días")

    opening = Decimal(account.base_balance)
    per_day = {}
    txs = db.execute(
        select(Transaction.date, Transaction.type, Transaction.amount).where(
            Transaction.account_id == account.id,
            Transaction.is_active.is_(True),
            Transaction.date <= to_date,
        )
    ).all()
    for tx_date, kind, amount in txs:
        amount = Decimal(amount)
        if tx_date < from_date:
            opening += signed(kind, amount)
        else:
            inc, exp = per_day.get(tx_date, (Decimal("0"), Decimal("0")))
            if kind == "INCOME":
                inc += amount
            else:
                exp += amount
            per_day[tx_date] = (inc, exp)

    balance = opening
    total_in = Decimal("0")
    total_out = Decimal("0")
    days: List[DayPoint] = []
    current = from_date
    while current <= to_date:
        inc, exp = per_day.get(current, (Decimal("0"), Decimal("0")))
        net = inc - exp
        balance += net
        total_in += inc
        total_out += exp
        days.append(
            DayPoint(date=current, income=money(inc), expense=money(exp),
                     net=money(net), balance=money(balance))
        )
        current += dt.timedelta(days=1)

    return FinancialSeries(
        account_id=strawberry.ID(str(account.id)),
        account_name=account.name,
        opening_balance=money(opening),
        closing_balance=money(balance),
        total_income=money(total_in),
        total_expense=money(total_out),
        days=days,
    )


def normalize_amount(raw: str) -> Decimal:
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise Exception("Monto inválido")
    if not value.is_finite():
        raise Exception("Monto inválido")
    normalized = value.quantize(CENT, rounding=ROUND_HALF_UP)
    if normalized != value:
        raise Exception("El monto admite máximo 2 decimales")
    if normalized <= 0:
        raise Exception("El monto debe ser mayor a cero")
    if normalized > MAX_AMOUNT:
        raise Exception("Monto fuera de rango")
    return normalized


# ----------------------------------------------------------------- query
@strawberry.type
class Query:
    @strawberry.field
    def viewer(self, info: Info) -> Viewer:
        with SessionLocal() as db:
            user = authenticate(info, db)
            perms = sorted(load_permissions(db, user))
            return Viewer(
                id=strawberry.ID(str(user.id)),
                email=user.email,
                name=user.name,
                company=CompanyType(id=strawberry.ID(str(user.company.id)), name=user.company.name),
                role=user.role.name,
                permissions=perms,
            )

    @strawberry.field
    def accounts(self, info: Info) -> List[AccountType]:
        with SessionLocal() as db:
            user = authenticate(info, db)
            require(db, user, "accounts.read")
            rows = db.execute(
                select(Account)
                .where(Account.company_id == user.company_id, Account.is_active.is_(True))
                .order_by(Account.id)
            ).scalars().all()
            return [AccountType(id=strawberry.ID(str(a.id)), name=a.name) for a in rows]

    @strawberry.field
    def account_financial_series(
        self, info: Info, account_id: strawberry.ID, from_date: dt.date, to_date: dt.date
    ) -> FinancialSeries:
        with SessionLocal() as db:
            user = authenticate(info, db)
            require(db, user, "accounts.read", "transactions.read")
            account = get_available_account(db, user, account_id)
            return build_series(db, account, from_date, to_date)


# -------------------------------------------------------------- mutation
@strawberry.type
class Mutation:
    @strawberry.mutation
    def login(self, email: str, password: str) -> LoginResult:
        with SessionLocal() as db:
            user = db.execute(
                select(User).where(User.email == email.strip().lower())
            ).scalar_one_or_none()
            if user is None or not verify_password(password, user.password_hash):
                raise Exception("Credenciales inválidas")
            return LoginResult(token=create_token(user.id))

    @strawberry.mutation
    def create_transaction(
        self,
        info: Info,
        account_id: strawberry.ID,
        date: dt.date,
        type: str,
        amount: str,
        idempotency_key: str,
    ) -> TransactionType:
        with SessionLocal() as db:
            user = authenticate(info, db)
            require(db, user, "transactions.write")
            account = get_available_account(db, user, account_id)

            kind = (type or "").strip()
            if kind not in ("INCOME", "EXPENSE"):
                raise Exception("Tipo inválido: use INCOME o EXPENSE")
            value = normalize_amount(amount)
            key = (idempotency_key or "").strip()
            if not key or len(key) > 100:
                raise Exception("idempotencyKey inválida")

            def find_existing():
                return db.execute(
                    select(Transaction).where(
                        Transaction.company_id == user.company_id,
                        Transaction.idempotency_key == key,
                    )
                ).scalar_one_or_none()

            def resolve(existing: Transaction) -> TransactionType:
                same = (
                    existing.account_id == account.id
                    and existing.date == date
                    and existing.type == kind
                    and Decimal(existing.amount) == value
                )
                if not same:
                    db.rollback()
                    raise Exception("La llave de idempotencia ya fue usada con otros datos")
                result = TransactionType(
                    id=strawberry.ID(str(existing.id)),
                    account_id=strawberry.ID(str(existing.account_id)),
                    date=existing.date,
                    type=existing.type,
                    amount=money(existing.amount),
                )
                db.rollback()
                return result

            # Búsqueda e inserción dentro de la MISMA transacción de BD.
            existing = find_existing()
            if existing is not None:
                return resolve(existing)

            tx = Transaction(
                company_id=user.company_id,
                account_id=account.id,
                date=date,
                type=kind,
                amount=value,
                is_active=True,
                idempotency_key=key,
            )
            db.add(tx)
            try:
                db.commit()
            except IntegrityError:
                # Carrera: otra petición con la misma llave se insertó primero.
                db.rollback()
                existing = find_existing()
                if existing is None:
                    raise Exception("No se pudo registrar el movimiento")
                return resolve(existing)

            return TransactionType(
                id=strawberry.ID(str(tx.id)),
                account_id=strawberry.ID(str(tx.account_id)),
                date=tx.date,
                type=tx.type,
                amount=money(tx.amount),
            )


schema = strawberry.Schema(query=Query, mutation=Mutation)
