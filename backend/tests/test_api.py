from fastapi.testclient import TestClient

from spinesense.api import app

PROVENANCE = {
    "firmware_version": "test-fw",
    "firmware_git_hash": "0123456789abcdef",
    "filter_parameters": {"filter_type": "complementary", "alpha": 0.98},
    "calibration": {"delta0_deg": 0.0},
    "placement": {"t4_l3_distance_cm": 25.0},
    "analysis_version": "test-analysis",
}


def test_control_endpoints_require_token_and_enforce_consent(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("SPINESENSE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPINESENSE_UDP_PORT", "0")

    with TestClient(app) as client:
        runtime = app.state.runtime
        assert client.post(
            "/api/consents",
            json={"subject_id": "subject-01", "protocol_version": "v1"},
        ).status_code == 401
        headers = {"Authorization": f"Bearer {runtime.api_token}"}

        no_consent = client.post(
            "/api/sessions",
            headers=headers,
            json={
                "subject_id": "subject-01",
                "protocol_version": "v1",
                "data_origin": "real",
            },
        )
        assert no_consent.status_code == 422

        consent = client.post(
            "/api/consents",
            headers=headers,
            json={"subject_id": "subject-01", "protocol_version": "v1"},
        )
        assert consent.status_code == 200
        session_response = client.post(
            "/api/sessions",
            headers=headers,
            json={
                "subject_id": "subject-01",
                "protocol_version": "v1",
                "consent_id": consent.json()["consent_id"],
                "data_origin": "real",
                **PROVENANCE,
            },
        )
        assert session_response.status_code == 201
        session_id = session_response.json()["session_id"]

        duplicate_start = client.post(
            "/api/sessions",
            headers=headers,
            json={
                "subject_id": "subject-01",
                "protocol_version": "v1",
                "consent_id": consent.json()["consent_id"],
                "data_origin": "real",
                **PROVENANCE,
            },
        )
        assert duplicate_start.status_code == 409
        stopped = client.post(
            f"/api/sessions/{session_id}/stop", headers=headers
        )
        assert stopped.status_code == 200
        assert client.get(f"/api/sessions/{session_id}").json()["status"] == "stopped"


def test_health_starts_stale_and_websocket_has_separate_channels(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("SPINESENSE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPINESENSE_UDP_PORT", "0")

    with TestClient(app) as client:
        health = client.get("/health").json()
        assert health["state"] == "STALE"
        assert health["stale"] is True
        with client.websocket_connect("/ws/live") as websocket:
            runtime = app.state.runtime
            runtime.hub.publish({"channel": "health", "stale": True})
            assert websocket.receive_json()["channel"] == "health"
