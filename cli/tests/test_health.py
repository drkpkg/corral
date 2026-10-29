import httpx
import pytest

from corral_cli.main import main


def _transport(status, body):
    def handler(request):
        assert request.url.path == "/api/v1/health"
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handler)


def test_healthy_server_exits_zero(capsys):
    body = {"status": "ok", "version": "0.1.0", "checks": {"database": {"status": "ok"}}}
    assert main(["--url", "http://corral", "health"], transport=_transport(200, body)) == 0
    assert "health: ok" in capsys.readouterr().out


def test_an_unknown_dependency_exits_nonzero(capsys):
    body = {"status": "unknown", "version": "0.1.0",
            "checks": {"redis": {"status": "unknown", "reason": "ConnectionError"}}}
    assert main(["--url", "http://corral", "health"], transport=_transport(503, body)) == 1
    assert "redis: unknown (ConnectionError)" in capsys.readouterr().out


def test_an_unreachable_server_is_unknown_not_down(capsys):
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)
    assert main(["--url", "http://corral", "health"], transport=httpx.MockTransport(refuse)) == 3
    assert "health: unknown" in capsys.readouterr().err


def test_version(capsys):
    assert main(["version"]) == 0
    assert capsys.readouterr().out.startswith("corral ")


def test_a_command_is_required():
    with pytest.raises(SystemExit):
        main([])
