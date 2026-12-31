"""What a run in a cluster showed: the file and its page have to say it."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from test_signin import environment

ROOT = Path(__file__).parent.parent
PACKAGE = ROOT / "icebrewer"


def section(page):
    text = (ROOT / "docs" / page).read_text(encoding="utf-8")
    return " ".join(text.split("\n## Kubernetes\n")[1].split("\n## ")[0].split())


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_secret_without_the_password_is_said_in_words(tmp_path, lang):
    env = environment(
        tmp_path, ICEBREWER_ADMIN_PASSWORD_FILE=str(tmp_path / "first-password")
    )
    ended = subprocess.run(
        [sys.executable, "-c", "from icebrewer.cli import main; main()"]
        + ["--root", str(tmp_path), "--lang", lang, "ui", "--port", "0"]
        + ["--url", "https://ice.example.com"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    words = json.loads((PACKAGE / f"{lang}.json").read_text(encoding="utf-8"))
    assert ended.returncode != 0
    assert words["firstPasswordFile"] in ended.stderr
    assert "Errno" not in ended.stderr


@pytest.mark.parametrize("page", ["docker.md", "docker.ko.md"])
def test_the_page_says_what_the_cluster_showed(page):
    said = section(page)
    # The pod does not start without the Secret, also once the accounts exist.
    assert "kubectl describe pod -l app=icebrewer" in said
    assert "kubectl logs deployment/icebrewer" in said
    # A load balancer which hides the caller makes everybody one address.
    assert "externalTrafficPolicy: Local" in said
    # The second container is what starts scheduled runs.
    assert "icebrewer schedule run" in said


def test_a_second_container_starts_the_scheduled_runs():
    text = (ROOT / "docs" / "kubernetes.yaml").read_text(encoding="utf-8")
    documents = [d for d in yaml.safe_load_all(text) if d["kind"] == "Deployment"]
    pod = documents[0]["spec"]["template"]["spec"]
    editor, scheduler = pod["containers"]
    assert scheduler["args"] == ["schedule", "run"]
    for same in ("image", "workingDir", "env", "volumeMounts", "securityContext"):
        assert scheduler[same] == editor[same], same
    # One line of runs, so that the editor sees and stops a scheduled one.
    assert {"name": "tmp", "mountPath": "/tmp"} in editor["volumeMounts"]
    assert {"name": "tmp", "emptyDir": {}} in pod["volumes"]


def test_compose_starts_them_too():
    text = (ROOT / "docs" / "compose.editor.yaml").read_text(encoding="utf-8")
    services = yaml.safe_load(text)["services"]
    editor, scheduler = services["editor"], services["scheduler"]
    assert scheduler["command"] == ["schedule", "run"]
    for same in ("image", "user", "working_dir", "volumes", "environment"):
        assert scheduler[same] == editor[same], same
    assert "line:/tmp" in editor["volumes"]


@pytest.mark.parametrize("page", ["schedule.md", "schedule.ko.md"])
def test_the_page_on_schedules_says_what_a_container_needs(page):
    text = (ROOT / "docs" / page).read_text(encoding="utf-8")
    assert "Docker" in text and "Kubernetes" in text
    assert "kubernetes.yaml" in text


def test_one_editor_with_no_rights_of_its_own():
    text = (ROOT / "docs" / "kubernetes.yaml").read_text(encoding="utf-8")
    assert "replicas: 1 " in text and "type: Recreate " in text
    assert "runAsNonRoot: true" in text
    assert "allowPrivilegeEscalation: false" in text
