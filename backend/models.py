"""Database tables (SQLAlchemy ORM). Normalised to third normal form."""
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base

Money = Numeric(12, 2, asdecimal=False)


class Customer(Base):
    __tablename__ = "customers"

    customer_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    woo_customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_name: Mapped[str] = mapped_column(String(100), default="")
    last_name: Mapped[str] = mapped_column(String(100), default="")
    city: Mapped[str] = mapped_column(String(100), default="")
    region: Mapped[str] = mapped_column(String(100), default="Unknown")
    country: Mapped[str] = mapped_column(String(10), default="")
    first_purchase_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    orders: Mapped[list["Order"]] = relationship(back_populates="customer")


class Product(Base):
    __tablename__ = "products"

    product_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    woo_product_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(100), default="Uncategorised", index=True)
    unit_price: Mapped[float] = mapped_column(Money, default=0)


class Order(Base):
    __tablename__ = "orders"

    # WooCommerce order ID. Using it as the primary key makes webhooks idempotent:
    # the same order delivered twice updates one row instead of creating two.
    order_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    order_date: Mapped[datetime] = mapped_column(DateTime, index=True)  # store-local time
    status: Mapped[str] = mapped_column(String(30), index=True)
    region: Mapped[str] = mapped_column(String(100), default="Unknown")
    total: Mapped[float] = mapped_column(Money, default=0)
    source: Mapped[str] = mapped_column(String(20), default="webhook")  # webhook | sync | seed
    received_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    customer: Mapped[Customer] = relationship(back_populates="orders")
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"

    item_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Money)
    line_total: Mapped[float] = mapped_column(Money)

    order: Mapped[Order] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class CustomerSegment(Base):
    __tablename__ = "customer_segments"

    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.customer_id"), primary_key=True)
    recency: Mapped[int] = mapped_column(Integer)         # days since last order
    frequency: Mapped[int] = mapped_column(Integer)       # number of orders
    monetary: Mapped[float] = mapped_column(Money)        # total spent
    cluster_id: Mapped[int] = mapped_column(Integer)
    segment_label: Mapped[str] = mapped_column(String(50), index=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime)


class Forecast(Base):
    __tablename__ = "forecasts"
    __table_args__ = (UniqueConstraint("category", "period"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(100), index=True)
    period: Mapped[date] = mapped_column(Date)            # Monday that starts the forecast week
    predicted: Mapped[float] = mapped_column(Money)
    lower_bound: Mapped[float] = mapped_column(Money)
    upper_bound: Mapped[float] = mapped_column(Money)
    model: Mapped[str] = mapped_column(String(30))
    mape: Mapped[float | None] = mapped_column(Numeric(10, 3, asdecimal=False), nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime)


class ModelMetric(Base):
    """Evaluation results of the latest model runs (silhouette, MAPE, RMSE, ...)."""
    __tablename__ = "model_metrics"
    __table_args__ = (UniqueConstraint("kind", "key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))         # segmentation | forecast
    key: Mapped[str] = mapped_column(String(100))         # "latest" or the category name
    payload: Mapped[dict] = mapped_column(JSON)
    computed_at: Mapped[datetime] = mapped_column(DateTime)


class AdminUser(Base):
    __tablename__ = "admin_users"

    admin_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(100))  # bcrypt hash, never plain text
    last_login: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Report(Base):
    __tablename__ = "reports"

    report_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_type: Mapped[str] = mapped_column(String(20))  # daily | weekly | monthly | custom
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    pdf_path: Mapped[str] = mapped_column(String(300))
    xlsx_path: Mapped[str] = mapped_column(String(300))
    data: Mapped[dict] = mapped_column(JSON)              # the figures shown on screen
    created_by: Mapped[int | None] = mapped_column(ForeignKey("admin_users.admin_id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class WebhookEvent(Base):
    """Log of every webhook delivery, accepted or rejected."""
    __tablename__ = "webhook_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    topic: Mapped[str] = mapped_column(String(50), default="")
    order_id: Mapped[str] = mapped_column(String(40), default="")
    outcome: Mapped[str] = mapped_column(String(20))      # created | updated | rejected | error
    detail: Mapped[str] = mapped_column(Text, default="")


class AppState(Base):
    """Small key/value store, e.g. the time of the last WooCommerce sync."""
    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
