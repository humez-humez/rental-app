import os
from datetime import date, datetime, timedelta
from typing import Optional, List

from fastapi import FastAPI, Depends, HTTPException, UploadFile, File
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import (create_engine, Integer, String, Text, Date, DateTime, Numeric,
                        ForeignKey, UniqueConstraint, func, or_)
from sqlalchemy.orm import sessionmaker, DeclarativeBase, Mapped, mapped_column, relationship

from passlib.hash import bcrypt
from email_validator import validate_email, EmailNotValidError
import smtplib
from email.message import EmailMessage
import jwt

# ===== ENV / DB =====
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://user:pass@db:5432/rental")
engine = create_engine(DATABASE_URL, echo=False, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

JWT_SECRET = os.getenv("JWT_SECRET","supersecret")
JWT_EXPIRES_MIN = int(os.getenv("JWT_EXPIRES_MIN","120"))

SMTP_HOST = os.getenv("SMTP_HOST")
SMTP_PORT = int(os.getenv("SMTP_PORT","587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASS = os.getenv("SMTP_PASS")
FROM_EMAIL = os.getenv("FROM_EMAIL", SMTP_USER or "no-reply@example.com")

def send_email(to_email: str, subject: str, body: str):
    if not SMTP_HOST:
        print(f"[DEV] Email to {to_email}: {subject}\n{body}")
        return True
    msg = EmailMessage()
    msg["From"] = FROM_EMAIL
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as s:
        s.starttls()
        if SMTP_USER:
            s.login(SMTP_USER, SMTP_PASS)
        s.send_message(msg)
    return True

def send_sms(to_number: str, text: str):
    print(f"[DEV] SMS to {to_number}: {text}")
    return True

# ===== DB MODELS =====
class Base(DeclarativeBase): pass

class AppUser(Base):
    __tablename__ = "app_user"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    full_name: Mapped[Optional[str]] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="tenant")  # owner|tenant|manager
    phone: Mapped[Optional[str]] = mapped_column(String(32))
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class Property(Base):
    __tablename__ = "property"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    address: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    owner = relationship("AppUser")

class Lease(Base):
    __tablename__ = "lease"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("property.id", ondelete="CASCADE"))
    tenant_id: Mapped[Optional[int]] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[Optional[date]] = mapped_column(Date)
    rent_amount: Mapped[float] = mapped_column(Numeric(12,2), nullable=False)
    media_advance: Mapped[float] = mapped_column(Numeric(12,2), nullable=False, default=0)
    due_day: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")

class Charge(Base):
    __tablename__ = "charge"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lease_id: Mapped[int] = mapped_column(ForeignKey("lease.id", ondelete="CASCADE"))
    period_month: Mapped[int] = mapped_column(Integer, nullable=False)
    period_year: Mapped[int] = mapped_column(Integer, nullable=False)
    rent_amount: Mapped[float] = mapped_column(Numeric(12,2), nullable=False)
    media_advance: Mapped[float] = mapped_column(Numeric(12,2), nullable=False, default=0)
    other_fees: Mapped[float] = mapped_column(Numeric(12,2), nullable=False, default=0)
    total_due: Mapped[float] = mapped_column(Numeric(12,2), nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="unpaid")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    __table_args__ = (UniqueConstraint("lease_id","period_month","period_year", name="uq_lease_period"),)

class Payment(Base):
    __tablename__ = "payment"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    charge_id: Mapped[int] = mapped_column(ForeignKey("charge.id", ondelete="CASCADE"))
    amount: Mapped[float] = mapped_column(Numeric(12,2), nullable=False)
    paid_at: Mapped[date] = mapped_column(Date, nullable=False)
    method: Mapped[Optional[str]] = mapped_column(String(50))
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class PaymentProof(Base):
    __tablename__ = "payment_proof"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    charge_id: Mapped[int] = mapped_column(ForeignKey("charge.id", ondelete="CASCADE"))
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_by: Mapped[Optional[int]] = mapped_column(ForeignKey("app_user.id"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

# ===== APP / DB =====
app = FastAPI(title="Rental Settlement API")
from fastapi.middleware.cors import CORSMiddleware
import os, json

origins_env = os.getenv("CORS_ORIGINS", "")
try:
    origins = json.loads(origins_env) if origins_env else ["*"]
except Exception:
    origins = [o.strip() for o in origins_env.split(",") if o.strip()] or ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBearer()

def init_db(): Base.metadata.create_all(engine)
@app.on_event("startup")
def on_startup(): init_db()

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

# ===== AUTH helpers =====
def make_hash(pw: str) -> str: return bcrypt.hash(pw)
def verify_hash(pw: str, ph: str) -> bool: return bcrypt.verify(pw, ph)

def create_token(sub: str, role: str):
    now = datetime.utcnow()
    payload = {"sub": sub, "role": role, "iat": int(now.timestamp()),
               "exp": int((now+timedelta(minutes=JWT_EXPIRES_MIN)).timestamp())}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def decode_token(token: str):
    return jwt.decode(token, JWT_SECRET, algorithms=["HS256"])

def current_user(creds: HTTPAuthorizationCredentials = Depends(security), db=Depends(get_db)) -> AppUser:
    try:
        data = decode_token(creds.credentials)
    except Exception:
        raise HTTPException(401, "Invalid token")
    user = db.get(AppUser, int(data["sub"]))
    if not user: raise HTTPException(401, "User not found")
    return user

def require_role(*roles):
    def dep(user: AppUser = Depends(current_user)):
        if user.role not in roles: raise HTTPException(403, "Forbidden")
        return user
    return dep

# ===== SCHEMAS =====
class RegisterIn(BaseModel):
    email: str; full_name: Optional[str] = None; password: str; role: str = "tenant"; phone: Optional[str] = None
class LoginIn(BaseModel):
    email: str; password: str

class PropertyIn(BaseModel):
    owner_id: int; name: str; address: Optional[str] = None
class PropertyOut(PropertyIn):
    id: int
    class Config: from_attributes = True

class LeaseIn(BaseModel):
    property_id: int; tenant_id: Optional[int] = None; start_date: date; end_date: Optional[date] = None
    rent_amount: float; media_advance: float = 0; due_day: int = 10
class LeaseOut(LeaseIn):
    id: int; status: str
    class Config: from_attributes = True

class ChargeOut(BaseModel):
    id: int; lease_id: int; period_month: int; period_year: int; rent_amount: float
    media_advance: float; other_fees: float; total_due: float; due_date: date; status: str
    class Config: from_attributes = True

class PaymentIn(BaseModel):
    amount: float; paid_at: date; method: Optional[str] = None

# ===== ROOT =====
@app.get("/")
def root(): return {"ok": True, "msg": "API działa"}

# ===== AUTH =====
@app.post("/auth/register")
def register(payload: RegisterIn, db=Depends(get_db)):
    try: validate_email(payload.email)
    except EmailNotValidError: raise HTTPException(400, "Invalid email")
    if payload.role not in ("owner","tenant","manager"): raise HTTPException(400, "Invalid role")
    if db.query(AppUser).filter(AppUser.email==payload.email).first(): raise HTTPException(409, "Email already registered")
    user = AppUser(email=payload.email, full_name=payload.full_name, role=payload.role,
                   phone=payload.phone, password_hash=make_hash(payload.password))
    db.add(user); db.commit(); return {"ok": True}

@app.post("/auth/login")
def login(payload: LoginIn, db=Depends(get_db)):
    user = db.query(AppUser).filter(AppUser.email==payload.email).first()
    if not user or not verify_hash(payload.password, user.password_hash): raise HTTPException(401, "Invalid credentials")
    token = create_token(str(user.id), user.role)
    return {"access_token": token, "role": user.role}

# ===== DOMAIN =====
@app.post("/properties", response_model=PropertyOut)
def create_property(payload: PropertyIn, db=Depends(get_db), user: AppUser = Depends(require_role('owner','manager'))):
    obj = Property(**payload.dict()); db.add(obj); db.commit(); db.refresh(obj); return obj

@app.post("/leases", response_model=LeaseOut)
def create_lease(payload: LeaseIn, db=Depends(get_db), user: AppUser = Depends(require_role('owner','manager'))):
    obj = Lease(**payload.dict(), status="active"); db.add(obj); db.commit(); db.refresh(obj); return obj

@app.post("/leases/{lease_id}/charges/generate", response_model=ChargeOut)
def generate_charge(lease_id: int, month: int | None = None, year: int | None = None, db=Depends(get_db), user: AppUser = Depends(require_role('owner','manager'))):
    lease: Lease | None = db.get(Lease, lease_id)
    if not lease or lease.status != "active": raise HTTPException(404, "Lease not found or inactive")
    today = date.today(); m = month or today.month; y = year or today.year
    due_day = max(1, min(28, lease.due_day)); due_date = date(y, m, due_day)
    total_due = float(lease.rent_amount) + float(lease.media_advance)
    exists = db.query(Charge).filter_by(lease_id=lease_id, period_month=m, period_year=y).first()
    if exists: return exists
    ch = Charge(lease_id=lease_id, period_month=m, period_year=y, rent_amount=lease.rent_amount,
                media_advance=lease.media_advance, other_fees=0, total_due=total_due, due_date=due_date, status="unpaid")
    db.add(ch); db.commit(); db.refresh(ch); return ch

@app.get("/charges", response_model=List[ChargeOut])
def list_charges(status: str | None = None, month: int | None = None, year: int | None = None, db=Depends(get_db), user: AppUser = Depends(current_user)):
    q = db.query(Charge)
    if status: q = q.filter(Charge.status == status)
    if month: q = q.filter(Charge.period_month == month)
    if year: q = q.filter(Charge.period_year == year)
    return q.order_by(Charge.due_date.desc()).all()

@app.post("/charges/{charge_id}/payments")
def add_payment(charge_id: int, payload: PaymentIn, db=Depends(get_db), user: AppUser = Depends(current_user)):
    charge = db.get(Charge, charge_id)
    if not charge: raise HTTPException(404, "Charge not found")
    pay = Payment(charge_id=charge_id, amount=payload.amount, paid_at=payload.paid_at, method=payload.method, created_by=user.id)
    db.add(pay); db.flush()
    total_paid = db.query(func.coalesce(func.sum(Payment.amount), 0)).filter(Payment.charge_id == charge_id).scalar() or 0
    if total_paid >= float(charge.total_due): charge.status = "paid"
    elif total_paid > 0: charge.status = "partially_paid"
    db.commit(); return {"ok": True, "new_status": charge.status, "paid_sum": float(total_paid)}

@app.post("/charges/{charge_id}/proofs")
def upload_proof(charge_id: int, file: UploadFile = File(...), user: AppUser = Depends(current_user), db=Depends(get_db)):
    filename = f"/tmp/{datetime.utcnow().timestamp()}_{file.filename}"
    with open(filename, "wb") as f: f.write(file.file.read())
    proof = PaymentProof(charge_id=charge_id, file_path=filename, uploaded_by=user.id)
    db.add(proof); db.commit(); return {"ok": True, "stored_at": filename}

def reminder_message(charge: Charge, tenant: AppUser) -> tuple[str,str]:
    subject = f"Należność za {charge.period_month:02d}/{charge.period_year} - termin {charge.due_date}"
    body = (f"Cześć {tenant.full_name or ''},\n\n"
            f"Przypomnienie o płatności za najem. Kwota: {float(charge.total_due):.2f} PLN.\n"
            f"Termin płatności: {charge.due_date}. Status: {charge.status}.\n\n"
            f"Jeśli już zapłacono, prosimy zignorować lub wgrać potwierdzenie.\n")
    return subject, body

@app.post("/jobs/send-reminders")
def send_reminders(db=Depends(get_db), user: AppUser = Depends(require_role('owner','manager'))):
    today = date.today()
    rows = db.query(Charge, Lease, AppUser).join(Lease, Charge.lease_id==Lease.id)\
        .join(AppUser, Lease.tenant_id==AppUser.id)\
        .filter(Lease.status=="active")\
        .filter(or_(Charge.due_date <= today, Charge.due_date == today + timedelta(days=3)))\
        .filter(Charge.status.in_(["unpaid","overdue","partially_paid"])).all()
    sent = 0
    for charge, lease, tenant in rows:
        subject, body = reminder_message(charge, tenant)
        if tenant.email: send_email(tenant.email, subject, body); sent += 1
        if tenant.phone: send_sms(tenant.phone, f"{subject}. Kwota: {float(charge.total_due):.2f} PLN")
        if charge.due_date < today and charge.status == "unpaid": charge.status = "overdue"
    db.commit(); return {"ok": True, "sent": sent}
