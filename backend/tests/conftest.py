from collections.abc import Generator
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import create_application
from app.models.user import UserAccount
from app.services.seed import seed_demo_data

TEST_JWT_SECRET = "test-only-hs256-jwt-signing-secret-32bytes-minimum"


def make_test_settings(**overrides) -> Settings:
    params = {
        "environment": "test",
        "auto_seed_demo_data": False,
        "rate_limit_requests": 500,
        "rate_limit_window_seconds": 60,
        "auth_enabled": True,
        "auth_jwt_secret": TEST_JWT_SECRET,
        "speciesnet_preload_on_startup": False,
        "megadescriptor_preload_on_startup": False,
    }
    params.update(overrides)
    return Settings(**params)


@pytest.fixture(autouse=True)
def _block_real_ml_model_downloads(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent ordinary unit/API tests from downloading SpeciesNet or MegaDescriptor weights.

    Tests explicitly marked ``@pytest.mark.ml_integration`` opt out of this guard.
    """
    if request.node.get_closest_marker("ml_integration") is not None:
        return

    # Never inherit Render/production startup preloading flags inside tests
    monkeypatch.setenv("SPECIESNET_PRELOAD_ON_STARTUP", "false")
    monkeypatch.setenv("MEGADESCRIPTOR_PRELOAD_ON_STARTUP", "false")

    from app.services.animal_detection import AnimalDetectionPipeline
    from app.services.megadescriptor import MegaDescriptorExtractor

    def _blocked_speciesnet_load(self) -> None:
        raise RuntimeError(
            "Real SpeciesNet/KaggleHub model loading is blocked in unit tests. "
            "Inject FakeAnimalDetectionPipeline or run with `-m ml_integration`."
        )

    def _blocked_megadescriptor_load(self) -> None:
        raise RuntimeError(
            "Real MegaDescriptor/Hugging Face model loading is blocked in unit tests. "
            "Inject FakeMegaDescriptorExtractor or run with `-m ml_integration`."
        )

    monkeypatch.setattr(AnimalDetectionPipeline, "ensure_loaded", _blocked_speciesnet_load)
    monkeypatch.setattr(MegaDescriptorExtractor, "ensure_loaded", _blocked_megadescriptor_load)


def make_test_token(
    settings: Settings,
    *,
    role: str = "admin",
    subject: str | None = None,
    email: str | None = None,
    display_name: str | None = None,
    user_id: uuid.UUID | None = None,
) -> str:
    norm_role = role.strip().lower()
    return create_access_token(
        subject=subject or f"test-{norm_role}@wicps.test",
        email=email or f"test-{norm_role}@wicps.test",
        display_name=display_name or f"Test {norm_role.title()}",
        role=norm_role,
        settings=settings,
        user_id=user_id,
    )


def auth_headers(
    settings: Settings,
    *,
    role: str = "admin",
    subject: str | None = None,
    email: str | None = None,
    display_name: str | None = None,
) -> dict[str, str]:
    token = make_test_token(
        settings,
        role=role,
        subject=subject,
        email=email,
        display_name=display_name,
    )
    return {"Authorization": f"Bearer {token}"}


def make_test_user(
    db_session: Session,
    *,
    role: str = "operator",
    user_id: uuid.UUID | None = None,
    email: str | None = None,
    username: str | None = None,
    display_name: str | None = None,
    is_active: bool = True,
) -> UserAccount:
    """Create, persist, and flush a valid UserAccount row for FK-enforced tests."""
    uid = user_id or uuid.uuid4()
    norm_role = role.strip().lower()
    suffix = uid.hex[:12]
    uname = username or f"{norm_role}_{suffix}"
    user = UserAccount(
        id=uid,
        email=email or f"{uname}@wicps.test",
        username=uname,
        display_name=display_name or f"Test {norm_role.title()} {suffix[:6]}",
        role=norm_role,
        password_hash="!test-only-disabled-password-hash",
        is_active=is_active,
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture(scope="session")
def test_engine():
    test_db_url = os.environ.get("TEST_DATABASE_URL")
    if test_db_url:
        engine = create_engine(test_db_url, pool_pre_ping=True, future=True)
    else:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    Base.metadata.create_all(bind=engine)
    yield engine
    if engine.dialect.name == "sqlite":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            try:
                Base.metadata.drop_all(bind=conn)
            finally:
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    else:
        with engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                quoted_name = conn.dialect.identifier_preparer.quote(table.name)
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {quoted_name} CASCADE")
    engine.dispose()


@pytest.fixture()
def db_session(test_engine) -> Generator[Session, None, None]:
    TestingSessionLocal = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    # Clean all tables before each test for deterministic isolation
    if test_engine.dialect.name == "sqlite":
        with test_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            try:
                for table in reversed(Base.metadata.sorted_tables):
                    conn.execute(table.delete())
            finally:
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    else:
        with TestingSessionLocal() as cleanup:
            for table in reversed(Base.metadata.sorted_tables):
                cleanup.execute(table.delete())
            cleanup.commit()

    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def test_settings() -> Settings:
    return make_test_settings()


@pytest.fixture(name="auth_headers")
def _auth_headers_fixture(test_settings: Settings) -> dict[str, str]:
    """Provide authenticated admin Bearer headers as a pytest fixture without shadowing the helper."""
    return auth_headers(test_settings, role="admin")


def _build_isolated_test_client(
    db_session: Session,
    test_settings: Settings,
    *,
    role: str | None = None,
) -> Generator[TestClient, None, None]:
    app = create_application(test_settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        if role is not None:
            tc.headers.update(auth_headers(test_settings, role=role))
        yield tc
    app.dependency_overrides.clear()


@pytest.fixture()
def anon_client(db_session: Session, test_settings: Settings) -> Generator[TestClient, None, None]:
    yield from _build_isolated_test_client(db_session, test_settings, role=None)


@pytest.fixture()
def client(db_session: Session, test_settings: Settings) -> Generator[TestClient, None, None]:
    yield from _build_isolated_test_client(db_session, test_settings, role="admin")


@pytest.fixture()
def operator_client(
    db_session: Session, test_settings: Settings
) -> Generator[TestClient, None, None]:
    yield from _build_isolated_test_client(db_session, test_settings, role="operator")


@pytest.fixture()
def reviewer_client(
    db_session: Session, test_settings: Settings
) -> Generator[TestClient, None, None]:
    yield from _build_isolated_test_client(db_session, test_settings, role="reviewer")


@pytest.fixture()
def seeded_client(client: TestClient, db_session: Session) -> TestClient:
    seed_demo_data(db_session)
    return client
