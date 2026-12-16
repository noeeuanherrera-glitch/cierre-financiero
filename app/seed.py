import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.models import Account, Company, Permission, Role, Transaction, User
from app.security import hash_password

DEMO_PASSWORD = "Demo1234!"

ALL_PERMS = ["accounts.read", "transactions.read", "transactions.write"]


def seed_if_empty(db) -> bool:
    """Carga la semilla SOLO si no hay datos. Devuelve True si sembró."""
    if db.execute(select(Company.id).limit(1)).first() is not None:
        return False
    if db.execute(select(User.id).limit(1)).first() is not None:
        return False

    company_a = Company(name="A")
    company_b = Company(name="B")
    db.add_all([company_a, company_b])

    perms = {code: Permission(code=code) for code in ALL_PERMS}
    db.add_all(perms.values())

    admin = Role(name="Administrador", permissions=[perms[c] for c in ALL_PERMS])
    consulta = Role(
        name="Consulta",
        permissions=[perms["accounts.read"], perms["transactions.read"]],
    )
    db.add_all([admin, consulta])
    db.flush()

    pwd = hash_password(DEMO_PASSWORD)
    db.add_all(
        [
            User(email="ana@empresa-a.test", name="Ana", password_hash=pwd,
                 company_id=company_a.id, role_id=admin.id),
            User(email="carlos@empresa-a.test", name="Carlos", password_hash=pwd,
                 company_id=company_a.id, role_id=consulta.id),
            User(email="beatriz@empresa-b.test", name="Beatriz", password_hash=pwd,
                 company_id=company_b.id, role_id=admin.id),
        ]
    )

    banco = Account(company_id=company_a.id, name="Banco", base_balance=Decimal("1000.00"), is_active=True)
    caja = Account(company_id=company_a.id, name="Caja", base_balance=Decimal("100.00"), is_active=True)
    ahorro = Account(company_id=company_a.id, name="Ahorro", base_balance=Decimal("0.00"), is_active=True)
    cerrada = Account(company_id=company_a.id, name="Cerrada", base_balance=Decimal("300.00"), is_active=False)
    privada = Account(company_id=company_b.id, name="Privada", base_balance=Decimal("5000.00"), is_active=True)
    db.add_all([banco, caja, ahorro, cerrada, privada])
    db.flush()

    def tx(account, company, day, kind, amount, active=True):
        return Transaction(
            company_id=company.id,
            account_id=account.id,
            date=dt.date.fromisoformat(day),
            type=kind,
            amount=Decimal(amount),
            is_active=active,
        )

    db.add_all(
        [
            tx(banco, company_a, "2026-10-31", "INCOME", "200.00"),
            tx(banco, company_a, "2026-11-01", "INCOME", "300.00"),
            tx(banco, company_a, "2026-11-02", "EXPENSE", "100.00"),
            tx(banco, company_a, "2026-11-03", "INCOME", "9999.00", active=False),
            tx(banco, company_a, "2026-11-04", "INCOME", "50.00"),
            tx(caja, company_a, "2026-11-02", "EXPENSE", "150.00"),
            tx(privada, company_b, "2026-11-02", "INCOME", "2500.00"),
        ]
    )
    db.commit()
    return True
