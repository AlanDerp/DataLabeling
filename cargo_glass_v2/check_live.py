"""Read-only acceptance test against the two local workbenches and frozen V2 masks."""
import gzip
import json
import http.client
from pathlib import Path
import numpy as np

base = Path(__file__).resolve().parents[1]
old, new = [http.client.HTTPConnection("127.0.0.1", port, timeout=40) for port in (8788, 8789)]


def fetch(conn, path, method="GET"):
    conn.request(method, path, headers={"Origin":f"http://127.0.0.1:{conn.port}", "X-Cargo":"1"})
    res = conn.getresponse()
    data = res.read()
    assert res.status == 200, (path, res.status, data[:200])
    if res.getheader("Content-Encoding") == "gzip":
        data = gzip.decompress(data)
    return res, data


def run():
    records = [json.loads(fetch(c,"/api/list")[1])["records"] for c in (old, new)]
    assert records[0] == records[1]
    print(len(records[0]), "recordings", sum(r["n"] for r in records[0]), "frames")
    indices = {}
    count = valid = changed = singles = detected = 0
    for file in sorted((base/"dust_elevation/maps").glob("*[0-9].npz")):
        rec, fid = file.stem.rsplit("_", 1)
        if rec not in indices:
            frames = json.loads(fetch(new,"/api/index/"+rec)[1])["frames"]
            indices[rec] = {str(f["id"]):i for i,f in enumerate(frames)}
        key = rec+"/"+str(indices[rec][fid])
        res, raw = fetch(new, "/api/dust/"+key, "POST")
        mask = np.frombuffer(raw,"u1")
        with np.load(file) as a:
            assert str(a["recording"])==rec and int(a["message_id"])==int(fid)
            assert mask.shape == a["dust"].shape
            assert not np.any(mask[~a["usable"]])
            assert int(a["usable"].sum()) == int(res.headers["X-Usable"])
            diff = int((a["dust"] != mask).sum())
            valid += int(a["usable"].sum())
        assert res.headers["X-Frame"] == fid and int(res.headers["X-Dust"]) == int(mask.sum())
        count += 1
        changed += diff
        singles += res.headers["X-Previous"] == "single"
        detected += int(mask.sum())
        if diff or fid in ["6419","13442","6560","27960"]:
            print(rec, fid, "previous", res.headers["X-Previous"], "dust", int(mask.sum()), "diff",diff)
        if fid in ["6419","13442"]:
            assert fetch(old,"/api/points/"+key)[1] == fetch(new,"/api/points/"+key)[1]
    print(dict(frames=count, valid=valid, dust=detected, differences=changed, single=singles))
    assert count == 285 and changed == 0


if __name__=="__main__":
    run()
