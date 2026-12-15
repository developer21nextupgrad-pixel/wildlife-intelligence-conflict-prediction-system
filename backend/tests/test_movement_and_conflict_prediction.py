"""FastAPI + SQLAlchemy integration tests for Individual Animal Movement Intelligence
and Explainable Human-Wildlife Conflict Prediction (24h / 48h / 72h).

Run in the project's Python virtualenv:
    backend/.venv312/Scripts/python.exe -m pytest backend/tests/test_movement_and_conflict_prediction.py -q
"""

from datetime import datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.database import is_postgres_backend
from app.models import (
    AnimalEmbedding,
    AnimalIdentity,
    Incident,
    Patrol,
    PatrolRecommendationAction,
    ReidMatch,
    RiskZone,
    Sighting,
    Village,
)
from app.services.spatial import make_point_geom, make_polygon_geom


def _create_animal_with_observations(db: Session) -> tuple[AnimalIdentity, uuid.UUID, uuid.UUID]:
    now = datetime.now(timezone.utc)
    ident = AnimalIdentity(
        animal_code=f"TIG-MOV-{uuid.uuid4().hex[:4].upper()}",
        species="Bengal Tiger",
        species_family="felidae",
        species_prefix="TIG",
        scientific_name="Panthera tigris",
        status="active",
        verification_status="confirmed",
        first_seen_at=now - timedelta(days=3),
        last_seen_at=now - timedelta(hours=2),
        total_sightings=2,
        reference_image_count=2,
    )
    db.add(ident)
    db.flush()

    # 2 confirmed embeddings across image & cctv + 1 cross-source duplicate sighting + 1 invalid coordinate
    is_pg = is_postgres_backend(db)
    dummy_vec = [0.01] * 768
    emb1 = AnimalEmbedding(
        source_type="image",
        animal_identity_id=ident.id,
        observed_at=now - timedelta(hours=30),
        location_name="Dudhwa North Trail",
        latitude=28.485,
        longitude=80.580,
        source_dedup_key=f"dedup-1-{ident.id}",
        crop_object_key="crops/test1.jpg",
        species="Bengal Tiger",
        model_name="megadescriptor-test",
        model_version="v1-test",
        embedding=dummy_vec,
        is_reference=True,
    )
    sighting_dup = Sighting(
        sighting_code=f"SGT-DUP-{uuid.uuid4().hex[:5].upper()}",
        species="Bengal Tiger",
        timestamp=now - timedelta(hours=30),
        latitude=28.485,
        longitude=80.580,
        geom=make_point_geom(28.485, 80.580, is_pg),
        location_name="Dudhwa North Trail",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        observation_details="Duplicate field entry of same camera-trap event.",
        observer_name="Beat Guard",
        observer_role="Forest Guard",
        verified_by_forest_guard=True,
        animal_identity_id=ident.id,
        external_ref_key=f"dedup-1-{ident.id}",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO Reviewer",
        verified_at=now,
        original_source="Field Patrol Log",
        gps_valid=True,
    )
    emb2 = AnimalEmbedding(
        source_type="cctv",
        animal_identity_id=ident.id,
        observed_at=now - timedelta(hours=12),
        location_name="Katarniaghat Corridor Cam-2",
        latitude=28.515,
        longitude=80.605,
        source_dedup_key=f"dedup-2-{ident.id}",
        crop_object_key="crops/test2.jpg",
        species="Bengal Tiger",
        model_name="megadescriptor-test",
        model_version="v1-test",
        embedding=dummy_vec,
        is_reference=True,
    )
    emb_invalid = AnimalEmbedding(
        source_type="video",
        animal_identity_id=ident.id,
        observed_at=now - timedelta(hours=8),
        location_name="Missing GPS Upload",
        latitude=0.0,
        longitude=0.0,
        crop_object_key="crops/test_invalid.jpg",
        species="Bengal Tiger",
        model_name="megadescriptor-test",
        model_version="v1-test",
        embedding=dummy_vec,
        is_reference=False,
    )
    emb_provisional = AnimalEmbedding(
        source_type="video",
        animal_identity_id=ident.id,
        observed_at=now - timedelta(hours=4),
        location_name="Buffer Canal Camera",
        latitude=28.532,
        longitude=80.618,
        crop_object_key="crops/test_prov.jpg",
        species="Bengal Tiger",
        model_name="megadescriptor-test",
        model_version="v1-test",
        embedding=dummy_vec,
        is_reference=False,
    )
    emb_rejected = AnimalEmbedding(
        source_type="image",
        animal_identity_id=ident.id,
        observed_at=now - timedelta(hours=2),
        location_name="False Positive Crop",
        latitude=28.900,
        longitude=80.900,
        crop_object_key="crops/test_rej.jpg",
        species="Bengal Tiger",
        model_name="megadescriptor-test",
        model_version="v1-test",
        embedding=dummy_vec,
        is_reference=False,
    )
    db.add_all([emb1, sighting_dup, emb2, emb_invalid, emb_provisional, emb_rejected])
    db.flush()

    m1 = ReidMatch(
        embedding_id=emb1.id,
        source_type="image",
        species="Bengal Tiger",
        matched_animal_id=ident.id,
        similarity_score=0.93,
        decision="auto_matched",
        review_status="confirmed",
        observed_at=emb1.observed_at,
        model_version="v1-test",
    )
    m2 = ReidMatch(
        embedding_id=emb2.id,
        source_type="cctv",
        species="Bengal Tiger",
        matched_animal_id=ident.id,
        similarity_score=0.91,
        decision="auto_matched",
        review_status="confirmed",
        observed_at=emb2.observed_at,
        model_version="v1-test",
    )
    m_prov = ReidMatch(
        embedding_id=emb_provisional.id,
        source_type="video",
        species="Bengal Tiger",
        matched_animal_id=ident.id,
        similarity_score=0.68,
        decision="needs_review",
        review_status="pending",
        observed_at=emb_provisional.observed_at,
        model_version="v1-test",
    )
    m_rej = ReidMatch(
        embedding_id=emb_rejected.id,
        source_type="image",
        species="Bengal Tiger",
        matched_animal_id=ident.id,
        similarity_score=0.41,
        decision="needs_review",
        review_status="rejected",
        observed_at=emb_rejected.observed_at,
        model_version="v1-test",
    )
    db.add_all([m1, m2, m_prov, m_rej])
    db.commit()
    return ident, emb_provisional.id, emb_rejected.id


