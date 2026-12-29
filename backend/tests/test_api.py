from .images import jpeg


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
    r = client.post(f"/api/cases/{cid}/photos", files={"file": ("a.jpg", jpeg(), "image/jpeg")})
    assert r.status_code == 201
    again = client.post(f"/api/cases/{cid}/photos", files={"file": ("b.jpg", jpeg(), "image/jpeg")})
    assert again.json()["id"] == r.json()["id"], "the same photo is stored once"

    assert client.post(f"/api/cases/{cid}/run").status_code == 202
    out = client.get(f"/api/cases/{cid}").json()
    assert out["status"] == "done", out["error"]
    assert out["datapoints"], "expected datapoints"
    for dp in out["datapoints"]:
        assert 0 <= dp["confidence"] <= 1
        assert dp["evidence"], "every datapoint must cite a source"
    v = out["verdict"]
    assert v["red_flags"][0]["title"] == "This photo appears under 2 other names"
    assert v["label"] == "Significant red flags"
    [photo] = out["photos"]
    assert photo["report"]["reverse"]["total_found"] == 2
    preview = client.get(f"/api/cases/{cid}/photos/{photo['id']}/preview")
    assert preview.status_code == 200 and preview.headers["content-type"] == "image/jpeg"
    # Nothing about the people the photo is really of gets into the profile.
    assert not any("Bellini" in d["value"] or "Kovacs" in d["value"] for d in out["datapoints"])
    assert any(c["field"] == "location_city" for c in v["contradicted"])
    assert any(f["title"] == "Recently created accounts" for f in v["red_flags"])

    actions = [e["action"] for e in client.get(f"/api/cases/{cid}/audit").json()]
    assert actions[0] == "case_created"
    assert "run_finished" in actions

    assert client.delete(f"/api/cases/{cid}").status_code == 204
    assert client.get(f"/api/cases/{cid}").status_code == 404
    # The audit trail outlives the case.
    assert "case_deleted" in [e["action"] for e in client.get(f"/api/cases/{cid}/audit").json()]


def test_one_quick_purpose_field_is_enough(client):
    body = _payload()
    del body["purpose_note"], body["attested_by"]
    assert client.post("/api/cases", json=body).status_code == 201


def test_unreadable_photos_are_rejected(client):
    cid = client.post("/api/cases", json=_payload()).json()["id"]
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
    for data in (b"\xff\xd8fake", svg):
        r = client.post(f"/api/cases/{cid}/photos", files={"file": ("a.jpg", data, "image/jpeg")})
        assert r.status_code == 415


def test_preview_is_scoped_to_its_case(client):
    a, b = (client.post("/api/cases", json=_payload()).json()["id"] for _ in range(2))
    pid = client.post(f"/api/cases/{a}/photos", files={"file": ("a.jpg", jpeg(), "image/jpeg")}).json()["id"]
    assert client.get(f"/api/cases/{b}/photos/{pid}/preview").status_code == 404
