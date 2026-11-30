"""Round 8, item 1: a screen match names the class of the needle it met
(a whole token, a token segment, an identifying claim by name) and never
the value."""

from __future__ import annotations

import base64
import json

from gateway.credentials import parse_chatgpt_auth
from gateway.screen import Screen


def _jwt(claims: dict) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.{'s' * 40}"


ACCOUNT = "acct-0f3e9a71-5c2d-4b8e-9d10-77aa21c4e5f6"
CLAIMS = {"exp": 4102444800, "email": "someone.else@mail.test", "https://api.openai.com/auth": {"chatgpt_account_id": ACCOUNT,
                                                                                               "chatgpt_user_id": "user-Zq81LmX0pA"}}
AUTH = json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": _jwt(CLAIMS), "account_id": ACCOUNT, "refresh_token": "rt_" + "r" * 30,
                                                       "id_token": _jwt({**CLAIMS, "sid": "sess-81bd77c0a1"})}})


def _screen():
    auth, reason = parse_chatgpt_auth(AUTH)
    assert reason is None
    values = [auth.access_token, auth.account_id, *auth.other_secrets]
    assert len(auth.needle_labels) == len(values)
    return Screen(values, auth.needle_labels), values


def test_a_match_names_the_class_and_the_claim_and_never_a_value():
    screen, values = _screen()
    event = b'event: response.created\ndata: {"type":"response.created","response":{"user":"user-Zq81LmX0pA"}}\n\n'
    assert screen.event(event)
    got = screen.which(event)
    assert got == ["claim:chatgpt_user_id"]
    assert not any(v in label for label in got for v in values)


def test_the_account_id_carries_its_claim_name_and_a_sid_is_named():
    screen, _ = _screen()
    assert screen.which(f'data: {{"a":"{ACCOUNT}"}}\n\n'.encode()) == ["account_id, claim:chatgpt_account_id"]
    assert screen.which(b'data: {"s":"sess-81bd77c0a1"}\n\n') == ["claim:sid"]
    assert screen.which(b'data: {"t":"' + _jwt(CLAIMS).split(".")[1].encode() + b'"}\n\n') == ["segment:access_token.payload"]
    assert screen.which(b'data: {"ok":true}\n\n') == []


def test_round5_1_5_a_full_name_and_a_user_name_are_needles_given_and_family_names_are_not():
    from gateway.credentials import identifying_needles

    token = _jwt({"exp": 4102444800, "name": "Marguerite Okonkwo-Lind", "preferred_username": "mokonkwolind",
                  "given_name": "Marguerite", "family_name": "Okonkwo-Lind"})
    got = dict((v, k) for k, v in identifying_needles({"access_token": token}))
    assert got.get("Marguerite Okonkwo-Lind") == "claim:name" and got.get("mokonkwolind") == "claim:preferred_username"
    assert "Marguerite" not in got and "Okonkwo-Lind" not in got
    short = _jwt({"exp": 4102444800, "name": "Ann Lee"})  # under the title's floor: an ordinary string
    assert "Ann Lee" not in [v for _, v in identifying_needles({"access_token": short})]
