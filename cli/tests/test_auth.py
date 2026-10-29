import httpx

from corral_cli.main import main


def test_a_token_is_sent_as_bearer(capsys):
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"principal": "token:ci", "role": "viewer"})
    assert main(["--url", "http://corral", "--token", "corral_abc", "whoami"],
                transport=httpx.MockTransport(handler)) == 0
    assert seen["auth"] == "Bearer corral_abc"
    assert '"token:ci"' in capsys.readouterr().out


def test_a_refusal_prints_the_problem_and_exits_1(capsys):
    def handler(request):
        return httpx.Response(403, json={"title": "Forbidden", "detail": "This needs admin."})
    assert main(["--url", "http://corral", "--token", "corral_abc", "cluster", "pools"],
                transport=httpx.MockTransport(handler)) == 1
    assert "Forbidden: This needs admin." in capsys.readouterr().err


def test_without_a_ticket_negotiate_says_to_kinit(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{tmp_path}/none")
    monkeypatch.setenv("KRB5_CONFIG", str(tmp_path / "krb5.conf"))
    (tmp_path / "krb5.conf").write_text("[libdefaults]\n default_realm = NOWHERE.TEST\n")

    def handler(request):
        raise AssertionError("nothing is sent without credentials")
    assert main(["--url", "http://corral.test", "whoami"],
                transport=httpx.MockTransport(handler)) == 1
    assert "kinit" in capsys.readouterr().err


def test_an_unreadable_ca_file_is_a_message_not_a_traceback(capsys, tmp_path):
    ca = tmp_path / "ca.crt"
    ca.write_text("x")
    ca.chmod(0)
    assert main(["--url", "https://corral.test", "--token", "corral_x", "--ca-file", str(ca),
                 "whoami"]) == 1
    assert "cannot read the CA file" in capsys.readouterr().err
