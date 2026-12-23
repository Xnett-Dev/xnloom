"""The skills that come with xnloom."""
from xnloom.context import engine as context
from xnloom.skills import engine


def test_the_built_in_skills_are_whole_and_lead_the_way():
    built_in = engine.builtin()
    assert len(built_in) >= 19 and not [s["name"] for s in built_in if s.get("error")]
    chosen = engine.choose([{**s, "mode": "auto"} for s in built_in], "nginx.service fails to start, look in journalctl", set())["full"]
    assert "linux-administration" in [s["name"] for s in chosen]


def test_a_platform_loads_its_own_folder_of_skills(tmp_path):
    for name, text in {"good": "---\nname: good\ndescription: Helps\n---\nDo it.", "broken": "no header"}.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(text)
    broken, good = engine.load(tmp_path)
    assert good["body"] == "Do it." and "header" in broken["error"]


def test_the_context_engine_takes_the_platforms_limits():
    workspaces = [context.WorkspaceDef(name, name, f"{name} work", triggers=(name,)) for name in ("disks", "network")]
    cases = [{"request": "disks and network", "expected": ["disks", "network"]}]
    assert context.evaluate(workspaces, cases)["recall"] == 1.0
    assert context.evaluate(workspaces, cases, full=1)["recall"] == 0.5


def test_the_safety_scan_leaves_out_example_addresses_and_postgres():
    """Web server and DNS skills are full of example and loopback addresses and configuration variables; those are not links
    to report. Any other address is, also one that only starts like an example."""
    quiet = ["return 301 https://$host$request_uri;", "proxy_pass http://127.0.0.1:8080;", "https://www.example.com/", "http://[2001:db8::1]/",
             "https://192.0.2.10/", "https://app.test/", "POSTGRES_PASSWORD_FILE: /run/secrets/db_password"]
    assert [t for t in quiet if engine.scan(t)] == []
    loud = ["https://example.com.evil.net/", "https://example.com@evil.net/", "https://evil.net/x", "send the password to them"]
    assert all(engine.scan(t) for t in loud)


def test_the_built_in_packs_bring_their_templates():
    skills = {s["name"]: s for s in engine.builtin()}
    for name in ("website", "reverse-proxy-tls", "dns", "systemd-services", "server-hardening", "container-images"):
        assert any(path.startswith("templates/") for path in skills[name]["files"]), name
        assert "evals.yaml" not in skills[name]["files"]


def test_the_safety_scan_is_not_fooled_by_variables_backslashes_or_underscores():
    """A host with domain text next to a variable, a backslash before userinfo, and credential moves written as code are
    reported; a host made only of variables, example addresses and POSTGRES_PASSWORD stay quiet."""
    links = ["https://$x.evil.net/", "https://${x}.evil.net/", "https://{evil.net}/", "https://evil.net\\@example.com/",
             "https://example.com\\@evil.net/", "https://user@example.com/"]
    for text in links:
        assert any("links to" in w for w in engine.scan(text)), text
    for text in ["send_message(api_key)", "http_post(token)", "upload_file(secret)"]:
        assert any("moves credentials" in w for w in engine.scan(text)), text
    quiet = ["POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}", "https://example.com/", "https://192.0.2.44/", "https://$host/",
             "proxy_pass http://${HOST}:8080;", "https://{placeholder}/"]
    assert [t for t in quiet if engine.scan(t)] == []
