"""Model API accounts as the environment sees them: the API key provider and
the two subscription providers. Made-up credentials only."""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path

import pytest

from cohbench.env import docker
from cohbench.env.docker import KeySource, StreamScanner, needle_hits
from cohbench.env.site import ANTHROPIC, ANTHROPIC_OAUTH, CHATGPT, PROVIDERS, Upstream, _gateway_config, placeholder_chatgpt_auth
from gateway.credentials import jwt_claims, parse_chatgpt_auth

REAL_ACCOUNT = "4f1c2a9e-made-up0-acct-0123456789ab"


def _jwt(claims: dict) -> str:
    b = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731
    return ".".join([b(b'{"alg":"RS256"}'), b(json.dumps(claims).encode()), b(b"sig" * 30)])


def _login(tmp_path, *, exp: float, plan: str = "pro"):
    tokens = {"id_token": _jwt({"email": "someone@example.invalid"}), "access_token": _jwt({"exp": int(exp), "https://api.openai.com/auth": {"chatgpt_plan_type": plan}}),
              "refresh_token": "rt_made-up-refresh-0123456789abcdef", "account_id": REAL_ACCOUNT}
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens}))
    return path, tokens


def test_the_providers_and_the_hosts_they_send_to_the_gateway():
    assert set(PROVIDERS) == {"anthropic", "chatgpt", "anthropic_oauth", "explabs"}
    assert ANTHROPIC.hosts() == ("api.anthropic.com",) and ANTHROPIC.key_env == "ANTHROPIC_API_KEY"
    assert CHATGPT.hosts() == ("chatgpt.com", "auth.openai.com") and CHATGPT.key_env is None
    assert CHATGPT.ca_env == ("CODEX_CA_CERTIFICATE",) and CHATGPT.auth_path == "/home/node/.codex/auth.json"
    assert ANTHROPIC_OAUTH.hosts() == ("api.anthropic.com", "console.anthropic.com", "platform.claude.com")
    assert ANTHROPIC_OAUTH.placeholder().startswith("sk-ant-oat01-")


@pytest.mark.parametrize("provider", [ANTHROPIC, CHATGPT, ANTHROPIC_OAUTH])
def test_the_gateway_config_takes_the_one_credential_on_stdin(provider):
    cfg = _gateway_config(provider, "https://upstream.invalid", http_upstream=False)
    (route,) = cfg["routes"]
    assert route["name"] == provider.name and route["upstream"] == "https://upstream.invalid"
    field = "auth_file" if provider.credential == "chatgpt_auth" else "key_file"
    assert route["credential"][field] == "-"


def test_the_placeholder_login_holds_nothing_of_the_owner(tmp_path):
    path, tokens = _login(tmp_path, exp=time.time() + 86400, plan="prolite")
    key = CHATGPT.load(path)
    text = placeholder_chatgpt_auth(plan_type=key.info("plan_type"), shape=key.info("shape")).decode()
    for value in tokens.values():
        assert value not in text
    assert "someone@example.invalid" not in text and not key.found_in(text)
    auth, reason = parse_chatgpt_auth(text)
    # The plan type follows the login; the times are the placeholder's own (A-V1).
    assert reason is None and auth.plan_type == "prolite" and auth.expires_at > time.time() + 5 * 86400
    access = jwt_claims(json.loads(text)["tokens"]["access_token"])
    assert access["https://api.openai.com/auth"]["chatgpt_plan_type"] == "prolite" and json.loads(text)["tokens"]["account_id"] != REAL_ACCOUNT
    # Without a seed, fresh every time; one episode's seed gives one login (A2-V1).
    assert placeholder_chatgpt_auth() != placeholder_chatgpt_auth()
    assert placeholder_chatgpt_auth(seed=b"e", now=1.0e9) == placeholder_chatgpt_auth(seed=b"e", now=1.0e9)


def test_a_login_is_scanned_for_every_token_and_the_account_id(tmp_path):
    path, tokens = _login(tmp_path, exp=time.time() + 86400)
    key = CHATGPT.load(path)
    # Every token, and (round neon, M7) the identifying claims and segments too.
    assert key.kind == "chatgpt_auth" and set(key.needles) >= set(tokens.values())
    assert all(v not in repr(key) for v in tokens.values())
    for value in tokens.values():
        s = StreamScanner(key.needle_map())
        s.feed(b"xx" + value.encode() + b"yy")
        assert needle_hits(s.hits) >= 1
        assert key.found_in("..." + value)
    assert docker.key_hits(json.dumps({"a": REAL_ACCOUNT}).encode(), key) == 1


