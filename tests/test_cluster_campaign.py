import json

import pytest

from hexfare.cluster.campaign import campaign, digest, replay


def test_campaign_reexecutes_schedules_and_detects_corruption(tmp_path):
    path = tmp_path / "faults.json"
    summary = campaign(path, 4)
    assert replay(path)["verified_seeds"] == 4
    assert summary["violations"] == 0
    value = json.loads(path.read_text())
    value["runs"][0]["final_digest"] = "0" * 64
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="checksum"):
        replay(path)
    value.pop("digest")
    value["digest"] = digest(value)
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="diverged"):
        replay(path)