def test_movement_intelligence_separates_confirmed_provisional_and_rejected(
    client: TestClient,
    db_session: Session,
    auth_headers: dict[str, str],
) -> None:
    ident, prov_emb_id, rej_emb_id = _create_animal_with_observations(db_session)

    res = client.get(
        f"/api/v1/animal-intelligence/animals/{ident.id}/movement",
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()

    assert body["animal_code"] == ident.animal_code
    assert body["confirmed_mapped_count"] == 2
    assert body["provisional_mapped_count"] == 1
    assert body["rejected_or_uncertain_excluded_count"] == 1
    assert body["invalid_coordinates_excluded_count"] >= 1
    assert body["deduplicated_events_count"] >= 1
    assert body["insufficient_observations"] is False
    assert "not verified GPS tracking" in body["route_label"]
    assert len(body["trajectory_segments"]) == 1

    # Confirmed trajectory must NOT contain the provisional or rejected observations
    confirmed_ids = {p["observation_id"] for p in body["confirmed_points"]}
    provisional_ids = {p["observation_id"] for p in body["provisional_points"]}
    assert f"emb:{prov_emb_id}" not in confirmed_ids
    assert f"emb:{prov_emb_id}" in provisional_ids
    assert f"emb:{rej_emb_id}" not in confirmed_ids
    assert f"emb:{rej_emb_id}" not in provisional_ids


def test_movement_observations_endpoint_requires_auth_and_paginates(
    anon_client: TestClient,
    db_session: Session,
    auth_headers: dict[str, str],
) -> None:
    unauth = anon_client.get("/api/v1/animal-intelligence/movement/observations")
    assert unauth.status_code == 401

    _create_animal_with_observations(db_session)
    res = anon_client.get(
        "/api/v1/animal-intelligence/movement/observations?page=1&page_size=10",
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["total"] >= 2
    assert data["page"] == 1


def test_conflict_prediction_horizons_empty_state_and_patrol_recommendation_audit(
    anon_client: TestClient,
    db_session: Session,
    auth_headers: dict[str, str],
) -> None:
    # Auth protection check
    unauth = anon_client.get("/api/v1/conflict-prediction/forecast?horizon_hours=24")
    assert unauth.status_code == 401

    # Empty state for unmatched species must NOT fabricate risk zones
    empty_res = anon_client.get(
        "/api/v1/conflict-prediction/forecast?horizon_hours=24&species=UnmatchedSpeciesXYZ",
        headers=auth_headers,
    )
    assert empty_res.status_code == 200
    empty_body = empty_res.json()
    assert empty_body["risk_zones"] == []
    assert empty_body["weather_data_available"] is False
    assert empty_body["is_heuristic_score"] is True
    assert empty_body["empty_state_reason"] is not None

    # Seed real verified village, historical incidents, and confirmed sighting satisfying Phase 4 governance
    now = datetime.now(timezone.utc)
    is_pg = is_postgres_backend(db_session)
    v = Village(
        name="Dudhwa Fringe Settlement",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        population=1800,
        households=360,
        forest_distance_km=1.1,
        latitude=28.486,
        longitude=80.583,
        geom=make_point_geom(28.486, 80.583, is_pg),
        risk_level="High",
        risk_score=74,
        active_solar_fence=True,
        fence_status="Maintenance Required",
        assigned_rrt="Dudhwa RRT Alpha",
        emergency_contact="+91-0000000000",
    )
    db_session.add(v)
    db_session.flush()

    inc1 = Incident(
        incident_code=f"INC-CP-{uuid.uuid4().hex[:5].upper()}",
        species="Asian Elephant",
        date_time=now - timedelta(days=2),
        latitude=28.485,
        longitude=80.582,
        geom=make_point_geom(28.485, 80.582, is_pg),
        village_id=v.id,
        village=v.name,
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        incident_type="Crop Depredation",
        severity="High",
        status="Verified",
        description="Herd entered paddy edge.",
        reported_by="Range Forest Officer",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO Reviewer",
        verified_at=now,
        original_source="Dudhwa Historical Register",
        gps_valid=True,
        submitted_by="Field Desk",
        submitted_at=now,
    )
    s1 = Sighting(
        sighting_code=f"SGT-CP-{uuid.uuid4().hex[:5].upper()}",
        species="Asian Elephant",
        timestamp=now - timedelta(hours=6),
        latitude=28.487,
        longitude=80.584,
        geom=make_point_geom(28.487, 80.584, is_pg),
        location_name="Dudhwa Fringe Canal",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        herd_size=4,
        movement_direction="East",
        behavior="Foraging",
        observation_details="Herd observed crossing fringe canal toward paddy boundary.",
        observer_name="Beat Guard",
        observer_role="Forest Guard",
        verified_by_forest_guard=True,
        village_id=v.id,
        observation_source="field_patrol",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO Reviewer",
        verified_at=now,
        original_source="Patrol GPS Log",
        gps_valid=True,
        submitted_by="Field Desk",
        submitted_at=now,
    )
    db_session.add_all([inc1, s1])
    db_session.commit()

    # Check 24h, 48h, 72h forecasts return explainable scored zones
    scores_by_horizon: dict[int, float] = {}
    zone_id = None
    for h in (24, 48, 72):
        f_res = anon_client.get(
            f"/api/v1/conflict-prediction/forecast?horizon_hours={h}&species=Asian%20Elephant",
            headers=auth_headers,
        )
        assert f_res.status_code == 200, f_res.text
        f_body = f_res.json()
        assert len(f_body["risk_zones"]) >= 1
        top_zone = f_body["risk_zones"][0]
        assert top_zone["is_heuristic_score"] is True
        assert top_zone["calibrated_probability"] is None
        assert len(top_zone["contributing_factors"]) >= 1
        scores_by_horizon[h] = top_zone["risk_score"]
        zone_id = top_zone["zone_id"]

    assert zone_id is not None

    # Risk zone detail endpoint with 24h/48h/72h comparison
    detail_res = anon_client.get(
        f"/api/v1/conflict-prediction/risk-zones/{zone_id}?horizon_hours=24&species=Asian%20Elephant",
        headers=auth_headers,
    )
    assert detail_res.status_code == 200, detail_res.text
    assert len(detail_res.json()["horizon_comparison"]) == 3

    # Patrol recommendations + officer acknowledge does NOT mutate patrols or incidents
    patrols_before = db_session.query(Patrol).count()
    incidents_before = db_session.query(Incident).count()

    rec_res = anon_client.get(
        "/api/v1/conflict-prediction/patrol-recommendations?horizon_hours=24&species=Asian%20Elephant",
        headers=auth_headers,
    )
    assert rec_res.status_code == 200, rec_res.text
    rec_items = rec_res.json()["items"]
    assert len(rec_items) >= 1
    first_rec = rec_items[0]
    assert first_rec["status"] == "pending"

    act_res = anon_client.post(
        f"/api/v1/conflict-prediction/patrol-recommendations/{first_rec['recommendation_key']}/action",
        json={
            "action": "acknowledge",
            "zone_id": first_rec["zone_id"],
            "zone_name": first_rec["zone_name"],
            "horizon_hours": 24,
            "species": first_rec["dominant_species"],
            "risk_score": first_rec["risk_score"],
            "risk_category": first_rec["risk_category"],
            "reason": "Assigned to beat briefing",
        },
        headers=auth_headers,
    )
    assert act_res.status_code == 201, act_res.text
    act_body = act_res.json()
    assert act_body["status"] == "acknowledged"
    assert act_body["patrol_table_modified"] is False
    assert act_body["incident_table_modified"] is False

    assert db_session.query(Patrol).count() == patrols_before
    assert db_session.query(Incident).count() == incidents_before
    assert db_session.query(PatrolRecommendationAction).count() >= 1


def test_migration_0011_uuid_fk_matches_users_id():
    """Ensure PatrolRecommendationAction and Alembic 0011 match users.id native PostgreSQL UUID."""
    import importlib.util
    from pathlib import Path

    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable

    from app.models.base import GUID
    from app.models.user import UserAccount

    pg_dialect = postgresql.dialect()

    # 1. SQLAlchemy model column types & FK match users.id
    user_id_col = UserAccount.__table__.c.id
    action_id_col = PatrolRecommendationAction.__table__.c.id
    acted_by_col = PatrolRecommendationAction.__table__.c.acted_by_user_id

    assert isinstance(user_id_col.type, GUID)
    assert isinstance(action_id_col.type, GUID)
    assert isinstance(acted_by_col.type, GUID)

    assert user_id_col.type.compile(dialect=pg_dialect) == "UUID"
    assert action_id_col.type.compile(dialect=pg_dialect) == "UUID"
    assert acted_by_col.type.compile(dialect=pg_dialect) == "UUID"

    fks = list(acted_by_col.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "users.id"
    assert (fks[0].ondelete or "").upper() == "SET NULL"

    ddl = str(CreateTable(PatrolRecommendationAction.__table__).compile(dialect=pg_dialect))
    assert "id UUID NOT NULL" in ddl
    assert "acted_by_user_id UUID" in ddl
    assert "REFERENCES users (id) ON DELETE SET NULL" in ddl
    assert "VARCHAR(36)" not in ddl

    # 2. Verify Alembic migration 0011 captures identical PostgreSQL UUID DDL for create_table
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0011_movement_conflict.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0011", mig_path)
    assert spec and spec.loader
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    assert mig.revision == "0011_movement_conflict"
    assert len(mig.revision) <= 32
    assert mig.down_revision == "0010_unified_animal_identity"

    captured_tables = []

    class _FakeInspector:
        def get_table_names(self):
            return ["users", "animal_embeddings", "reid_matches", "sightings", "incidents"]

        def get_columns(self, table_name):
            return []

        def get_indexes(self, table_name):
            return []

    class _FakeBind:
        dialect = pg_dialect

        def execute(self, *_args, **_kwargs):
            class _Res:
                def first(self):
                    return None

            return _Res()

    orig_get_bind = mig.op.get_bind
    orig_create_table = mig.op.create_table
    orig_create_index = mig.op.create_index
    orig_inspect = mig.inspect
    try:
        mig.op.get_bind = lambda: _FakeBind()
        mig.inspect = lambda _bind: _FakeInspector()
        mig.op.create_index = lambda *a, **kw: None

        def _capture_create_table(name, *columns, **kwargs):
            import sqlalchemy as sa

            md = sa.MetaData()
            sa.Table("users", md, sa.Column("id", GUID(), primary_key=True))
            tbl = sa.Table(name, md, *columns, **kwargs)
            captured_tables.append(tbl)
            return tbl

        mig.op.create_table = _capture_create_table
        mig.upgrade()
    finally:
        mig.op.get_bind = orig_get_bind
        mig.op.create_table = orig_create_table
        mig.op.create_index = orig_create_index
        mig.inspect = orig_inspect

    assert len(captured_tables) == 1
    mig_ddl = str(CreateTable(captured_tables[0]).compile(dialect=pg_dialect))
    assert "id UUID NOT NULL" in mig_ddl
    assert "acted_by_user_id UUID" in mig_ddl
    assert "REFERENCES users (id) ON DELETE SET NULL" in mig_ddl
    assert "VARCHAR(36)" not in mig_ddl


def test_conflict_prediction_horizon_hours_query_validation(client, auth_headers):
    """Regression test: URL query strings ?horizon_hours=24|48|72 must parse as int without 422,
    while invalid values (12, 36, 96, non-int) must be rejected with HTTP 422 on all GET endpoints.
    """
    endpoints = [
        "/api/v1/conflict-prediction/forecast",
        "/api/v1/conflict-prediction/patrol-recommendations",
        "/api/v1/conflict-prediction/risk-zones",
    ]

    for endpoint in endpoints:
        # Omitted horizon_hours defaults cleanly to 24
        default_res = client.get(endpoint, headers=auth_headers)
        assert default_res.status_code == 200, f"{endpoint} default failed: {default_res.text}"
        assert default_res.json()["horizon_hours"] == 24

        # Valid explicit string query params: 24, 48, 72
        for valid_horizon in ("24", "48", "72"):
            extra = "&include_overlays=true" if endpoint.endswith("/forecast") else ""
            res = client.get(
                f"{endpoint}?horizon_hours={valid_horizon}{extra}",
                headers=auth_headers,
            )
            assert res.status_code == 200, (
                f"{endpoint}?horizon_hours={valid_horizon} failed with {res.status_code}: {res.text}"
            )
            body = res.json()
            assert body["horizon_hours"] == int(valid_horizon)
            assert isinstance(body["horizon_hours"], int)

        # Invalid numeric and non-numeric horizon_hours values must return 422
        for invalid_horizon in ("12", "36", "96", "0", "-24", "abc"):
            res = client.get(
                f"{endpoint}?horizon_hours={invalid_horizon}",
                headers=auth_headers,
            )
            assert res.status_code == 422, (
                f"Expected 422 for {endpoint}?horizon_hours={invalid_horizon}, got {res.status_code}: {res.text}"
            )
            err_body = res.json()
            assert err_body.get("error") == "validation_error"
            assert any(
                "horizon_hours" in str(item.get("field", ""))
                for item in err_body.get("errors", [])
            ), f"Unexpected 422 payload: {err_body}"


def test_postgis_st_clusterdbscan_query_compiles_with_three_positional_arguments():
    """Regression test: PostGIS ST_ClusterDBSCAN must compile with 3 positional arguments
    (geometry, double precision, integer) and OVER (), never a 1-arg call or Integer-cast geom.
    """
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.sql.elements import Label, Over

    from app.services.spatial_analysis_service import (
        build_incident_dbscan_query,
        cluster_incident_hotspots,
    )

    pg_dialect = postgresql.dialect()
    inc_id_1 = uuid.uuid4()
    inc_id_2 = uuid.uuid4()
    inc_id_3 = uuid.uuid4()

    stmt = build_incident_dbscan_query(
        [inc_id_1, inc_id_2, inc_id_3],
        eps_km=3.5,
        min_samples=2,
    )

    # 1. Inspect the SQLAlchemy expression AST directly
    selected_cols = list(stmt.selected_columns)
    assert len(selected_cols) == 2
    cluster_col = selected_cols[1]
    assert isinstance(cluster_col, Label)
    assert cluster_col.name == "cluster_id"
    assert isinstance(cluster_col.element, Over)

    dbscan_fn = cluster_col.element.element
    assert dbscan_fn.name.lower() == "st_clusterdbscan"
    clauses = list(dbscan_fn.clauses)
    assert len(clauses) == 3, f"Expected 3 positional args (geom, eps, minpoints), got {len(clauses)}"

    # 2. Verify compiled SQL for each argument under PostgreSQL dialect
    geom_sql = str(clauses[0].compile(dialect=pg_dialect, compile_kwargs={"literal_binds": True}))
    eps_sql = str(clauses[1].compile(dialect=pg_dialect, compile_kwargs={"literal_binds": True}))
    minpts_sql = str(clauses[2].compile(dialect=pg_dialect, compile_kwargs={"literal_binds": True}))
    expr_sql = str(
        cluster_col.element.compile(dialect=pg_dialect, compile_kwargs={"literal_binds": True})
    )

    assert geom_sql == "ST_Transform(incidents.geom, 3857)"
    assert "INTEGER" not in geom_sql.upper()
    assert "CAST(" not in geom_sql.upper()
    assert eps_sql == "CAST(3500.0 AS DOUBLE PRECISION)"
    assert minpts_sql == "CAST(2 AS INTEGER)"
    assert (
        expr_sql
        == "ST_ClusterDBSCAN(ST_Transform(incidents.geom, 3857), CAST(3500.0 AS DOUBLE PRECISION), CAST(2 AS INTEGER)) OVER ()"
    )

    # 3. Verify full parameterized SELECT compiles cleanly for PostgreSQL
    compiled_stmt = stmt.compile(dialect=pg_dialect)
    full_sql = str(compiled_stmt)
    assert "ST_ClusterDBSCAN(" in full_sql
    assert "AS DOUBLE PRECISION" in full_sql
    assert "AS INTEGER" in full_sql
    assert "OVER ()" in full_sql
    assert "CAST(incidents.geom AS INTEGER)" not in full_sql
    assert "CAST(ST_Transform(" not in full_sql

    # 4. Verify cluster_incident_hotspots executes this query on PostgreSQL sessions & maps NULL -> -1
    captured_stmts = []

    class _FakePgBind:
        dialect = pg_dialect

    class _FakeResult:
        def all(self):
            return [(inc_id_1, 0), (inc_id_2, 0), (inc_id_3, None)]

    class _FakePgSession:
        def get_bind(self):
            return _FakePgBind()

        def execute(self, executed_stmt):
            captured_stmts.append(executed_stmt)
            return _FakeResult()

    class _StubIncident:
        def __init__(self, inc_id: uuid.UUID, lat: float, lng: float):
            self.id = inc_id
            self.latitude = lat
            self.longitude = lng

    result = cluster_incident_hotspots(
        _FakePgSession(),  # type: ignore[arg-type]
        [
            _StubIncident(inc_id_1, 28.485, 80.582),  # type: ignore[list-item]
            _StubIncident(inc_id_2, 28.487, 80.584),  # type: ignore[list-item]
            _StubIncident(inc_id_3, 29.250, 81.400),  # type: ignore[list-item]
        ],
        eps_km=3.5,
        min_samples=2,
    )
    assert len(captured_stmts) == 1
    executed_sql = str(captured_stmts[0].compile(dialect=pg_dialect))
    assert "ST_ClusterDBSCAN(" in executed_sql
    assert "AS DOUBLE PRECISION" in executed_sql
    assert "OVER ()" in executed_sql
    assert result == {str(inc_id_1): 0, str(inc_id_2): 0, str(inc_id_3): -1}


def test_conflict_prediction_endpoints_and_dbscan_clustering_end_to_end(
    client: TestClient,
    db_session: Session,
) -> None:
    """Exercises incident hotspot clustering (live PostGIS ST_ClusterDBSCAN when TEST_DATABASE_URL
    is PostgreSQL, or Python DBSCAN fallback on SQLite) and all four conflict-prediction GET routes.
    """
    from app.core.database import is_postgres_backend
    from app.services.spatial import make_point_geom
    from app.services.spatial_analysis_service import cluster_incident_hotspots

    is_pg = is_postgres_backend(db_session)
    now = datetime.now(timezone.utc)

    village = Village(
        name=f"Katarniaghat Edge {uuid.uuid4().hex[:4].upper()}",
        district="Bahraich",
        forest_range="Katarniaghat Buffer",
        population=1250,
        households=240,
        forest_distance_km=1.2,
        latitude=28.332,
        longitude=81.124,
        geom=make_point_geom(28.332, 81.124, is_pg),
        risk_level="High",
        risk_score=70,
        active_solar_fence=True,
        fence_status="Active",
        assigned_rrt="Katarniaghat RRT-1",
        emergency_contact="+91-5252-000100",
    )
    db_session.add(village)
    db_session.flush()

    # Two nearby verified incidents (~0.4 km apart -> cluster) and one distant outlier (~95 km away -> noise -1)
    inc_a = Incident(
        incident_code=f"INC-DBSCAN-A-{uuid.uuid4().hex[:5].upper()}",
        species="Bengal Tiger",
        date_time=now - timedelta(days=1),
        latitude=28.331,
        longitude=81.123,
        geom=make_point_geom(28.331, 81.123, is_pg),
        village_id=village.id,
        village=village.name,
        district="Bahraich",
        forest_range="Katarniaghat Buffer",
        incident_type="Livestock Predation",
        severity="High",
        status="Verified",
        description="Nearby cluster point A.",
        reported_by="Range Forest Officer",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO Reviewer",
        verified_at=now,
        original_source="Katarniaghat Historical Register",
        gps_valid=True,
        submitted_by="Field Desk",
        submitted_at=now,
    )
    inc_b = Incident(
        incident_code=f"INC-DBSCAN-B-{uuid.uuid4().hex[:5].upper()}",
        species="Bengal Tiger",
        date_time=now - timedelta(days=2),
        latitude=28.334,
        longitude=81.126,
        geom=make_point_geom(28.334, 81.126, is_pg),
        village_id=village.id,
        village=village.name,
        district="Bahraich",
        forest_range="Katarniaghat Buffer",
        incident_type="Livestock Predation",
        severity="Critical",
        status="Verified",
        description="Nearby cluster point B.",
        reported_by="Range Forest Officer",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO Reviewer",
        verified_at=now,
        original_source="Katarniaghat Historical Register",
        gps_valid=True,
        submitted_by="Field Desk",
        submitted_at=now,
    )
    inc_far = Incident(
        incident_code=f"INC-DBSCAN-C-{uuid.uuid4().hex[:5].upper()}",
        species="Bengal Tiger",
        date_time=now - timedelta(days=3),
        latitude=27.550,
        longitude=80.650,
        geom=make_point_geom(27.550, 80.650, is_pg),
        village_id=None,
        village="Distant Outlier Sector",
        district="Sitapur",
        forest_range="Distant Range",
        incident_type="Village Incursion",
        severity="Low",
        status="Reported",
        description="Isolated outlier far outside 3.5 km DBSCAN eps.",
        reported_by="Beat Guard",
        is_demo=False,
        verification_status="PENDING",
        original_source="manual_entry",
        gps_valid=True,
        submitted_by="Field Desk",
        submitted_at=now,
    )
    db_session.add_all([inc_a, inc_b, inc_far])
    db_session.commit()

    clusters = cluster_incident_hotspots(
        db_session, [inc_a, inc_b, inc_far], eps_km=3.5, min_samples=2
    )
    assert clusters[str(inc_a.id)] >= 0
    assert clusters[str(inc_a.id)] == clusters[str(inc_b.id)]
    assert clusters[str(inc_far.id)] == -1

    # Verify all four conflict-prediction GET endpoints succeed cleanly
    forecast_res = client.get(
        "/api/v1/conflict-prediction/forecast?horizon_hours=24&species=Bengal%20Tiger&include_overlays=true",
    )
    assert forecast_res.status_code == 200, forecast_res.text
    forecast_body = forecast_res.json()
    assert len(forecast_body["risk_zones"]) >= 1
    zone_id = forecast_body["risk_zones"][0]["zone_id"]

    zones_res = client.get(
        "/api/v1/conflict-prediction/risk-zones?horizon_hours=48&species=Bengal%20Tiger",
    )
    assert zones_res.status_code == 200, zones_res.text
    assert zones_res.json()["total"] >= 1

    detail_res = client.get(
        f"/api/v1/conflict-prediction/risk-zones/{zone_id}?horizon_hours=72&species=Bengal%20Tiger",
    )
    assert detail_res.status_code == 200, detail_res.text
    assert detail_res.json()["zone"]["zone_id"] == zone_id

    patrols_res = client.get(
        "/api/v1/conflict-prediction/patrol-recommendations?horizon_hours=24&species=Bengal%20Tiger",
    )
    assert patrols_res.status_code == 200, patrols_res.text
    assert "items" in patrols_res.json()


def test_historical_forecast_enforces_reference_time_and_blocks_future_leakage(
    db_session: Session,
) -> None:
    """Finding #1 regression: future incidents, sightings, and embeddings after reference_time
    must never leak into historical forecasts (even when date_to is omitted or > reference_time),
    and _evaluate_candidate_zone must ignore future signals rather than clamping negative age to 0.
    """
    from app.services.conflict_prediction_service import (
        _evaluate_candidate_zone,
        generate_conflict_forecast,
    )

    is_pg = is_postgres_backend(db_session)
    ref_time = datetime(2026, 2, 15, 12, 0, tzinfo=timezone.utc)
    tag = uuid.uuid4().hex[:5].upper()
    lat, lng = 28.610, 80.710

    ident = AnimalIdentity(
        animal_code=f"TIG-HIST-{tag}",
        species="Bengal Tiger",
        species_family="felidae",
        species_prefix="TIG",
        scientific_name="Panthera tigris",
        status="active",
        verification_status="confirmed",
        first_seen_at=ref_time - timedelta(days=5),
        last_seen_at=ref_time + timedelta(days=2),
        total_sightings=2,
        reference_image_count=2,
    )
    db_session.add(ident)
    db_session.flush()

    past_inc = Incident(
        incident_code=f"INC-PAST-{tag}",
        species="Bengal Tiger",
        date_time=ref_time - timedelta(days=2),
        latitude=lat,
        longitude=lng,
        geom=make_point_geom(lat, lng, is_pg),
        village=f"LeakCheck Village {tag}",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        incident_type="Livestock Predation",
        severity="Medium",
        status="Verified",
        description="Past verified incident before reference_time.",
        reported_by="Forest Guard",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO",
        verified_at=ref_time - timedelta(days=1),
        original_source="Field Register",
        gps_valid=True,
    )
    past_sighting = Sighting(
        sighting_code=f"SGT-PAST-{tag}",
        species="Bengal Tiger",
        timestamp=ref_time - timedelta(hours=12),
        latitude=lat + 0.002,
        longitude=lng + 0.002,
        geom=make_point_geom(lat + 0.002, lng + 0.002, is_pg),
        location_name=f"LeakCheck Trail {tag}",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        observation_details="Past verified sighting.",
        observer_name="Guard A",
        observer_role="Forest Guard",
        verified_by_forest_guard=True,
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO",
        verified_at=ref_time - timedelta(hours=10),
        original_source="Field Log",
        gps_valid=True,
    )
    db_session.add_all([past_inc, past_sighting])
    db_session.commit()

    baseline = generate_conflict_forecast(
        db_session,
        horizon_hours=24,
        division="Lakhimpur Kheri",
        species="Bengal Tiger",
        reference_time=ref_time,
        include_overlays=True,
    )
    assert baseline["summary"]["total_incidents_evaluated"] == 1
    assert baseline["summary"]["total_confirmed_sightings_evaluated"] == 1
    assert baseline["data_readiness"]["excluded_future_timestamp_count"] == 0
    baseline_score = baseline["risk_zones"][0]["risk_score"]

    # Insert future incident, future sighting, and future confirmed embedding strictly AFTER ref_time
    future_inc = Incident(
        incident_code=f"INC-FUT-{tag}",
        species="Bengal Tiger",
        date_time=ref_time + timedelta(hours=6),
        latitude=lat,
        longitude=lng,
        geom=make_point_geom(lat, lng, is_pg),
        village=f"LeakCheck Village {tag}",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        incident_type="Human Injury / Attack",
        severity="Critical",
        status="Verified",
        description="Future incident that must never leak into historical forecast.",
        reported_by="Forest Guard",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO",
        verified_at=ref_time + timedelta(hours=7),
        original_source="Field Register",
        gps_valid=True,
    )
    future_sighting = Sighting(
        sighting_code=f"SGT-FUT-{tag}",
        species="Bengal Tiger",
        timestamp=ref_time + timedelta(hours=18),
        latitude=lat + 0.001,
        longitude=lng + 0.001,
        geom=make_point_geom(lat + 0.001, lng + 0.001, is_pg),
        location_name=f"LeakCheck Trail {tag}",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        observation_details="Future sighting that must never leak.",
        observer_name="Guard B",
        observer_role="Forest Guard",
        verified_by_forest_guard=True,
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO",
        verified_at=ref_time + timedelta(hours=19),
        original_source="Field Log",
        gps_valid=True,
    )
    future_emb = AnimalEmbedding(
        source_type="cctv",
        animal_identity_id=ident.id,
        observed_at=ref_time + timedelta(days=1),
        location_name="Lakhimpur Kheri Future Cam",
        latitude=lat,
        longitude=lng,
        crop_object_key=f"crops/future_{tag}.jpg",
        species="Bengal Tiger",
        model_name="megadescriptor-test",
        model_version="v1-test",
        embedding=[0.01] * 768,
        is_reference=True,
    )
    db_session.add_all([future_inc, future_sighting, future_emb])
    db_session.commit()

    # Run with date_to omitted AND with date_to > ref_time: both must match baseline identically
    for dt_to in (None, ref_time + timedelta(days=5)):
        replay = generate_conflict_forecast(
            db_session,
            horizon_hours=24,
            division="Lakhimpur Kheri",
            species="Bengal Tiger",
            date_to=dt_to,
            reference_time=ref_time,
            include_overlays=True,
        )
        assert replay["summary"]["total_incidents_evaluated"] == 1
        assert replay["summary"]["total_confirmed_sightings_evaluated"] == 1
        assert replay["risk_zones"][0]["risk_score"] == baseline_score
        assert replay["data_readiness"]["excluded_future_timestamp_count"] >= 3
        overlay_ids = {ov["id"] for ov in replay["overlays"]}
        assert str(future_inc.id) not in overlay_ids
        assert str(future_sighting.id) not in overlay_ids
        assert f"emb:{future_emb.id}" not in overlay_ids

    # Defense-in-depth: _evaluate_candidate_zone ignores an injected future signal directly
    zone_payload, _ev, covered = _evaluate_candidate_zone(
        zone_id="test:future-check",
        zone_name="Future Check",
        zone_source="spatial_grid_estimate",
        area_precision_note="test",
        center_lat=lat,
        center_lng=lng,
        polygon_coordinates=[[lat, lng], [lat + 0.01, lng], [lat + 0.01, lng + 0.01], [lat, lng]],
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Buffer",
        fallback_species="Bengal Tiger",
        horizon_hours=24,
        reference_time=ref_time,
        signals=[
            {
                "id": "future-injected-1",
                "code": "INC-INJ",
                "signal_type": "incident",
                "species": "Bengal Tiger",
                "latitude": lat,
                "longitude": lng,
                "timestamp": ref_time + timedelta(hours=3),
                "severity": "Critical",
            }
        ],
        villages=[],
    )
    assert zone_payload["risk_score"] == 0.0
    assert zone_payload["supporting_evidence"]["historical_incidents_count"] == 0
    assert len(covered) == 0


def test_missing_naive_and_tz_aware_timestamp_handling_in_forecast(
    db_session: Session,
) -> None:
    """Finding #2 regression: missing timestamps (e.g. AnimalEmbedding.observed_at=None) are
    excluded and counted rather than fabricated as created_at/now, while naive and offset-aware
    timestamps normalize cleanly to UTC across both SQL queries and zone scoring.
    """
    from app.services.conflict_prediction_service import (
        _evaluate_candidate_zone,
        generate_conflict_forecast,
    )

    is_pg = is_postgres_backend(db_session)
    ref_time_utc = datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc)
    ist = timezone(timedelta(hours=5, minutes=30))
    # Pass an offset-aware IST reference_time (15:30+05:30 == 10:00Z) to verify UTC normalization
    ref_time_ist = datetime(2026, 3, 10, 15, 30, tzinfo=ist)
    tag = uuid.uuid4().hex[:5].upper()
    lat, lng = 28.710, 80.810

    ident = AnimalIdentity(
        animal_code=f"ELE-TS-{tag}",
        species="Asian Elephant",
        species_family="elephantidae",
        species_prefix="ELE",
        scientific_name="Elephas maximus",
        status="active",
        verification_status="confirmed",
        first_seen_at=ref_time_utc - timedelta(days=3),
        last_seen_at=ref_time_utc - timedelta(hours=2),
        total_sightings=1,
        reference_image_count=1,
    )
    db_session.add(ident)
    db_session.flush()

    # Confirmed embedding with observed_at=None (has created_at automatically set) -> MUST be excluded
    emb_missing_ts = AnimalEmbedding(
        source_type="image",
        animal_identity_id=ident.id,
        observed_at=None,
        location_name=f"Pilibhit Sector {tag}",
        latitude=lat,
        longitude=lng,
        crop_object_key=f"crops/no_ts_{tag}.jpg",
        species="Asian Elephant",
        model_name="megadescriptor-test",
        model_version="v1-test",
        embedding=[0.02] * 768,
        is_reference=True,
    )
    # Naive UTC timestamp (08:00 naive -> 08:00Z <= 10:00Z) -> included
    inc_naive = Incident(
        incident_code=f"INC-NAIVE-{tag}",
        species="Asian Elephant",
        date_time=datetime(2026, 3, 10, 8, 0),
        latitude=lat,
        longitude=lng,
        geom=make_point_geom(lat, lng, is_pg),
        village=f"TS Village {tag}",
        district=f"Pilibhit-{tag}",
        forest_range="Mala Range",
        incident_type="Crop Depredation",
        severity="High",
        status="Verified",
        description="Naive timestamp incident.",
        reported_by="Forest Guard",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO",
        verified_at=ref_time_utc,
        original_source="Field Log",
        gps_valid=True,
    )
    # Timezone-aware UTC timestamp (converted from 14:30+05:30 == 09:00Z <= 10:00Z) -> included
    inc_aware_utc = Incident(
        incident_code=f"INC-AWARE-{tag}",
        species="Asian Elephant",
        date_time=datetime(2026, 3, 10, 14, 30, tzinfo=ist).astimezone(timezone.utc),
        latitude=lat + 0.005,
        longitude=lng + 0.005,
        geom=make_point_geom(lat + 0.005, lng + 0.005, is_pg),
        village=f"TS Village {tag}",
        district=f"Pilibhit-{tag}",
        forest_range="Mala Range",
        incident_type="Crop Depredation",
        severity="Medium",
        status="Verified",
        description="Timezone-aware UTC incident.",
        reported_by="Forest Guard",
        is_demo=False,
        verification_status="VERIFIED",
        verified_by="DFO",
        verified_at=ref_time_utc,
        original_source="Field Log",
        gps_valid=True,
    )
    db_session.add_all([emb_missing_ts, inc_naive, inc_aware_utc])
    db_session.commit()

    forecast = generate_conflict_forecast(
        db_session,
        horizon_hours=24,
        division=f"Pilibhit-{tag}",
        species="Asian Elephant",
        reference_time=ref_time_ist,
        include_overlays=True,
    )
    assert forecast["prediction_timestamp"] == ref_time_utc
    assert forecast["summary"]["total_incidents_evaluated"] == 2
    assert forecast["summary"]["total_confirmed_sightings_evaluated"] == 0
    assert forecast["data_readiness"]["excluded_missing_timestamp_count"] >= 1
    assert all(ov["id"] != f"emb:{emb_missing_ts.id}" for ov in forecast["overlays"])

    # Direct scoring check with missing, naive, and non-UTC offset-aware (IST) signal timestamps
    zone_payload, _ev, covered = _evaluate_candidate_zone(
        zone_id="test:ts-mix",
        zone_name="Timestamp Mix Zone",
        zone_source="spatial_grid_estimate",
        area_precision_note="test",
        center_lat=lat,
        center_lng=lng,
        polygon_coordinates=[[lat, lng], [lat + 0.01, lng], [lat + 0.01, lng + 0.01], [lat, lng]],
        district=f"Pilibhit-{tag}",
        forest_range="Mala Range",
        fallback_species="Asian Elephant",
        horizon_hours=24,
        reference_time=ref_time_ist,
        signals=[
            {
                "id": "sig-missing",
                "code": "INC-MISS",
                "signal_type": "incident",
                "species": "Asian Elephant",
                "latitude": lat,
                "longitude": lng,
                "timestamp": None,
                "severity": "Critical",
            },
            {
                "id": "sig-naive",
                "code": "INC-N",
                "signal_type": "incident",
                "species": "Asian Elephant",
                "latitude": lat,
                "longitude": lng,
                "timestamp": datetime(2026, 3, 10, 8, 0),
                "severity": "High",
            },
            {
                "id": "sig-ist-past",
                "code": "INC-IST-OK",
                "signal_type": "incident",
                "species": "Asian Elephant",
                "latitude": lat,
                "longitude": lng,
                "timestamp": datetime(2026, 3, 10, 14, 30, tzinfo=ist),  # 09:00Z <= 10:00Z
                "severity": "Medium",
            },
            {
                "id": "sig-ist-future",
                "code": "INC-IST-FUT",
                "signal_type": "incident",
                "species": "Asian Elephant",
                "latitude": lat,
                "longitude": lng,
                "timestamp": datetime(2026, 3, 10, 16, 0, tzinfo=ist),  # 10:30Z > 10:00Z
                "severity": "Critical",
            },
        ],
        villages=[],
    )
    assert zone_payload["supporting_evidence"]["historical_incidents_count"] == 2
    assert covered == {"sig-naive", "sig-ist-past"}


def test_incident_deduplication_fingerprint_spatiotemporal_and_distinct_nearby(
    db_session: Session,
) -> None:
    """Finding #3 regression: true duplicate incidents (same content_fingerprint or same
    species + incident_type within 150 m and 15 min) are deduplicated with traceability,
    while distinct nearby incidents remain separate.
    """
    from app.services.conflict_prediction_service import (
        generate_conflict_forecast,
        get_predicted_risk_zone_detail,
    )

    is_pg = is_postgres_backend(db_session)
    ref_time = datetime(2026, 4, 5, 12, 0, tzinfo=timezone.utc)
    base_ts = ref_time - timedelta(hours=6)
    tag = uuid.uuid4().hex[:5].upper()
    dist_name = f"DedupDistrict-{tag}"
    lat, lng = 28.8100, 80.9100
    shared_fp = f"fp-shared-{tag}"

    def _make_inc(
        code: str,
        *,
        ts: datetime,
        ilat: float,
        ilng: float,
        inc_type: str = "Crop Depredation",
        species: str = "Asian Elephant",
        fp: str | None = None,
    ) -> Incident:
        return Incident(
            incident_code=code,
            species=species,
            date_time=ts,
            latitude=ilat,
            longitude=ilng,
            geom=make_point_geom(ilat, ilng, is_pg),
            village=f"Dedup Village {tag}",
            district=dist_name,
            forest_range="Dedup Range",
            incident_type=inc_type,
            severity="High",
            status="Verified",
            description="Deduplication test incident.",
            reported_by="Forest Guard",
            is_demo=False,
            verification_status="VERIFIED",
            verified_by="DFO",
            verified_at=ref_time,
            original_source="Register",
            gps_valid=True,
            content_fingerprint=fp,
        )

    # 1 primary + 1 content_fingerprint duplicate + 1 manual spatio-temporal duplicate (40m, 5m)
    inc_1 = _make_inc(f"INC-D1-{tag}", ts=base_ts, ilat=lat, ilng=lng, fp=shared_fp)
    inc_2_fp = _make_inc(f"INC-D2-{tag}", ts=base_ts, ilat=lat, ilng=lng, fp=shared_fp)
    inc_3_st = _make_inc(
        f"INC-D3-{tag}",
        ts=base_ts + timedelta(minutes=5),
        ilat=lat + 0.00025,
        ilng=lng + 0.00020,
        fp=None,
    )
    # 3 distinct nearby incidents that MUST NOT be merged:
    # (a) different incident_type at same spot & time
    inc_4_type = _make_inc(
        f"INC-D4-{tag}",
        ts=base_ts,
        ilat=lat,
        ilng=lng,
        inc_type="Human Injury / Attack",
    )
    # (b) >150m away (~600m) at same time
    inc_5_dist = _make_inc(
        f"INC-D5-{tag}",
        ts=base_ts,
        ilat=lat + 0.0055,
        ilng=lng,
    )
    # (c) >15 min apart (2h earlier) at same spot
    inc_6_time = _make_inc(
        f"INC-D6-{tag}",
        ts=base_ts - timedelta(hours=2),
        ilat=lat,
        ilng=lng,
    )
    db_session.add_all([inc_1, inc_2_fp, inc_3_st, inc_4_type, inc_5_dist, inc_6_time])
    db_session.commit()

    forecast = generate_conflict_forecast(
        db_session,
        horizon_hours=24,
        division=dist_name,
        species="Asian Elephant",
        reference_time=ref_time,
    )
    assert forecast["summary"]["deduplicated_signals_count"] == 2
    assert forecast["summary"]["total_incidents_evaluated"] == 4

    zone_id = forecast["risk_zones"][0]["zone_id"]
    detail = get_predicted_risk_zone_detail(
        db_session,
        zone_id=zone_id,
        horizon_hours=24,
        division=dist_name,
        species="Asian Elephant",
        reference_time=ref_time,
    )
    assert detail is not None
    merged_records = [
        item for item in detail["nearby_incidents"] if item.get("merged_duplicate_codes")
    ]
    assert len(merged_records) == 1
    assert len(merged_records[0]["merged_duplicate_ids"]) == 2
    assert set(merged_records[0]["merged_duplicate_codes"]) == {
        inc_2_fp.incident_code,
        inc_3_st.incident_code,
    }


def test_registered_risk_zone_over_15_signals_prevents_duplicate_grid_zone(
    db_session: Session,
) -> None:
    """Finding #4 regression: a registered RiskZone covering >15 signals must mark ALL
    covered signals as covered so no overlapping spatial_grid_estimate zone is spawned,
    while keeping the UI detail display capped at 15 items per category.
    """
    from app.services.conflict_prediction_service import (
        generate_conflict_forecast,
        get_predicted_risk_zone_detail,
    )

    is_pg = is_postgres_backend(db_session)
    ref_time = datetime(2026, 4, 10, 12, 0, tzinfo=timezone.utc)
    tag = uuid.uuid4().hex[:5].upper()
    dist_name = f"ZoneCovDist-{tag}"
    center_lat, center_lng = 28.910, 81.010
    poly = [
        [center_lat - 0.02, center_lng - 0.02],
        [center_lat + 0.02, center_lng - 0.02],
        [center_lat + 0.02, center_lng + 0.02],
        [center_lat - 0.02, center_lng + 0.02],
        [center_lat - 0.02, center_lng - 0.02],
    ]

    rz = RiskZone(
        name=f"Registered Corridor Zone {tag}",
        district=dist_name,
        forest_range="Corridor Range",
        risk_level="High",
        risk_score=72,
        dominant_species="Bengal Tiger",
        center_lat=center_lat,
        center_lng=center_lng,
        polygon_coordinates=poly,
        geom=make_polygon_geom(poly, is_pg),
        active_alert_count=0,
        primary_risk_factor="Historical tiger corridor overlap",
        is_demo=False,
    )
    db_session.add(rz)
    db_session.flush()

    # Create 20 distinct verified incidents inside the registered zone's 4 km 24h radius
    incidents = [
        Incident(
            incident_code=f"INC-OV15-{tag}-{i:02d}",
            species="Bengal Tiger",
            date_time=ref_time - timedelta(hours=3 * (i + 1)),
            latitude=center_lat + (i % 5) * 0.002,
            longitude=center_lng + (i // 5) * 0.002,
            geom=make_point_geom(
                center_lat + (i % 5) * 0.002, center_lng + (i // 5) * 0.002, is_pg
            ),
            village=f"Corridor Fringe {tag}",
            district=dist_name,
            forest_range="Corridor Range",
            incident_type="Livestock Predation",
            severity="High",
            status="Verified",
            description=f"Distinct incident #{i + 1} inside registered zone.",
            reported_by="Forest Guard",
            is_demo=False,
            verification_status="VERIFIED",
            verified_by="DFO",
            verified_at=ref_time,
            original_source="Field Register",
            gps_valid=True,
        )
        for i in range(20)
    ]
    db_session.add_all(incidents)
    db_session.commit()

    forecast = generate_conflict_forecast(
        db_session,
        horizon_hours=24,
        division=dist_name,
        species="Bengal Tiger",
        reference_time=ref_time,
    )
    assert len(forecast["risk_zones"]) == 1
    zone = forecast["risk_zones"][0]
    assert zone["zone_id"] == f"rz:{rz.id}"
    assert zone["zone_source"] == "registered_risk_zone"
    assert zone["supporting_evidence"]["historical_incidents_count"] == 20
    assert not any(
        z["zone_source"] == "spatial_grid_estimate" for z in forecast["risk_zones"]
    )

    detail = get_predicted_risk_zone_detail(
        db_session,
        zone_id=f"rz:{rz.id}",
        horizon_hours=24,
        division=dist_name,
        species="Bengal Tiger",
        reference_time=ref_time,
    )
    assert detail is not None
    assert len(detail["nearby_incidents"]) == 15


def test_incident_deduplication_order_independence_and_transitive_grouping(
    db_session: Session,
) -> None:
    """Verifies that SQL DESC loading order never causes a newer un-fingerprinted manual
    duplicate to displace a fingerprinted primary, and that transitive fingerprint +
    spatio-temporal duplicates merge into one group with complete traceability.
    """
    from app.services.conflict_prediction_service import (
        generate_conflict_forecast,
        get_predicted_risk_zone_detail,
    )

    is_pg = is_postgres_backend(db_session)
    ref_time = datetime(2026, 4, 12, 12, 0, tzinfo=timezone.utc)
    base_ts = ref_time - timedelta(hours=5)
    tag = uuid.uuid4().hex[:5].upper()
    dist_name = f"TransDedup-{tag}"
    shared_fp = f"fp-trans-{tag}"

    def _inc(
        code: str,
        *,
        ts: datetime,
        lat: float,
        lng: float,
        fp: str | None,
    ) -> Incident:
        return Incident(
            incident_code=code,
            species="Bengal Tiger",
            date_time=ts,
            latitude=lat,
            longitude=lng,
            geom=make_point_geom(lat, lng, is_pg),
            village=f"Bridge Village {tag}",
            district=dist_name,
            forest_range="Bridge Range",
            incident_type="Livestock Predation",
            severity="High",
            status="Verified",
            description="Transitive dedup test.",
            reported_by="Forest Guard",
            is_demo=False,
            verification_status="VERIFIED",
            verified_by="DFO",
            verified_at=ref_time,
            original_source="Register",
            gps_valid=True,
            content_fingerprint=fp,
        )

    # Insert in reverse chronological order: C is newest (~55m from B, ~166m from A),
    # B shares fingerprint with A (~111m north of A), A is earliest fingerprinted primary.
    inc_c = _inc(
        f"INC-TR3-{tag}",
        ts=base_ts + timedelta(minutes=12),
        lat=28.9515,
        lng=81.0500,
        fp=None,
    )
    inc_b = _inc(
        f"INC-TR2-{tag}",
        ts=base_ts + timedelta(minutes=8),
        lat=28.9510,
        lng=81.0500,
        fp=shared_fp,
    )
    inc_a = _inc(
        f"INC-TR1-{tag}",
        ts=base_ts,
        lat=28.9500,
        lng=81.0500,
        fp=shared_fp,
    )
    db_session.add_all([inc_c, inc_b, inc_a])
    db_session.commit()

    forecast = generate_conflict_forecast(
        db_session,
        horizon_hours=24,
        division=dist_name,
        species="Bengal Tiger",
        reference_time=ref_time,
    )
    assert forecast["summary"]["deduplicated_signals_count"] == 2
    assert forecast["summary"]["total_incidents_evaluated"] == 1

    zone_id = forecast["risk_zones"][0]["zone_id"]
    detail = get_predicted_risk_zone_detail(
        db_session,
        zone_id=zone_id,
        horizon_hours=24,
        division=dist_name,
        species="Bengal Tiger",
        reference_time=ref_time,
    )
    assert detail is not None
    assert len(detail["nearby_incidents"]) == 1
    kept_inc = detail["nearby_incidents"][0]
    assert kept_inc["code"] == inc_a.incident_code
    assert kept_inc["merged_duplicate_codes"] == [inc_b.incident_code, inc_c.incident_code]
    assert kept_inc["merged_duplicate_ids"] == [str(inc_b.id), str(inc_c.id)]