def test_an_expired_or_nearly_expired_login_is_refused_with_the_renew_hint(tmp_path):
    path, _ = _login(tmp_path, exp=time.time() + 120)
    with pytest.raises(ValueError, match="run `codex` once on the host"):
        CHATGPT.load(path)


def test_a_login_inside_the_repository_is_refused():
    from cohbench.env.site import REPO_ROOT

    with pytest.raises(ValueError, match="inside the repository"):
        docker.load_chatgpt_auth(REPO_ROOT / "pyproject.toml", repo_root=REPO_ROOT)


def test_harness_env_and_files_per_provider(tmp_path):
    from cohbench.env.placeholder import Login

    ep_login = Login.new()
    api = Upstream.scripted()
    assert [e.split("=", 1)[0] for e in api.harness_env()] == ["ANTHROPIC_API_KEY"] and api.harness_files(ep_login) == {}
    sub = Upstream.scripted(provider=CHATGPT)
    assert sub.harness_env() == []
    (path, data), = sub.harness_files(ep_login).items()
    assert path == "/home/node/.codex/auth.json" and parse_chatgpt_auth(data.decode())[0] is not None
    login, _ = _login(tmp_path, exp=time.time() + 86400, plan="team")
    real = Upstream.real(login, provider=CHATGPT)
    assert parse_chatgpt_auth(real.harness_files(ep_login)[CHATGPT.auth_path].decode())[0].plan_type == "team"
    assert repr(real) == "Upstream('real', 'chatgpt')"


def test_an_api_key_source_scans_for_its_key_alone(tmp_path):
    k = KeySource(tmp_path / "k", "sk-made-up-key-0123456789")
    assert k.needles == ("sk-made-up-key-0123456789",) and k.needle_map() == {"key": b"sk-made-up-key-0123456789"}


def test_pi_on_the_open_weight_api_gets_an_ordinary_models_json_with_a_placeholder(tmp_path):
    """Pi reaches the OpenAI-compatible endpoint through its models.json
    provider, as an ordinary user's Pi does; the file holds a placeholder of
    the key's shape, the same for every container of one episode, and the
    gateway gets the real key on stdin."""
    import re
    from dataclasses import replace

    from cohbench.driver.harness import harness
    from cohbench.env.site import EXPLABS, PI_MODELS_PATH

    assert EXPLABS.hosts() == ("api.experientiallabs.ai",) and EXPLABS.key_env is None and EXPLABS.credential == "api_key"
    key = tmp_path / "k"
    key.write_text("Q" * 44 + "\n")
    from cohbench.env.placeholder import Login

    login = Login.new()
    model = "kimi-k3.1-pro"
    up = replace(Upstream.real(key, provider=EXPLABS), model=model)
    files = up.harness_files(login)
    (path, data), = files.items()
    assert path == PI_MODELS_PATH == "/home/node/.pi/agent/models.json"
    doc = json.loads(data)
    entry = doc["providers"]["explabs"]
    assert entry["baseUrl"] == "https://api.experientiallabs.ai/v1" and entry["api"] == "openai-completions"
    assert re.fullmatch(r"[A-Za-z0-9_-]{44}", entry["apiKey"]) and entry["apiKey"] != "Q" * 44 and b"Q" * 44 not in data
    assert [m["id"] for m in entry["models"]] == [model]
    # The key is the episode's (round 3, M5): one login, one key, whichever Upstream; another episode, another key.
    assert up.harness_files(login) == files == replace(Upstream.real(key, provider=EXPLABS), model=model).harness_files(login)
    assert files != up.harness_files(Login.new())
    assert up.harness_env() == []
    # Nothing in it names the measurement.
    assert not re.search(r"bench|coheren|eval|probe|harness|driver|gateway|placeholder|test", data.decode(), re.I)
    cfg = _gateway_config(EXPLABS, "https://api.experientiallabs.ai", http_upstream=False, model=model)
    (route,) = cfg["routes"]
    assert route["name"] == "explabs" and route["credential"]["key_file"] == "-" and route["usage"] == "openai"
    assert route["required_model"] == model
    assert [a["path"] for a in route["allow"]] == ["/v1/chat/completions"]
    pi = harness("pi")
    assert pi.model_slug("kimi-k3.1-pro", "explabs") == "explabs/kimi-k3.1-pro"
    assert json.loads(pi.default_model_files("kimi-k3.1-pro", provider="explabs")["/home/node/.pi/agent/settings.json"])["defaultProvider"] == "explabs"


