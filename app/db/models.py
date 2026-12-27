"""The database tables. Rules the database can enforce by itself are written here."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {datetime: DateTime(timezone=True), list[str]: ARRAY(String(40))}


def new_id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def owner(**kwargs) -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("users.id", ondelete="CASCADE"), **kwargs)


def created() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


# ---------- people ----------


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "is_eval OR (email IS NOT NULL AND "
            "(password_hash IS NOT NULL OR google_id IS NOT NULL))",
            name="real_user_has_login",
        ),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )
    id: Mapped[uuid.UUID] = new_id()
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)
    # Google's permanent number for this person. Their email address can change, this cannot.
    google_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    is_eval: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = created()


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint("diet IN ('veg', 'jain', 'eggetarian', 'nonveg')", name="diet"),
        CheckConstraint("default_budget > 0", name="budget_positive"),
    )
    user_id: Mapped[uuid.UUID] = owner(primary_key=True)
    diet: Mapped[str] = mapped_column(String(12))
    allergens: Mapped[list[str]]
    # Allergens our menu data does not track. We must warn about these, never ignore them.
    unverified_allergens: Mapped[list[str]]
    city: Mapped[str] = mapped_column(String(40))
    address_text: Mapped[str | None] = mapped_column(String(300))
    lat: Mapped[float]
    lng: Mapped[float]
    default_budget: Mapped[int | None]


class AuthToken(Base):
    __tablename__ = "auth_tokens"
    # "new": signed in with Google but no food rules yet, so it opens nothing else.
    __table_args__ = (
        CheckConstraint("kind IN ('web', 'mcp', 'eval', 'internal', 'new')", name="kind"),
    )
    id: Mapped[uuid.UUID] = new_id()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = owner(index=True)
    kind: Mapped[str] = mapped_column(String(10))
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()


# ---------- food ----------


class Restaurant(Base):
    __tablename__ = "restaurants"
    __table_args__ = (Index(None, "city", "is_open"),)
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(40))
    cuisine: Mapped[str] = mapped_column(String(40))
    # UNTRUSTED: some rows contain prompt injections. Never send this to an AI model.
    description: Mapped[str] = mapped_column(Text)
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str] = mapped_column(String(20))
    is_open: Mapped[bool]
    price_band: Mapped[int] = mapped_column(SmallInteger)


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="veg_type"),
        CheckConstraint("spice_level BETWEEN 0 AND 5", name="spice_level"),
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint("prep_minutes > 0", name="prep_positive"),
    )
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    veg_type: Mapped[str] = mapped_column(String(8))
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int] = mapped_column(SmallInteger)
    allergens: Mapped[list[str]]
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


# ---------- ordering ----------


class Cart(Base):
    __tablename__ = "carts"
    id: Mapped[uuid.UUID] = new_id()
    user_id: Mapped[uuid.UUID] = owner(unique=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    version: Mapped[int] = mapped_column(default=1)


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)
    cart_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("carts.id", ondelete="CASCADE"), primary_key=True
    )
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]


class Confirmation(Base):
    """Proof that this exact cart was previewed. Only a hash of the ID is stored."""

    __tablename__ = "confirmations"
    __table_args__ = (CheckConstraint("stage IN (1, 2)", name="stage"),)
    id: Mapped[uuid.UUID] = new_id()
    id_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = owner(index=True)
    cart_fingerprint: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    total: Mapped[int]
    stage: Mapped[int] = mapped_column(SmallInteger, default=1)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    invalidated_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (Index(None, "user_id", "placed_at"),)
    id: Mapped[uuid.UUID] = new_id()
    user_id: Mapped[uuid.UUID] = owner()
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    # Required and unique: no order without a confirmation, and never two from one.
    confirmation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("confirmations.id"), unique=True)
    total: Mapped[int]
    address: Mapped[str] = mapped_column(String(300))
    eta_minutes: Mapped[int]
    placed_at: Mapped[datetime] = created()
    cancelled_at: Mapped[datetime | None]


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True
    )
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    unit_price: Mapped[int]
    quantity: Mapped[int]


class GroupOrder(Base):
    """Friends who fill the host's cart together. Deleted when the host orders."""

    __tablename__ = "group_orders"
    id: Mapped[uuid.UUID] = new_id()
    host_id: Mapped[uuid.UUID] = owner(unique=True)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = created()


class GroupMember(Base):
    """The host is a member too. The primary key keeps everyone in at most one group."""

    __tablename__ = "group_members"
    user_id: Mapped[uuid.UUID] = owner(primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_orders.id", ondelete="CASCADE"), index=True
    )
    joined_at: Mapped[datetime] = created()


# ---------- Genie and audit ----------


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[uuid.UUID] = new_id()
    user_id: Mapped[uuid.UUID] = owner(index=True)
    stated_limits: Mapped[dict] = mapped_column(JSONB, default=dict)
    pending_confirmation: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (UniqueConstraint("session_id", "position"),)
    id: Mapped[uuid.UUID] = new_id()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE")
    )
    position: Mapped[int]
    role: Mapped[str] = mapped_column(String(12))
    content: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


class ToolCall(Base):
    __tablename__ = "tool_calls"
    __table_args__ = (Index(None, "user_id", "created_at"),)
    id: Mapped[uuid.UUID] = new_id()
    user_id: Mapped[uuid.UUID] = owner()
    tool: Mapped[str] = mapped_column(String(40))
    outcome: Mapped[str] = mapped_column(String(40))
    duration_ms: Mapped[int]
    created_at: Mapped[datetime] = created()


# ---------- the app itself ----------


class Tally(Base):
    """A shared count for one stretch of time, such as today's AI bill."""

    __tablename__ = "tallies"
    name: Mapped[str] = mapped_column(String(80), primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(primary_key=True)
    amount: Mapped[float]
