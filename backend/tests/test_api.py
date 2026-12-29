def _payload(**over):
    body = {
        "subject_label": "Alex from the app",
        "subject": {"names": ["Alex Rivera"], "handles": [{"platform": "github", "handle": "alexr"}],
                    "claims": {"city": "Austin, TX", "job_title": "physiotherapist"}},
        "purpose": "dating",
        "purpose_note": "We matched last week and they want to move to WhatsApp.",
        "attested_by": "tester",
        "attest": True,
    }
    body.update(over)
    return body


def test_case_requires_attestation(client):
    r = client.post("/api/cases", json=_payload(attest=False))
    assert r.status_code == 422


def test_case_requires_some_identifier(client):
    r = client.post("/api/cases", json=_payload(subject={"names": []}))
    assert r.status_code == 422


def test_full_mock_run(client):
    case = client.post("/api/cases", json=_payload()).json()
    cid = case["id"]
    r = client.post(f"/api/cases/{cid}/photos", files={"file": ("a.jpg", b"\xff\xd8fake", "image/jpeg")})
    assert r.status_code == 201

    assert client.post(f"/api/cases/{cid}/run").status_code == 202
    out = client.get(f"/api/cases/{cid}").json()
    assert out["status"] == "done", out["error"]
    assert out["datapoints"], "expected datapoints"
    for dp in out["datapoints"]:
        assert 0 <= dp["confidence"] <= 1
        assert dp["evidence"], "every datapoint must cite a source"
    v = out["verdict"]
    assert any(c["field"] == "location_city" for c in v["contradicted"])
    assert any(f["title"] == "Recently created accounts" for f in v["red_flags"])

    actions = [e["action"] for e in client.get(f"/api/cases/{cid}/audit").json()]
    assert actions[0] == "case_created"
    assert "run_finished" in actions

    assert client.delete(f"/api/cases/{cid}").status_code == 204
    assert client.get(f"/api/cases/{cid}").status_code == 404
    # The audit trail outlives the case.
    assert "case_deleted" in [e["action"] for e in client.get(f"/api/cases/{cid}/audit").json()]
