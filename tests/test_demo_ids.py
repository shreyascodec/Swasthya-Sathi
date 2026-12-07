"""Demo ABHA / Aadhaar identities (kiosk ID screen) — 4 of each, ABDM v3 profile shape."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import demo_ids

_V_D = [[0,1,2,3,4,5,6,7,8,9],[1,2,3,4,0,6,7,8,9,5],[2,3,4,0,1,7,8,9,5,6],[3,4,0,1,2,8,9,5,6,7],[4,0,1,2,3,9,5,6,7,8],
        [5,9,8,7,6,0,4,3,2,1],[6,5,9,8,7,1,0,4,3,2],[7,6,5,9,8,2,1,0,4,3],[8,7,6,5,9,3,2,1,0,4],[9,8,7,6,5,4,3,2,1,0]]
_V_P = [[0,1,2,3,4,5,6,7,8,9],[1,5,7,6,2,8,3,0,9,4],[5,8,0,3,7,9,6,1,4,2],[8,9,1,6,0,4,3,5,2,7],
        [9,4,5,3,1,2,8,7,0,6],[4,2,8,6,5,7,3,9,1,0],[2,7,9,3,8,0,6,4,1,5],[7,0,4,6,9,1,3,2,5,8]]
_ABDM_FIELDS = {"ABHANumber", "preferredAbhaAddress", "mobile", "firstName", "middleName", "lastName", "name",
                "yearOfBirth", "dayOfBirth", "monthOfBirth", "gender", "profilePhoto", "status", "stateCode",
                "districtCode", "pincode", "address", "kycPhoto", "stateName", "districtName", "subdistrictName",
                "authMethods", "tags", "kycVerified", "verificationStatus", "verificationType",
                "localizedDetails", "createdDate"}


def _verhoeff_ok(n: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(n)):
        c = _V_D[c][_V_P[i % 8][int(ch)]]
    return c == 0


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(demo_ids.router)
    return TestClient(app)


def test_four_ids_each_in_abdm_shape() -> None:
    ids = _client().get("/api/id/demo").json()
    assert sum(x["id_type"] == "abha" for x in ids) == 4
    assert sum(x["id_type"] == "aadhaar" for x in ids) == 4
    for r in demo_ids._RECORDS:
        assert set(r["profile"]) == _ABDM_FIELDS
        assert len(demo_ids._digits(r["profile"]["ABHANumber"])) == 14
        assert r["profile"]["mobile"].startswith("******")
        a = r["aadhaar"]
        assert len(a) == 12 and a[0] not in "01"
        assert not _verhoeff_ok(a), "demo Aadhaar must not be a valid (possibly real) number"


def test_lookup_accepts_only_demo_ids_and_masks_aadhaar() -> None:
    c = _client()
    r = c.post("/api/id/lookup", json={"id_type": "abha", "number": "91-5007-0031-0007"})
    assert r.status_code == 200 and r.json()["profile"]["name"] == "Fatima Bano"
    a = demo_ids._RECORDS[2]["aadhaar"]
    r = c.post("/api/id/lookup", json={"id_type": "aadhaar", "number": a})
    assert r.status_code == 200 and a not in r.text and r.json()["aadhaar_masked"].endswith(a[-4:])
    assert c.post("/api/id/lookup", json={"id_type": "abha", "number": "12345678901234"}).status_code == 404
    assert c.post("/api/id/lookup", json={"id_type": "aadhaar", "number": "91500700310007"}).status_code == 404