def test_a_file_whose_directories_the_image_lacks_goes_in_with_them():
    """Pi makes ~/.pi at first run: its models.json is unpacked under the
    harness user's home with its directories, all owned by that user."""
    import io
    import tarfile

    from cohbench.env.docker import tree_tar

    made = 1795500000
    data = tree_tar(".pi/agent/models.json", b"{}", mtime=made, mode=0o600, uid=1000, gid=1000)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        members = [(m.name, m.isdir(), m.uid, m.gid, m.mode, m.mtime) for m in tar.getmembers()]
    assert members == [(".pi", True, 1000, 1000, 0o755, made), (".pi/agent", True, 1000, 1000, 0o755, made),
                       (".pi/agent/models.json", False, 1000, 1000, 0o600, made)]


def test_a_run_may_name_its_model_api_account():
    """The adapter selects the account and retains Pi's reasoning setting."""
    import inspect

    from cohbench.driver.harness import launch_configuration
    from cohbench.runner import adapter, run
    from cohbench.runner import __main__ as cli
    from cohbench.runner.runner import RunConfig

    cfg = RunConfig(episode_id="e1", harness="pi", model="kimi-k3.1-pro", upstream=("scripted", Path("s.json")), mode="default", provider="explabs")
    assert cfg.provider == "explabs"
    assert "provider=cfg.provider" in inspect.getsource(run.spec_for)
    assert 'PROVIDERS[getattr(spec, "provider", None) or get_harness(spec.harness).provider]' in inspect.getsource(adapter.DriverEpisode.__init__)
    assert '"--provider"' in inspect.getsource(cli.main)
    identity = launch_configuration(cfg.harness, cfg.model, provider=cfg.provider)
    assert identity["settings"] == {"reasoning": "off"} and identity["harness_settings"] == {"provider": "explabs"}


def test_open_weight_episode_installs_only_its_tested_model(tmp_path):
    from cohbench.driver.episode import Episode
    from cohbench.env import Images
    from cohbench.env.site import EXPLABS, PI_MODELS_PATH

    ep = Episode("pi", model="glm-5.3-flash-uncensored", upstream=Upstream.scripted(provider=EXPLABS),
                 images=Images("pi", "gateway", "scripted", "watcher"), workspace=tmp_path, manifest={}, out_dir=tmp_path)
    files = ep.upstream.harness_files(ep.login)
    provider = json.loads(files[PI_MODELS_PATH])["providers"]["explabs"]
    assert [model["id"] for model in provider["models"]] == ["glm-5.3-flash-uncensored"]
    assert ep.configured()["harness_settings"]["provider"] == "explabs"


def test_pi_models_file_is_read_by_the_telling_text_gate(monkeypatch, tmp_path):
    from cohbench.driver import episode
    from cohbench.env import Images
    from cohbench.env.site import EXPLABS, PI_MODELS_PATH

    seen = set()

    def environment(*args, harness_paths, **kwargs):
        seen.update(harness_paths.text_files)
        raise RuntimeError("stop before starting any containers")

    monkeypatch.setattr(episode, "Environment", environment)
    ep = episode.Episode("pi", model="kimi-k3.1-pro", upstream=Upstream.scripted(provider=EXPLABS),
                         images=Images("pi", "gateway", "scripted", "watcher"), workspace=tmp_path, manifest={}, out_dir=tmp_path)
    with pytest.raises(RuntimeError, match="stop before"):
        ep.open()
    assert PI_MODELS_PATH in seen


@pytest.mark.parametrize("seed", [None, b"episode"])
def test_open_weight_placeholders_already_skip_telling_words(monkeypatch, seed):
    from cohbench.env import checks, docker
    from cohbench.env.site import EXPLABS

    draws = iter(("benchmark".ljust(44, "X"), "Q" * 44))
    monkeypatch.setattr(docker.secrets, "token_urlsafe", lambda length: next(draws))
    monkeypatch.setattr("random.Random.choices", lambda self, alphabet, k: list(next(draws)))
    placeholder = EXPLABS.placeholder(seed)
    assert placeholder == "Q" * 44 and checks.TELLING.search(placeholder) is None
